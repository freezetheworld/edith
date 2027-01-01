"""Schedules: what is set, what ran, and everything about each run (the navbar calendar modal).

A run is the chat the scheduler started (agent/scheduler.py). Its first notice names the job; newer notices also carry
`scheduled_for` and `fired_at`. Everything else about a run (status, steps, tokens, cost) is read from that chat and the
chats it delegated to, so nothing is stored twice.
"""

import re
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException
from sqlmodel import Session, func, select

from app.agent import scheduler
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession, Provider, ScheduledJob, UsageEvent
from app.providers import pricing

router = APIRouter(prefix="/schedules", tags=["schedules"])

NOTICE = re.compile(r"Scheduled run of job (\d+)\.")
UPCOMING = 8  # future fire times listed per job
PREVIEW = 600  # characters of a tool's args/result kept in the run timeline
RUNS_SHOWN = 300  # newest runs sent to the modal; job totals still count every run
SETTLED = timedelta(minutes=5)  # a run untouched this long is finished and its summary can be kept

_CACHE: dict[int, tuple[tuple, dict]] = {}  # run chat id -> (what it looked like, its summary)


def _iso(d: datetime | None) -> str | None:
    if d is None:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=UTC)).isoformat()


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _state(job: ScheduledJob) -> str:
    if job.enabled:
        return "paused" if job.paused else "active"
    if job.cancelled_at or job.every_s:  # a repeating job only stops when someone cancels it
        return "cancelled"
    return "done" if job.last_run else "cancelled"


def _upcoming(job: ScheduledJob) -> list[str]:
    if not job.enabled:
        return []
    first = _aware(job.next_run)
    if not job.every_s:
        return [_iso(first)]
    out, at = [], first
    for _ in range(UPCOMING * 200):  # only the repeats inside the job's active hours
        if len(out) == UPCOMING:
            break
        if scheduler.in_hours(job.hours, at):
            out.append(_iso(at))
        at += timedelta(seconds=job.every_s)
    return out


def _family(s: Session, root: int) -> list[int]:
    """The run's chat and every chat it delegated to, however deep."""
    ids, frontier = [root], [root]
    while frontier:
        kids = s.exec(select(AgentSession.id).where(AgentSession.parent_id.in_(frontier))).all()
        frontier = [k for k in kids if k not in ids]
        ids += frontier
    return ids


def _clip(v, n: int = PREVIEW) -> str:
    text = v if isinstance(v, str) else repr(v)
    return text if len(text) <= n else text[:n] + f"… ({len(text) - n} more)"


