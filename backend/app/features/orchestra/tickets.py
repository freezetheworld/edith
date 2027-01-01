"""Tickets: the durable unit of work behind a mission, its one state machine, and the keys and plans around it.

Only `transition()` assigns `ticket.state`. It validates the move against one table, writes exactly one TicketEvent,
publishes the ticket and schedules the vault mirror. Everything else (attempts, checks, verdicts, notes) writes its own
event and moves the ticket through this function.
"""

import asyncio
import logging
import re
from datetime import UTC, datetime
from pathlib import Path

from sqlmodel import Session, select

from app.agent.registry import tool
from app.agent.types import READ, ToolContext, ToolResult
from app.features.orchestra import events, metrics, progress
from app.features.orchestra.models import AgentTask, Mission, Ticket, TicketCounter, TicketEvent
from app.features.vault import store as vault
from app.foundation.db import engine
from app.foundation.models import AgentSession

STATES = (
    "proposed",
    "ready",
    "backlog",
    "in_progress",
    "blocked",
    "verifying",
    "in_review",
    "changes_requested",
    "approved",
    "done",
    "wont_do",
)
TERMINAL = ("done", "wont_do")
KINDS = ("feature", "bug", "chore", "research", "spike")
SIZES = ("S", "M", "L", "XL")
CHECKS = ("command", "owns", "review", "owner")

# The one table of allowed moves (§14.3). Owner overrides are applied in transition(), not here.
ALLOWED = {
    "proposed": {"ready", "wont_do"},
    "ready": {"in_progress", "backlog", "wont_do"},
    "backlog": {"ready", "wont_do"},
    "in_progress": {"verifying", "blocked", "changes_requested", "wont_do"},
    "blocked": {"in_progress", "in_review", "changes_requested", "wont_do"},
    "verifying": {"in_review", "changes_requested", "approved", "wont_do"},
    "in_review": {"approved", "changes_requested", "blocked", "wont_do"},
    # in_review: a new review ran on work a failed attempt left (a provider outage is not a rejection).
    "changes_requested": {"in_progress", "ready", "in_review", "wont_do"},
    "approved": {"done", "wont_do"},
    "done": set(),
    "wont_do": set(),
}


class TicketError(ValueError):
    """A ticket move or edit that is not allowed; the message says what is."""


def _now() -> datetime:
    return datetime.now(UTC)


def _load(ticket_id: int) -> Ticket | None:
    with Session(engine) as s:
        ticket = s.get(Ticket, ticket_id)
        if ticket:
            s.expunge(ticket)
        return ticket


def find(key_or_id: str | int) -> Ticket | None:
    with Session(engine) as s:
        if isinstance(key_or_id, int) or str(key_or_id).isdigit():
            row = s.get(Ticket, int(key_or_id))
        else:
            row = s.exec(select(Ticket).where(Ticket.key == str(key_or_id))).first()
        if row:
            s.expunge(row)
        return row


def by_mission(mission_id: int) -> list[Ticket]:
    with Session(engine) as s:
        return list(s.exec(select(Ticket).where(Ticket.mission_id == mission_id).order_by(Ticket.priority, Ticket.id)).all())


def default_prefix(mission: Mission) -> str:
    name = Path(mission.repo).name if mission.repo else "mission"
    letters = re.sub(r"[^A-Za-z]", "", name).upper()
    return letters[:3] or "MIS"


def next_key(prefix: str) -> str:
    """SAN-12: one counter row per prefix, so a key is never handed out twice."""
    prefix = prefix.strip().upper()
    with Session(engine) as s:
        row = s.get(TicketCounter, prefix)
        if row is None:
            row = TicketCounter(prefix=prefix, next_number=1)
            s.add(row)
            s.flush()
        number = row.next_number
        row.next_number = number + 1
        s.add(row)
        s.commit()
    return f"{prefix}-{number}"


def record(ticket: Ticket, kind: str, actor: str, data: dict | None = None) -> TicketEvent:
    """One line in the ticket's log (an attempt, a note, a check, a verdict), then publish and mirror."""
    with Session(engine) as s:
        row = TicketEvent(ticket_id=ticket.id, kind=kind, actor=actor, data=data or {})
        s.add(row)
        s.commit()
        s.refresh(row)
        s.expunge(row)
    ticket.updated_at = _now()
    _save(ticket)
    events.publish_ticket(ticket, plan_for(ticket.id))
    _mirror(ticket.mission_id)
    return row


