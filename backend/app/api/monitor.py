"""Monitoring and reporting: what is running, what the agent did, and what it used. All of it is read from what Sanctuary
already records (chats, tool steps, approvals, model calls), so nothing here needs a separate log store."""

import platform
import sys
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlmodel import Session, select

from app.agent import live_bus as bus
from app.agent import runner
from app.features.browser.engine import browser
from app.features.vault import store as vault
from app.foundation.db import get_session
from app.foundation.models import AgentMessage, AgentSession, Memory, Meta, Provider, UsageEvent
from app.providers import price_book, pricing

router = APIRouter(tags=["monitor"])
STARTED = time.time()


def _since(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=max(1, min(days, 365)))


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _series(days: int, per_day: dict[str, float]) -> list[dict]:
    """One point per day, zeros included, so a quiet day shows as a gap and not as a missing bar."""
    today = datetime.now(UTC).date()
    out = []
    for i in range(max(1, min(days, 365)) - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        out.append({"day": d, "value": per_day.get(d, 0)})
    return out


def _day(dt: datetime) -> str:
    return _utc(dt).date().isoformat()


def _p95(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]


@router.get("/monitor/status")
def status(session: Session = Depends(get_session)) -> dict:
    started = time.monotonic()
    session.exec(text("select 1"))
    db_ms = round((time.monotonic() - started) * 1000, 1)
    size = session.exec(text("select pg_database_size(current_database())")).scalar()
    chats = session.exec(select(AgentSession)).all()
    base = vault.root()
    files = vault.listing()
    commits = vault._git("rev-list", "--count", "HEAD", check=False).strip()
    last_commit = vault._git("log", "-1", "--format=%aI", check=False).strip()
    providers = session.exec(select(Provider)).all()
    backup = session.get(Meta, "last_backup")
    return {
        "data": {
            "backend": {
                "version": "0.1.0",
                "uptime_s": int(time.time() - STARTED),
                "python": platform.python_version(),
                "platform": sys.platform,
            },
            "database": {"ok": True, "latency_ms": db_ms, "size_bytes": size},
            "browser": browser.status(),
            "agent": {
                "running": sum(c.status == "running" for c in chats),
                "waiting": sum(c.status == "waiting" for c in chats),
                "queued": runner.queue_depth(),
                "chats": len(chats),
                "live_connections": bus.subscriber_count(),
            },
            "vault": {
                "files": len(files),
                "bytes": sum((base / f).stat().st_size for f in files if (base / f).exists()),
                "commits": int(commits) if commits.isdigit() else 0,
                "last_change": last_commit or None,
            },
            "memory": {"count": len(session.exec(select(Memory)).all())},
            "providers": {
                "count": len(providers),
                "with_key": sum(bool(p.api_key_enc) for p in providers),
                "priced": sum(pricing.priced(p) for p in providers),
            },
            "last_backup": backup.value if backup else None,
            "time": datetime.now(UTC).isoformat(),
        }
    }


@router.get("/reports/agent")
def agent_report(days: int = 30, session: Session = Depends(get_session)) -> dict:
    since = _since(days)
    chats = session.exec(select(AgentSession)).all()
    rows = [m for m in session.exec(select(AgentMessage).where(AgentMessage.created_at >= since)).all()]
    by_kind = Counter(m.kind for m in rows)
    approvals = Counter(m.data.get("state") for m in rows if m.kind == "approval")
    per_day = defaultdict(int)
    for m in rows:
        if m.kind in ("user", "assistant") and not m.data.get("auto"):
            per_day[_day(m.created_at)] += 1
    created = defaultdict(int)
    for c in chats:
        if _utc(c.created_at) >= since:
            created[_day(c.created_at)] += 1
    steps = by_kind.get("tool", 0)
    in_range = sum(_utc(c.created_at) >= since for c in chats)
    return {
        "data": {
            "days": days,
            "chats_total": len(chats),
            "chats_new": in_range,
            "messages": by_kind.get("user", 0) + by_kind.get("assistant", 0),
            "steps": steps,
            "errors": by_kind.get("error", 0),
            "steps_per_chat": round(steps / in_range, 1) if in_range else 0,
            "approvals": {
                "approved": approvals.get("approved", 0),
                "declined": approvals.get("declined", 0),
                "pending": approvals.get("pending", 0),
            },
            "goals": dict(Counter(c.goal_state for c in chats if c.goal_state)),
            "by_status": dict(Counter(c.status for c in chats)),
            "messages_per_day": _series(days, per_day),
            "chats_per_day": _series(days, created),
        }
    }


@router.get("/reports/tools")
def tools_report(days: int = 30, session: Session = Depends(get_session)) -> dict:
    since = _since(days)
    calls = session.exec(
        select(AgentMessage)
        .where(AgentMessage.kind == "tool", AgentMessage.created_at >= since)
        .order_by(AgentMessage.id.desc())
    ).all()
    per_tool: dict[str, dict] = {}
    per_day = defaultdict(int)
    for m in calls:
        name = m.data.get("name", "unknown")
        t = per_tool.setdefault(name, {"name": name, "calls": 0, "ok": 0, "denied": 0, "error": 0, "ms": []})
        t["calls"] += 1
        t[m.data.get("status", "ok")] = t.get(m.data.get("status", "ok"), 0) + 1
        t["ms"].append(int(m.data.get("ms", 0)))
        per_day[_day(m.created_at)] += 1
    tools = sorted(
        (
            {
                **{k: v for k, v in t.items() if k != "ms"},
                "avg_ms": round(sum(t["ms"]) / len(t["ms"])),
                "p95_ms": _p95(t["ms"]),
            }
            for t in per_tool.values()
        ),
        key=lambda t: -t["calls"],
    )
    titles = {c.id: c.title for c in session.exec(select(AgentSession)).all()}
    recent = [
        {
            "id": m.id,
            "chat_id": m.session_id,
            "chat": titles.get(m.session_id, "Deleted chat"),
            "tool": m.data.get("name", "unknown"),
            "summary": m.content,
            "status": m.data.get("status", "ok"),
            "ms": m.data.get("ms", 0),
            "args": m.data.get("args", {}),
            "at": _utc(m.created_at).isoformat(),
        }
        for m in calls[:60]
    ]
    total = len(calls)
    return {
        "data": {
            "days": days,
            "total": total,
            "ok": sum(t["ok"] for t in tools),
            "denied": sum(t["denied"] for t in tools),
            "error": sum(t["error"] for t in tools),
            "tools": tools,
            "per_day": _series(days, per_day),
            "recent": recent,
        }
    }


def _events(session: Session, days: int) -> list[UsageEvent]:
    return list(session.exec(select(UsageEvent).where(UsageEvent.created_at >= _since(days))).all())


@router.get("/reports/usage")
def usage_report(days: int = 30, session: Session = Depends(get_session)) -> dict:
    events = _events(session, days)
    names = {p.id: p.name for p in session.exec(select(Provider)).all()}
    by_model: dict[str, dict] = {}
    by_provider: dict[str, dict] = {}
    by_purpose: dict[str, int] = defaultdict(int)
    per_day = defaultdict(int)
    for e in events:
        for table, key in (
            (by_model, e.model or "unknown"),
            (by_provider, names.get(e.provider_id, "Removed provider")),
        ):
            row = table.setdefault(key, {"name": key, "requests": 0, "prompt": 0, "completion": 0})
            row["requests"] += 1
            row["prompt"] += e.prompt_tokens
            row["completion"] += e.completion_tokens
        by_purpose[getattr(e, "purpose", "chat") or "chat"] += e.prompt_tokens + e.completion_tokens
        per_day[_day(e.created_at)] += e.prompt_tokens + e.completion_tokens
    prompt = sum(e.prompt_tokens for e in events)
    completion = sum(e.completion_tokens for e in events)
    rank = lambda t: sorted(t.values(), key=lambda r: -(r["prompt"] + r["completion"]))  # noqa: E731
    return {
        "data": {
            "days": days,
            "requests": len(events),
            "prompt": prompt,
            "completion": completion,
            "total": prompt + completion,
            "avg_latency_ms": round(sum(e.latency_ms for e in events) / len(events)) if events else 0,
            "estimated_share": round(sum(e.estimated for e in events) / len(events), 2) if events else 0,
            "by_model": rank(by_model),
            "by_provider": rank(by_provider),
            "by_purpose": dict(sorted(by_purpose.items(), key=lambda kv: -kv[1])),
            "per_day": _series(days, per_day),
        }
    }


@router.get("/reports/cost")
def cost_report(days: int = 30, session: Session = Depends(get_session)) -> dict:
    events = _events(session, days)
    providers = {p.id: p for p in session.exec(select(Provider)).all()}
    by_model: dict[str, dict] = {}
    per_day = defaultdict(float)
    estimated = 0
    for e in events:
        p = providers.get(e.provider_id)
        cost = pricing.cost_of(p, e.model, e.prompt_tokens, e.cached_prompt_tokens, e.completion_tokens, e.created_at)
        key = f"{p.name if p else 'Removed provider'} · {e.model or 'unknown'}"
        row = by_model.get(key)
        if row is None:
            src = pricing.price_source(p, e.model)
            row = by_model[key] = {"name": key, "requests": 0, "tokens": 0, "cost": 0.0, "priced": True,
                                   "estimated": src["estimate"], "source": src["label"]}
        row["requests"] += 1
        row["tokens"] += e.prompt_tokens + e.completion_tokens
        row["cost"] += cost
        per_day[_day(e.created_at)] += cost
        if row["estimated"]:
            estimated += e.prompt_tokens + e.completion_tokens
    rows = sorted(by_model.values(), key=lambda r: -r["cost"])
    return {
        "data": {
            "days": days,
            "total": round(sum(r["cost"] for r in rows), 6),
            "currency": "USD",
            "by_model": [{**r, "cost": round(r["cost"], 6)} for r in rows],
            "unpriced_tokens": 0,  # every call is priced now; kept for older clients
            "estimated_tokens": estimated,  # priced from the price book (no provider price): API-equivalent
            "price_book": price_book.status(),
            "per_day": [{"day": d["day"], "value": round(d["value"], 6)} for d in _series(days, per_day)],
            "providers": [
                {
                    "id": p.id,
                    "name": p.name,
                    "input_per_mtok": p.input_per_mtok,
                    "cached_input_per_mtok": p.cached_input_per_mtok,
                    "output_per_mtok": p.output_per_mtok,
                    "model_prices": p.model_prices,
                    "price_schedule": p.price_schedule,
                    "peak_now": pricing.is_peak(p, datetime.now(UTC)),
                }
                for p in providers.values()
            ],
        }
    }


@router.get("/reports/approvals")
def approvals_report(days: int = 30, session: Session = Depends(get_session)) -> dict:
    rows = session.exec(
        select(AgentMessage)
        .where(AgentMessage.kind == "approval", AgentMessage.created_at >= _since(days))
        .order_by(AgentMessage.id.desc())
        .limit(150)
    ).all()
    titles = {c.id: c.title for c in session.exec(select(AgentSession)).all()}
    return {
        "data": [
            {
                "id": m.id,
                "chat_id": m.session_id,
                "chat": titles.get(m.session_id, "Deleted chat"),
                "action": m.content,
                "decision": m.data.get("state", "pending"),
                "at": _utc(m.created_at).isoformat(),
            }
            for m in rows
        ]
    }


@router.get("/reports/errors")
def errors_report(days: int = 30, session: Session = Depends(get_session)) -> dict:
    rows = session.exec(
        select(AgentMessage)
        .where(AgentMessage.kind == "error", AgentMessage.created_at >= _since(days))
        .order_by(AgentMessage.id.desc())
        .limit(100)
    ).all()
    titles = {c.id: c.title for c in session.exec(select(AgentSession)).all()}
    failed = session.exec(
        select(AgentMessage)
        .where(AgentMessage.kind == "tool", AgentMessage.created_at >= _since(days))
        .order_by(AgentMessage.id.desc())
        .limit(500)
    ).all()
    return {
        "data": {
            "errors": [
                {
                    "id": m.id,
                    "chat_id": m.session_id,
                    "chat": titles.get(m.session_id, "Deleted chat"),
                    "message": m.content,
                    "at": _utc(m.created_at).isoformat(),
                }
                for m in rows
            ],
            "failed_steps": [
                {
                    "id": m.id,
                    "chat_id": m.session_id,
                    "chat": titles.get(m.session_id, "Deleted chat"),
                    "tool": m.data.get("name", ""),
                    "message": m.content,
                    "at": _utc(m.created_at).isoformat(),
                }
                for m in failed
                if m.data.get("status") == "error"
            ][:60],
        }
    }