def _run(s: Session, chat: AgentSession, notice: AgentMessage, providers: dict, steps: bool = False) -> dict:
    """One run's summary, plus its full timeline when `steps` is set."""
    msgs = s.exec(select(AgentMessage).where(AgentMessage.session_id == chat.id).order_by(AgentMessage.id)).all()
    family = _family(s, chat.id)
    usage = s.exec(select(UsageEvent).where(UsageEvent.session_id.in_(family)).order_by(UsageEvent.id)).all()

    fired = (
        _aware(datetime.fromisoformat(notice.data["fired_at"]))
        if notice.data.get("fired_at")
        else _aware(notice.created_at)
    )
    planned = _aware(datetime.fromisoformat(notice.data["scheduled_for"])) if notice.data.get("scheduled_for") else None
    last = _aware(msgs[-1].created_at) if msgs else fired
    tools = [m for m in msgs if m.kind == "tool"]
    errors = [m for m in msgs if m.kind == "error"]
    approvals = [m for m in msgs if m.kind == "approval"]
    answers = [m for m in msgs if m.kind == "assistant" and m.content.strip()]
    tail = next((m for m in reversed(msgs) if m.kind not in ("notice",)), None)

    if chat.status in ("running", "waiting"):
        status = chat.status
    elif tail is not None and tail.kind == "error":
        status = "error"
    elif any(not m.data.get("state") for m in approvals):
        status = "blocked"  # stopped on a question nobody was there to answer
    elif not answers:
        status = "empty"
    else:
        status = "done"

    cost, priced, models = 0.0, True, {}
    for u in usage:
        one = pricing.cost_of(
            providers.get(u.provider_id),
            u.model,
            u.prompt_tokens,
            u.cached_prompt_tokens,
            u.completion_tokens,
            u.created_at,
        )
        if one is None:
            priced = False
        else:
            cost += one
        m = models.setdefault(
            u.model or "default",
            {
                "model": u.model or "default",
                "calls": 0,
                "input": 0,
                "cached": 0,
                "output": 0,
                "latency_ms": 0,
                "cost": 0.0,
            },
        )
        m["calls"] += 1
        m["input"] += u.prompt_tokens
        m["cached"] += u.cached_prompt_tokens
        m["output"] += u.completion_tokens
        m["latency_ms"] += u.latency_ms
        m["cost"] += one or 0.0

    tool_names: dict[str, int] = {}
    for t in tools:
        name = t.data.get("name", "tool")
        tool_names[name] = tool_names.get(name, 0) + 1

    out = {
        "session_id": chat.id,
        "job_id": int(notice.data.get("job_id") or NOTICE.match(notice.content).group(1)),
        "title": chat.title,
        "status": status,
        "autonomy": chat.autonomy,
        "scheduled_for": _iso(planned),
        "fired_at": _iso(fired),
        "late_s": round((fired - planned).total_seconds()) if planned else None,
        "ended_at": _iso(last),
        "duration_s": round((last - fired).total_seconds(), 1),
        "messages": len(msgs),
        "tool_calls": len(tools),
        "tool_errors": sum(1 for t in tools if t.data.get("ok") is False),
        "tools": sorted(({"name": k, "count": v} for k, v in tool_names.items()), key=lambda x: -x["count"]),
        "errors": len(errors),
        "approvals": len(approvals),
        "delegated": len(family) - 1,
        "model_calls": len(usage),
        "tokens": {
            "input": sum(u.prompt_tokens for u in usage),
            "cached": sum(u.cached_prompt_tokens for u in usage),
            "output": sum(u.completion_tokens for u in usage),
        },
        "cost": round(cost, 6) if usage else None,
        "priced": priced and bool(usage),
        "models": sorted(models.values(), key=lambda m: -m["calls"]),
        "answer_preview": _clip(answers[-1].content, 220) if answers else "",
    }
    if steps:
        out["answer"] = answers[-1].content if answers else ""
        out["error_text"] = errors[-1].content if errors else ""
        out["steps"] = [
            {
                "id": m.id,
                "kind": m.kind,
                "at": _iso(m.created_at),
                "offset_s": round((_aware(m.created_at) - fired).total_seconds(), 2),
                "content": _clip(m.content, 4000 if m.kind in ("assistant", "user", "error") else PREVIEW),
                "name": m.data.get("name"),
                "ok": m.data.get("ok"),
                "ms": m.data.get("ms"),
                "args": _clip(m.data["args"]) if m.kind == "tool" and m.data.get("args") is not None else None,
                "result": _clip(m.data["result"]) if m.kind == "tool" and m.data.get("result") is not None else None,
                "state": m.data.get("state"),
                "via": m.data.get("via"),
            }
            for m in msgs
            if m.kind != "notice"
        ]
    return out


def _notices(s: Session) -> list[AgentMessage]:
    rows = s.exec(
        select(AgentMessage)
        .where(AgentMessage.kind == "notice", AgentMessage.content.like("Scheduled run of job %"))
        .order_by(AgentMessage.id.desc())
    ).all()
    return [r for r in rows if NOTICE.match(r.content)]


def _summaries(s: Session, providers: dict) -> list[dict]:
    """Every run's summary, newest first. A summary is rebuilt only when its chat changed (status or a new message),
    so the modal's refreshes cost two grouped queries plus the work for runs that actually moved."""
    notices = _notices(s)
    ids = [n.session_id for n in notices]
    if not ids:
        return []
    chats = {c.id: c for c in s.exec(select(AgentSession).where(AgentSession.id.in_(ids))).all()}
    last = dict(
        s.exec(
            select(AgentMessage.session_id, func.max(AgentMessage.id))
            .where(AgentMessage.session_id.in_(ids))
            .group_by(AgentMessage.session_id)
        ).all()
    )
    out = []
    for n in notices:
        chat = chats.get(n.session_id)
        if chat is None:  # the chat was deleted: the run is gone with it
            _CACHE.pop(n.session_id, None)
            continue
        key = (chat.status, last.get(chat.id))
        hit = _CACHE.get(chat.id)
        if hit and hit[0] == key:
            out.append(hit[1])
            continue
        summary = _run(s, chat, n, providers)
        # a run's delegated chats can still add usage just after its last message, so only settled runs are kept
        if chat.status not in ("running", "waiting") and datetime.now(UTC) - _aware(chat.updated_at) > SETTLED:
            _CACHE[chat.id] = (key, summary)
        out.append(summary)
    return out