def _save(ticket: Ticket) -> None:
    with Session(engine) as s:
        s.merge(ticket)
        s.commit()


def _mirror(mission_id: int) -> None:
    try:
        schedule_mirror(mission_id)
    except Exception:  # the mirror must never block a ticket move
        pass


def _deps_done(ticket: Ticket, tickets: list[Ticket]) -> bool:
    by_id = {t.id: t for t in tickets}
    return all((by_id.get(int(dep)) is not None and by_id[int(dep)].state == "done") for dep in ticket.depends_on or [])


def actionable_for_lead(tickets: list[Ticket]) -> list[str]:
    """Tickets that still need the lead, as a sorted fingerprint of "KEY:state" (docs/33 §2.1). Used by the reconciler to
    decide whether a dormant mission has work left: a ticket the lead must assign (`ready`/`changes_requested`), review
    (`in_review`), merge (`approved`), or a `backlog` ticket whose deps are now done (a promotion that never fired). An
    empty list means the mission is finished or blocked on the owner, so the lead is left asleep."""
    out: list[str] = []
    for ticket in tickets:
        if ticket.state in ("ready", "changes_requested", "in_review", "approved"):
            out.append(f"{ticket.key}:{ticket.state}")
        elif ticket.state == "backlog" and _deps_done(ticket, tickets):
            out.append(f"{ticket.key}:backlog-ready")
    return sorted(out)


def _promote_backlog(tickets: list[Ticket], actor: str) -> None:
    """A dependency finished: every backlog ticket whose dependencies are now done becomes ready."""
    for ticket in tickets:
        if ticket.state == "backlog" and _deps_done(ticket, tickets):
            transition(ticket, "ready", actor, "its dependencies are done")


def _move_agents(ticket: Ticket, to: str) -> tuple[str, str]:
    """Who the ticket chip travels between for this state change: Claude on a hand-out/back, else the same agent."""
    attempts_now = attempts(ticket.id)
    latest = attempts_now[-1] if attempts_now else None
    if latest is None:
        return "", ""
    previous = attempts_now[-2] if len(attempts_now) > 1 else None
    if to == "in_progress":
        return (previous.agent if previous else "claude"), latest.agent
    if to in ("done", "changes_requested", "wont_do"):
        return latest.agent, "claude"
    return latest.agent, latest.agent


def transition(ticket: Ticket, to: str, actor: str, why: str = "") -> TicketEvent:
    """Validate a move against ALLOWED, write one state event, publish and mirror. The only writer of ticket.state."""
    if to not in STATES:
        raise TicketError(f"Unknown ticket state {to!r}; use one of {', '.join(STATES)}.")
    if ticket.state not in STATES:
        raise TicketError(f"This ticket is in an unknown state ({ticket.state!r}).")
    allowed = ALLOWED.get(ticket.state, set())
    owner_override = actor == "owner" and to in ("wont_do", "ready", "approved") and ticket.state not in TERMINAL
    if to not in allowed and not owner_override:
        raise TicketError(
            f"{ticket.key} cannot move from {ticket.state} to {to}. Allowed: {', '.join(sorted(allowed)) or 'nothing'}."
        )
    if to == "approved" and actor != "owner" and progress.has_failing(ticket):
        raise TicketError(
            f"Only the owner can approve {ticket.key} past failing criteria. Start a fix attempt or ask the owner."
        )
    before = ticket.state
    ticket.state = to
    ticket.updated_at = _now()
    if to == "in_progress" and ticket.started_at is None:
        ticket.started_at = _now()
    if to == "done":
        ticket.done_at = _now()
    with Session(engine) as s:
        s.merge(ticket)
        s.commit()
        row = TicketEvent(
            ticket_id=ticket.id,
            kind="state",
            actor=actor,
            data={"from": before, "to": to, "why": why},
        )
        s.add(row)
        s.commit()
        s.refresh(row)
        s.expunge(row)
    events.publish_ticket(ticket, plan_for(ticket.id))
    from_agent, to_agent = _move_agents(ticket, to)
    events.publish_move(ticket.mission_id, ticket.key, from_agent, to_agent, to)
    _mirror(ticket.mission_id)
    if to == "done":
        _promote_backlog(by_mission(ticket.mission_id), "system")
    return row


def normalize_criteria(raw: list | None) -> list[dict]:
    out: list[dict] = []
    for index, item in enumerate(raw or [], 1):
        if not isinstance(item, dict):
            raise TicketError("Each criterion is an object with text, check and (for commands) run.")
        text = str(item.get("text") or "").strip()
        check = str(item.get("check") or "review")
        if check not in CHECKS:
            raise TicketError(f"A criterion's check is one of {', '.join(CHECKS)}, not {check!r}.")
        criterion = {"id": str(item.get("id") or f"c{index}"), "text": text, "check": check}
        if check == "command":
            run = str(item.get("run") or "").strip()
            if not run:
                raise TicketError(f"The command criterion {text[:40]!r} needs a run command.")
            criterion["run"] = run
        if isinstance(item.get("result"), dict):
            criterion["result"] = item["result"]
        out.append(criterion)
    return out


def _ready_or_backlog(ticket: Ticket, tickets: list[Ticket], actor: str, why: str) -> None:
    """Approving a plan always goes through ready; ready drops to backlog when a dependency is still open."""
    transition(ticket, "ready", actor, why)
    if not _deps_done(ticket, tickets):
        transition(ticket, "backlog", actor, "its dependencies are not done")


def create(mission: Mission, data: dict, actor: str = "claude") -> Ticket:
    """Create one ticket. In ask autonomy it waits in proposed; in yolo it is ready at once (backlog if its deps are not)."""
    title = str(data.get("title") or "").strip()
    description = str(data.get("description") or "").strip()
    if not title and not description:
        raise TicketError("A ticket needs a title or a description.")
    title = title or description.splitlines()[0][:80]
    if len(title) > 80:
        raise TicketError("Keep a ticket title under 80 characters.")
    if len(description) > 16_000:
        raise TicketError("Keep a ticket description under 16 000 characters.")
    kind = str(data.get("kind") or "feature")
    size = str(data.get("size") or "M").upper()
    if kind not in KINDS:
        raise TicketError(f"A ticket kind is one of {', '.join(KINDS)}.")
    if size not in SIZES:
        raise TicketError(f"A ticket size is one of {', '.join(SIZES)}.")
    tickets = by_mission(mission.id)
    parent_id = data.get("parent_id")
    if parent_id is not None:
        parent = next((t for t in tickets if t.id == int(parent_id)), None)
        if parent is None:
            raise TicketError("That parent ticket is not in this mission.")
        if parent.parent_id:
            raise TicketError("Sub-tickets go one level deep; that ticket is already a sub-ticket.")
    deps: list[int] = []
    for raw in data.get("depends_on") or []:
        dep = int(raw)
        if not any(t.id == dep for t in tickets):
            raise TicketError("A ticket can only depend on another ticket in this mission.")
        deps.append(dep)
    prefix = mission.key_prefix or default_prefix(mission)
    if not mission.key_prefix:
        mission.key_prefix = prefix
    ticket = Ticket(
        mission_id=mission.id,
        key=next_key(prefix),
        title=title,
        description=description,
        kind=kind,
        size=size,
        priority=int(data.get("priority") or 0),
        state="proposed",
        owns=[str(o) for o in data.get("owns") or [] if str(o).strip()],
        criteria=normalize_criteria(data.get("criteria")),
        depends_on=deps,
        parent_id=int(parent_id) if parent_id is not None else None,
        review={"mode": "none"} if data.get("review") == "none" else {},
        created_by=actor,
    )
    with Session(engine) as s:
        s.merge(mission)
        s.add(ticket)
        s.commit()
        s.refresh(ticket)
        s.expunge(ticket)
        s.add(TicketEvent(ticket_id=ticket.id, kind="created", actor=actor, data={"title": title}))
        s.commit()
    with Session(engine) as s:
        chat = s.get(AgentSession, mission.session_id)
    yolo = bool(chat and chat.autonomy == "yolo")
    if yolo:
        _ready_or_backlog(ticket, tickets, actor, "yolo mission: no plan to approve")
    else:
        events.publish_ticket(ticket, plan_for(ticket.id))
        _mirror(ticket.mission_id)
    return ticket