@router.get("")
def overview() -> dict:
    with Session(engine) as s:
        providers = {p.id: p for p in s.exec(select(Provider)).all()}
        jobs = s.exec(select(ScheduledJob).order_by(ScheduledJob.id.desc())).all()
        runs = _summaries(s, providers)
        creators = {
            c.id: c.title
            for c in s.exec(
                select(AgentSession).where(AgentSession.id.in_([j.created_by for j in jobs if j.created_by]))
            ).all()
        }
        by_job: dict[int, list[dict]] = {}
        for r in runs:
            by_job.setdefault(r["job_id"], []).append(r)
        data = []
        for j in jobs:
            mine = by_job.get(j.id, [])
            data.append(
                {
                    "id": j.id,
                    "prompt": j.prompt,
                    "state": _state(j),
                    "next_run": _iso(j.next_run) if j.enabled else None,
                    "every_s": j.every_s,
                    "hours": j.hours,
                    "autonomy": j.autonomy,
                    "created_by": j.created_by,
                    "created_by_title": creators.get(j.created_by),
                    "created_at": _iso(j.created_at),
                    "last_run": _iso(j.last_run),
                    "cancelled_at": _iso(j.cancelled_at),
                    "upcoming": _upcoming(j),
                    "run_ids": [r["session_id"] for r in mine],
                    "runs": len(mine),
                    "ok_runs": sum(1 for r in mine if r["status"] == "done"),
                    "cost": round(sum(r["cost"] or 0 for r in mine), 6),
                    "tokens": sum(r["tokens"]["input"] + r["tokens"]["output"] for r in mine),
                }
            )
    return {
        "data": {
            "now": _iso(datetime.now(UTC)),
            "tick_s": scheduler.TICK_S,
            "jobs": data,
            "runs": runs[:RUNS_SHOWN],
            "runs_total": len(runs),
        }
    }


@router.get("/runs/{session_id}")
def run_detail(session_id: int) -> dict:
    with Session(engine) as s:
        chat = s.get(AgentSession, session_id)
        notice = s.exec(
            select(AgentMessage)
            .where(
                AgentMessage.session_id == session_id,
                AgentMessage.kind == "notice",
                AgentMessage.content.like("Scheduled run of job %"),
            )
            .limit(1)
        ).first()
        if chat is None or notice is None:
            raise HTTPException(404, "No scheduled run with that chat.")
        providers = {p.id: p for p in s.exec(select(Provider)).all()}
        return {"data": _run(s, chat, notice, providers, steps=True)}


def _job(s: Session, job_id: int) -> ScheduledJob:
    job = s.get(ScheduledJob, job_id)
    if job is None or not job.enabled:
        raise HTTPException(404, "No scheduled job with that number.")
    return job


@router.post("/{job_id}/pause")
def pause(job_id: int) -> dict:
    with Session(engine) as s:
        job = _job(s, job_id)
        job.paused, job.paused_until = True, None  # the owner's pause lasts until the owner resumes it (docs/46)
        s.add(job)
        s.commit()
    return {"data": {"ok": True}}


@router.post("/{job_id}/resume")
def resume(job_id: int) -> dict:
    """A repeating job skips the times it missed while paused; a one-off that is overdue runs at the next tick."""
    with Session(engine) as s:
        job = _job(s, job_id)
        now = datetime.now(UTC)
        if job.every_s:
            job.next_run = scheduler.next_in_hours(job, now)
        job.paused, job.paused_until = False, None
        s.add(job)
        s.commit()
    return {"data": {"ok": True}}


@router.delete("/{job_id}")
def cancel(job_id: int) -> dict:
    with Session(engine) as s:
        job = _job(s, job_id)
        job.enabled = False
        job.cancelled_at = datetime.now(UTC)
        s.add(job)
        s.commit()
    return {"data": {"ok": True}}


@router.put("/{job_id}/scope")
def set_scope(job_id: int, body: dict) -> dict:
    """The owner sets what a job's runs may use (docs/53 Phase 4): {"tools": [...]}, or {"tools": []} for no limit."""
    tools = body.get("tools")
    if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
        raise HTTPException(422, "Send {\"tools\": [tool names]}.")
    with Session(engine) as s:
        job = _job(s, job_id)
        job.scope = {"tools": sorted(set(tools))} if tools else {}
        s.add(job)
        s.commit()
        return {"data": {"id": job.id, "scope": job.scope}}