def approve_plan(mission: Mission, actor: str = "owner") -> list[Ticket]:
    """Proposed -> ready (or backlog when a dependency is not done yet)."""
    out = []
    tickets = by_mission(mission.id)
    for ticket in tickets:
        if ticket.state == "proposed":
            _ready_or_backlog(ticket, tickets, actor, "the owner approved the plan")
            out.append(ticket)
    return out


def blockers(ticket: Ticket) -> list[TicketEvent]:
    with Session(engine) as s:
        return list(
            s.exec(
                select(TicketEvent)
                .where(TicketEvent.ticket_id == ticket.id, TicketEvent.kind == "blocker")
                .order_by(TicketEvent.id.desc())
            ).all()
        )


def plan_for(ticket_id: int | None) -> list:
    """The latest build/fix attempt's plan checklist, which is the Work segment of progress."""
    if not ticket_id:
        return []
    with Session(engine) as s:
        task = s.exec(
            select(AgentTask)
            .where(AgentTask.ticket_id == ticket_id, AgentTask.role.in_(("build", "fix")))
            .order_by(AgentTask.id.desc())
        ).first()
        if not task or not task.session_id:
            return []
        session = s.get(AgentSession, task.session_id)
    return list(session.plan or []) if session else []


def active_attempt(ticket_id: int) -> AgentTask | None:
    with Session(engine) as s:
        return s.exec(
            select(AgentTask)
            .where(AgentTask.ticket_id == ticket_id, AgentTask.status.in_(("queued", "starting", "running", "waiting")))
            .order_by(AgentTask.id.desc())
        ).first()


def attempts(ticket_id: int) -> list[AgentTask]:
    with Session(engine) as s:
        return list(
            s.exec(select(AgentTask).where(AgentTask.ticket_id == ticket_id).order_by(AgentTask.id)).all()
        )


def open_question(ticket: Ticket) -> bool:
    """True when the last blocker/question has no answer after it. Such a ticket stays blocked until someone answers."""
    with Session(engine) as s:
        asked = s.exec(
            select(TicketEvent.id)
            .where(TicketEvent.ticket_id == ticket.id, TicketEvent.kind.in_(("blocker", "question")))
            .order_by(TicketEvent.id.desc())
        ).first()
        answered = s.exec(
            select(TicketEvent.id)
            .where(TicketEvent.ticket_id == ticket.id, TicketEvent.kind == "answer")
            .order_by(TicketEvent.id.desc())
        ).first()
    return bool(asked and (answered is None or asked > answered))


def glob_prefix(glob: str) -> str:
    return re.split(r"[*?\[]", glob, maxsplit=1)[0].rstrip("/")


def overlap(a: list[str], b: list[str]) -> bool:
    """Conservative: two glob lists overlap when a literal prefix of one is a prefix of the other."""
    return any(
        pa.startswith(pb) or pb.startswith(pa)
        for pa in (glob_prefix(g) for g in a or [])
        for pb in (glob_prefix(g) for g in b or [])
        if pa and pb
    )


def blocking_ticket(ticket: Ticket, mission_id: int) -> Ticket | None:
    """The in-progress ticket whose owns overlap this one, if any (§14.7's overlap guard)."""
    for other in by_mission(mission_id):
        if other.id == ticket.id or other.state not in ("in_progress", "blocked"):
            continue
        if overlap(ticket.owns, other.owns):
            return other
    return None


def set_criteria_result(ticket: Ticket, criterion_id: str, result: dict) -> None:
    """Store one check result on its criterion (the JSON the board reads) and save."""
    criteria = list(ticket.criteria or [])
    for item in criteria:
        if isinstance(item, dict) and str(item.get("id")) == str(criterion_id):
            item["result"] = result
            break
    ticket.criteria = criteria
    ticket.updated_at = _now()
    _save(ticket)


def set_verdict(ticket: Ticket, verdict: str, findings: list, by_task: int) -> None:
    """Record the reviewer's verdict and tick its review criteria. The state move happens when the attempt finishes."""
    ticket.review = {
        **(ticket.review or {}),
        "verdict": verdict,
        "findings": findings,
        "by_task": by_task,
        "at": _now().isoformat(),
    }
    for criterion in ticket.criteria or []:
        if isinstance(criterion, dict) and criterion.get("check") == "review":
            criterion["result"] = {"passed": verdict == "approve", "verdict": verdict, "by_task": by_task}
    ticket.updated_at = _now()
    _save(ticket)


# --- the vault mirror ------------------------------------------------------------------------------------------------

log = logging.getLogger("orchestra.mirror")
DEBOUNCE_S = 5.0

_dirty: set[int] = set()
_task: asyncio.Task | None = None


def schedule_mirror(mission_id: int) -> None:
    """Queue a mirror write for this mission; the database change has already happened."""
    _dirty.add(mission_id)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # a sync route or a test: write now, there is no loop to debounce on
        write(mission_id)
        return
    global _task
    if _task is None or _task.done():
        _task = loop.create_task(_drain())


async def _drain() -> None:
    await asyncio.sleep(DEBOUNCE_S)
    ids = list(_dirty)
    _dirty.clear()
    for mission_id in ids:
        try:
            write(mission_id)
        except Exception:  # the mirror must never take a ticket move down
            log.exception("could not mirror mission m%s", mission_id)


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:40]
    return slug or "mission"


def _folder(mission: Mission) -> str:
    return f"missions/{mission.id}-{_slug(mission.title)}"


def _cost(attempts) -> float | None:
    costs = [metrics.for_task(t)["cost_usd"] for t in attempts]
    return round(sum(costs), 6) if all(c is not None for c in costs) else None


def write(mission_id: int) -> None:
    """Write BOARD.md and every ticket file for this mission."""
    with Session(engine) as s:
        mission = s.get(Mission, mission_id)
        if mission is None:
            return
        s.expunge(mission)
        mission_tickets = list(
            s.exec(select(Ticket).where(Ticket.mission_id == mission_id).order_by(Ticket.priority, Ticket.id)).all()
        )
        events: dict[int, list[TicketEvent]] = {}
        for ticket in mission_tickets:
            events[ticket.id] = list(
                s.exec(
                    select(TicketEvent).where(TicketEvent.ticket_id == ticket.id).order_by(TicketEvent.id)
                ).all()
            )
    folder = _folder(mission)
    rows = [
        "# Board",
        "",
        "<!-- Written by Sanctuary from the mission board. The database is the source of truth: editing this file changes"
        " nothing. Read it to catch up; call ticket_list for the live board. -->",
        "",
        f"Mission: {mission.title} (`m{mission.id}`) · prefix {mission.key_prefix or '—'} · {mission.status}",
        "",
        "| key | state | title | agent | progress | cost |",
        "|---|---|---|---|---|---|",
    ]
    for ticket in mission_tickets:
        rows_attempts = attempts(ticket.id)
        agents = ", ".join(dict.fromkeys(t.agent for t in rows_attempts)) or "—"
        p = progress.progress(ticket, plan_for(ticket.id))["total"]
        cost = _cost(rows_attempts)
        rows.append(
            f"| {ticket.key} | {ticket.state} | {ticket.title} | {agents} | {p}% | "
            f"{'no price' if cost is None else f'${cost:.4f}'} |"
        )
    vault.write(f"{folder}/BOARD.md", "\n".join(rows) + "\n")
    for ticket in mission_tickets:
        _ticket_file(folder, ticket, events.get(ticket.id, []))


def _ticket_file(folder: str, ticket: Ticket, events: list[TicketEvent]) -> None:
    rows_attempts = attempts(ticket.id)
    agents = ", ".join(dict.fromkeys(t.agent for t in rows_attempts)) or "—"
    cost = _cost(rows_attempts)
    p = progress.progress(ticket, plan_for(ticket.id))
    lines = [
        "---",
        f"key: {ticket.key}",
        f"state: {ticket.state}",
        f"kind: {ticket.kind}",
        f"size: {ticket.size}",
        f"agents: {agents}",
        f"branch: {ticket.branch or '—'}",
        f"cost_usd: {'no price' if cost is None else cost}",
        f"created: {ticket.created_at.isoformat()}",
        f"done: {ticket.done_at.isoformat() if ticket.done_at else '—'}",
        "---",
        "",
        "<!-- Written by Sanctuary from the mission board. The database is the source of truth: editing this file changes"
        " nothing. -->",
        "",
        f"# {ticket.key}: {ticket.title}",
        "",
        f"{ticket.kind} · {ticket.size} ({progress.points(ticket)} points) · progress {p['total']}%"
        f" (work {p['work']}, verified {p['verified']}, reviewed {p['reviewed']})",
        "",
        "## Description",
        "",
        ticket.description or "_(none)_",
        "",
        "## Criteria",
        "",
    ]
    if ticket.criteria:
        for criterion in ticket.criteria:
            result = criterion.get("result") or {}
            mark = "x" if result.get("passed") is True else " "
            detail = ""
            if criterion.get("check") == "command" and criterion.get("run"):
                detail = f" — `{criterion['run']}`"
            if result:
                detail += f" (exit {result.get('exit')}, {result.get('ms', 0)} ms)"
            lines.append(f"- [{mark}] {criterion.get('text', '')}{detail}")
    else:
        lines.append("_(none)_")
    lines += ["", "## Review", ""]
    if ticket.review:
        lines.append(f"Verdict: {ticket.review.get('verdict', '—')} (task {ticket.review.get('by_task', '—')})")
        for finding in ticket.review.get("findings") or []:
            lines.append(f"- {finding.get('severity', '')}: {finding.get('text', '')}")
    else:
        lines.append("_(no verdict yet)_")
    lines += ["", "## Activity", ""]
    for event in events[-200:]:
        data = event.data or {}
        detail = data.get("why") or data.get("text") or data.get("verdict") or ""
        if event.kind == "state":
            detail = f"{data.get('from', '?')} → {data.get('to', '?')}" + (f": {detail}" if detail else "")
        lines.append(f"- {event.at.isoformat()} · {event.kind} · {event.actor or '—'}: {detail}")
    vault.write(f"{folder}/tickets/{ticket.key}.md", "\n".join(lines) + "\n")


# --- tools for an orchestrated attempt (§14.6) ------------------------------------------------------------------------

def _attempt_for_tool(session_id: int) -> AgentTask | None:
    """The attempt this chat works on now. A team member keeps ONE chat for all its tasks, so a chat has many: the
    unfinished one wins, else the newest. Never the first: that was a member's oldest ticket (forge read ARC-1 while it
    was building ARC-5)."""
    with Session(engine) as s:
        tasks = s.exec(select(AgentTask).where(AgentTask.session_id == session_id).order_by(AgentTask.id.desc())).all()
    live = next((t for t in tasks if t.status not in ("done", "failed", "stopped", "interrupted")), None)  # scheduler.FINAL
    return live or (tasks[0] if tasks else None)


def _ticket(session_id: int) -> tuple[AgentTask | None, Ticket | None]:
    task = _attempt_for_tool(session_id)
    if task is None or not task.ticket_id:
        return task, None
    with Session(engine) as s:
        ticket = s.get(Ticket, task.ticket_id)
        if ticket:
            s.expunge(ticket)
    return task, ticket


@tool(
    "ticket_read",
    "Read this attempt's ticket: its description, criteria with the latest results, the last review findings, and the"
    " most recent notes, blockers and answers from the lead or the owner.",
    {"type": "object", "properties": {}},
    risk=READ,
)
async def ticket_read(args: dict, ctx: ToolContext) -> ToolResult:
    task, ticket = _ticket(ctx.session.id)
    if ticket is None:
        return ToolResult(text="This chat is not working on a ticket.", summary="No ticket", ok=False)
    lines = [
        f"{ticket.key} · {ticket.state} · {ticket.kind} · {ticket.size}",
        f"Title: {ticket.title}",
        "",
        ticket.description or "(no description)",
        "",
        "Criteria:",
    ]
    for criterion in ticket.criteria or []:
        if not isinstance(criterion, dict):
            continue
        result = criterion.get("result") or {}
        mark = "x" if result.get("passed") is True else " "
        detail = f" — check: {criterion.get('check')}"
        if criterion.get("run"):
            detail += f" `{criterion['run']}`"
        if result:
            detail += f" (exit {result.get('exit')}, {result.get('ms', 0)} ms)"
        lines.append(f"- [{mark}] {criterion.get('id')}: {criterion.get('text', '')}{detail}")
    if not ticket.criteria:
        lines.append("- (none)")
    verdict = ticket.review or {}
    lines += ["", f"Last verdict: {verdict.get('verdict') or '(none)'}"]
    for finding in verdict.get("findings") or []:
        lines.append(f"- {finding.get('severity', '')}: {finding.get('text', '')}")
    with Session(engine) as s:
        recent = list(
            s.exec(
                select(TicketEvent)
                .where(
                    TicketEvent.ticket_id == ticket.id,
                    TicketEvent.kind.in_(("note", "blocker", "question", "answer", "verdict")),
                )
                .order_by(TicketEvent.id.desc())
                .limit(10)
            ).all()
        )
    lines += ["", "Recent notes and answers:"]
    for event in reversed(recent):
        data = event.data or {}
        text = data.get("text") or data.get("verdict") or ""
        lines.append(f"- {event.kind} ({event.actor or '—'}): {str(text)[:500]}")
    if not recent:
        lines.append("- (none)")
    return ToolResult(text="\n".join(lines), summary=f"{ticket.key} {ticket.state}")


@tool(
    "ticket_note",
    "Tell the lead something about this ticket. kind=progress or decision is logged; kind=blocker or kind=question"
    " marks the ticket blocked and wakes the lead, who can answer through your chat. Then keep working on what you can.",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "kind": {"type": "string", "enum": ["progress", "decision", "blocker", "question"]},
        },
        "required": ["text"],
    },
    risk=READ,
)
async def ticket_note(args: dict, ctx: ToolContext) -> ToolResult:
    text = str(args.get("text") or "").strip()
    kind = str(args.get("kind") or "progress")
    if not text:
        return ToolResult(text="Write the note first.", summary="Empty note", ok=False)
    if kind not in ("progress", "decision", "blocker", "question"):
        return ToolResult(text="kind is progress, decision, blocker or question.", summary="Bad kind", ok=False)
    _, ticket = _ticket(ctx.session.id)
    if ticket is None:
        return ToolResult(text="This chat is not working on a ticket.", summary="No ticket", ok=False)
    event_kind = kind if kind in ("blocker", "question") else "note"
    record(ticket, event_kind, ctx.session.profile, {"kind": kind, "text": text})
    if kind in ("blocker", "question") and ticket.state in ("in_progress", "in_review"):
        transition(ticket, "blocked", ctx.session.profile, f"{kind}: {text[:200]}")
        return ToolResult(
            text=f"Recorded as a {kind}; the ticket is blocked and the lead has been told. Carry on with what you can.",
            summary=f"{kind} raised",
        )
    return ToolResult(text=f"Recorded ({kind}).", summary=f"{kind} noted")


@tool(
    "review_verdict",
    "Only a review attempt: give your verdict on this ticket. approve when it is right; changes with findings when it is"
    " not. Findings are {severity: blocking|should|nit, file, line, text}.",
    {
        "type": "object",
        "properties": {
            "verdict": {"type": "string", "enum": ["approve", "changes"]},
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "severity": {"type": "string", "enum": ["blocking", "should", "nit"]},
                        "file": {"type": "string"},
                        "line": {"type": "integer"},
                        "text": {"type": "string"},
                    },
                    "required": ["text"],
                },
            },
        },
        "required": ["verdict"],
    },
    risk=READ,
)
async def review_verdict(args: dict, ctx: ToolContext) -> ToolResult:
    task, ticket = _ticket(ctx.session.id)
    if ticket is None or task is None:
        return ToolResult(text="This chat is not working on a ticket.", summary="No ticket", ok=False)
    if task.role != "review":
        return ToolResult(text="Only a review attempt can give a review verdict.", summary="Not a review", ok=False)
    verdict = str(args.get("verdict") or "")
    if verdict not in ("approve", "changes"):
        return ToolResult(text="verdict is approve or changes.", summary="Bad verdict", ok=False)
    findings = []
    for finding in args.get("findings") or []:
        if not isinstance(finding, dict):
            continue
        findings.append(
            {
                "severity": str(finding.get("severity") or "should"),
                "file": str(finding.get("file") or ""),
                "line": int(finding.get("line") or 0),
                "text": str(finding.get("text") or "")[:1000],
            }
        )
    set_verdict(ticket, verdict, findings, task.id)
    return ToolResult(
        text=f"Recorded: {verdict}. The lead will move the ticket when this attempt finishes.",
        summary=f"Verdict: {verdict}",
    )
