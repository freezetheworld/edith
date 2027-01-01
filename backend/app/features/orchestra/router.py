"""The orchestra's REST API (§7): missions, their attempts, the board Claude reads, and the owner's actions.

Nothing here approves an EDITH approval or changes a chat's autonomy: mission autonomy is set only by the owner's
PATCH /missions/{id}; discard always needs `confirm=true`.
"""

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Session, select

from app.agent.adapters import rows
from app.features.claude import engine as claude
from app.features.code import workspace
from app.features.orchestra import events, metrics, progress, scheduler, spawn, worktree
from app.features.orchestra import tickets as ticketlib
from app.features.orchestra.models import AgentTask, Mission, TicketEvent, clean_nodes, node_kinds
from app.foundation.config import settings
from app.foundation.db import engine, get_session
from app.foundation.models import AgentMessage, AgentSession

router = APIRouter(prefix="/orchestra", tags=["orchestra"])
log = logging.getLogger(__name__)


class MissionCreate(BaseModel):
    title: str = "New mission"
    origin: str = "page"  # page | terminal
    repo: str = ""
    key_prefix: str = ""
    autonomy: str = "yolo"  # ask | yolo; the owner runs every mission in yolo (2026-11-14), so new ones start there
    nodes: list[str] | None = None  # None: a terminal mission gets ["claude"], a page mission starts empty


class MissionUpdate(BaseModel):
    title: str | None = None
    repo: str | None = None
    key_prefix: str | None = None
    autonomy: str | None = None
    status: str | None = None
    nodes: list[str] | None = None


def _nodes(kinds: list[str]) -> list[str]:
    try:
        return clean_nodes(kinds)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class TicketCreate(BaseModel):
    title: str = ""
    description: str = ""
    kind: str = "feature"
    size: str = "M"
    priority: int = 0
    owns: list[str] = []
    criteria: list[dict] = []
    depends_on: list[int] = []
    parent_id: int | None = None
    review: str = ""  # "none" disables the reviewer


class TicketPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    kind: str | None = None
    size: str | None = None
    priority: int | None = None
    owns: list[str] | None = None
    criteria: list[dict] | None = None
    depends_on: list[int] | None = None
    state: str | None = None  # an owner move, through transition()
    why: str = ""
    ticks: dict[str, bool] = {}  # owner criteria: criterion id -> passed


class StartBody(BaseModel):
    agent: str | None = None
    role: str | None = None


class TaskSpec(BaseModel):
    agent: str = "worker"
    title: str = ""
    goal: str
    owns: list[str] = []
    acceptance: list[str] = []
    constraints: str = ""
    isolation: str = "worktree"
    depends_on: list[int] = []
    budget: dict = {}


class WaitBody(BaseModel):
    ids: list[int]
    max_s: int = 120


class TextBody(BaseModel):
    text: str


class DiscardBody(BaseModel):
    confirm: bool = False


def _mission(session: Session, mission_id: int) -> Mission:
    mission = session.get(Mission, mission_id)
    if mission is None:
        raise HTTPException(404, "No such mission.")
    return mission


def _task(session: Session, task_id: int) -> AgentTask:
    task = session.get(AgentTask, task_id)
    if task is None:
        raise HTTPException(404, "No such task.")
    return task


def _repo(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise HTTPException(422, "Use an absolute repo path, for example /home/you/work/project.")
    path = path.resolve()
    if not path.is_dir():
        raise HTTPException(422, f"{path} is not a folder that exists.")
    return str(path)


def _autonomy(value: str | None) -> str:
    if value not in ("ask", "yolo"):
        raise HTTPException(422, "Autonomy is ask (approvals) or yolo (none).")
    return value


def _prefix(value: str | None) -> str:
    prefix = (value or "").strip().upper()
    if not prefix:
        return ""
    if not re.fullmatch(r"[A-Z][A-Z0-9]{1,7}", prefix):
        raise HTTPException(422, "A ticket prefix is 2–8 letters or numbers starting with a letter, for example SAN.")
    return prefix


def _tasks(session: Session, mission_id: int) -> list[AgentTask]:
    return list(session.exec(select(AgentTask).where(AgentTask.mission_id == mission_id).order_by(AgentTask.id)).all())


def _overview(mission: Mission, tasks: list[AgentTask]) -> dict:
    """A mission plus the counts and the total cost of its attempts; a mission with no attempts costs nothing."""
    numbers = [metrics.for_task(t) for t in tasks]
    counts: dict[str, int] = {}
    for task in tasks:
        counts[task.status] = counts.get(task.status, 0) + 1
    costs = [n["cost_usd"] for n in numbers]
    total = round(sum(costs), 6) if all(c is not None for c in costs) else None
    tickets = ticketlib.by_mission(mission.id)
    done = progress.mission_progress(tickets, {t.id: ticketlib.plan_for(t.id) for t in tickets}) if tickets else 0
    return {**events.mission_out(mission), "counts": counts, "tasks": len(tasks), "cost_usd": total, "progress": done}


@router.get("/nodes")
def list_nodes() -> dict:
    """The mission nodes the Nodes panel offers: every active plugin's `[[plugins.nodes]]` (manifest.nodes)."""
    from app.agent import runner

    kernel = runner.get_kernel()
    # A switched-off plugin's nodes are not offered, as its panels are not drawn.
    return {"data": [node for node in node_kinds() if kernel.state(node["source"]) == "active"]}


@router.get("/missions")
def list_missions(session: Session = Depends(get_session)) -> dict:
    out = []
    for mission in session.exec(select(Mission).order_by(Mission.updated_at.desc())).all():
        out.append(_overview(mission, _tasks(session, mission.id)))
    return {"data": out}


@router.post("/missions", status_code=201)
async def create_mission(body: MissionCreate, session: Session = Depends(get_session)) -> dict:
    spawn.ensure_lead()
    origin = body.origin if body.origin in ("page", "terminal") else "page"
    autonomy = _autonomy(body.autonomy)
    title = body.title.strip() or ("Terminal mission" if origin == "terminal" else "New mission")
    from app.agent import modes

    # The crew inherits the lead chat's mode (crew/children.make_child): missions build code, so they work in the coding mode.
    mode = next((m for m in modes.sync().values() if m.slug == settings.orchestra_mode), None) or modes.default()
    chat = AgentSession(title=title, profile=spawn.LEAD, autonomy=autonomy, status="idle", mode_id=mode.id if mode else None)
    session.add(chat)
    session.commit()
    session.refresh(chat)
    mission = Mission(
        session_id=chat.id,
        title=title,
        origin=origin,
        repo=_repo(body.repo),
        key_prefix=_prefix(body.key_prefix),
        nodes=_nodes(body.nodes) if body.nodes is not None else (["claude"] if origin == "terminal" else []),
    )
    session.add(mission)
    session.commit()
    session.refresh(mission)
    if not mission.key_prefix:
        mission.key_prefix = ticketlib.default_prefix(mission)
        session.add(mission)
        session.commit()
        session.refresh(mission)
    events.publish_mission(mission)
    return {"data": events.mission_out(mission)}


@router.get("/missions/{mission_id}")
def get_mission(mission_id: int, session: Session = Depends(get_session)) -> dict:
    mission = _mission(session, mission_id)
    chat = session.get(AgentSession, mission.session_id)
    info = claude.status(mission.session_id, chat.autonomy if chat else "ask")
    lead = {
        "session_id": mission.session_id,
        "autonomy": chat.autonomy if chat else "ask",
        "running": bool(info["running"]),
        "turns": info["turn_count"],
        "cost_usd": info["total_cost_usd"],
        "model": info["model"],
        "cwd": info["cwd"],
    }
    tasks = _tasks(session, mission_id)
    tickets = ticketlib.by_mission(mission_id)
    plans = {t.id: ticketlib.plan_for(t.id) for t in tickets}
    live = [t for t in tickets if t.state != "wont_do"]
    total_points = sum(progress.points(t) for t in live)
    done_points = sum(progress.points(t) * progress.progress(t, plans.get(t.id))["total"] / 100 for t in live)
    return {
        "data": {
            **events.mission_out(mission),
            "lead": lead,
            "tasks": [events.task_out(t) for t in tasks],
            "tickets": [events.ticket_out(t, plans.get(t.id)) for t in tickets],
            "progress": {
                "total": progress.mission_progress(tickets, plans),
                "points_done": round(done_points, 2),
                "points_total": total_points,
                "counts": {state: sum(1 for t in tickets if t.state == state) for state in ticketlib.STATES},
            },
        }
    }


class WatchBody(BaseModel):
    client: str
    missions: list[int] = []


@router.post("/watch")
def watch(body: WatchBody) -> dict:
    """The missions a page shows now: their frames go to its stream (?client= on /agent/events)."""
    from app.agent import live_bus

    if not re.match(r"^[A-Za-z0-9-]{8,64}$", body.client):
        raise HTTPException(422, "client must be the page's stream id.")
    chosen = live_bus.watch(body.client, body.missions)
    for mission_id in chosen:
        events.mark(mission_id)  # a fresh watcher gets a frame soon even if nothing else changes
    return {"data": {"missions": sorted(chosen)}}


@router.get("/missions/{mission_id}/snapshot")
def mission_snapshot(mission_id: int, session: Session = Depends(get_session)) -> dict:
    """Everything the /claude page draws for one mission, with the seq of the last live frame (events.snapshot)."""
    _mission(session, mission_id)
    return {"data": events.snapshot(mission_id)}


@router.get("/missions/{mission_id}/agents")
def mission_agents(mission_id: int, session: Session = Depends(get_session)) -> dict:
    """One node per crew member the mission used, and the handoffs between them (§15.3)."""
    _mission(session, mission_id)
    return {"data": metrics.mission_agents(mission_id)}


def _span(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 90:
        return f"{minutes} min"
    hours = minutes / 60
    if hours < 36:
        return f"{round(hours)} h"
    days = round(hours / 24)
    return f"{days} day" if days == 1 else f"{days} days"


def _history(mission: Mission, tickets, session: Session) -> list[dict]:
    """The burn-up: done points over total scope, one sample per ticket event (§14.4)."""
    if not tickets:
        return [{"at": mission.created_at.isoformat(), "progress": 0, "points_done": 0, "points_total": 0}]
    ids = [t.id for t in tickets]
    rows = session.exec(
        select(TicketEvent)
        .where(
            TicketEvent.ticket_id.in_(ids),
            TicketEvent.kind.in_(("created", "state")),
        )
        .order_by(TicketEvent.at, TicketEvent.id)
    ).all()
    events: list[tuple[datetime, str, int, dict]] = [(e.at, e.kind, e.ticket_id, e.data or {}) for e in rows]
    created = {e.ticket_id for e in rows if e.kind == "created"}
    for ticket in tickets:  # an older ticket may have no created event: its row still marks the scope
        if ticket.id not in created:
            events.append((ticket.created_at, "created", ticket.id, {}))
    events.sort(key=lambda item: item[0])
    by_id = {t.id: t for t in tickets}
    states = {t.id: "proposed" for t in tickets}
    scope = 0.0
    done = 0.0
    samples: list[dict] = []

    def sample(at: datetime) -> None:
        shown = {
            "at": at.isoformat(),
            "progress": round(100 * done / scope) if scope else 0,
            "points_done": round(done, 2),
            "points_total": round(scope, 2),
        }
        if not samples or (
            shown["progress"],
            shown["points_done"],
            shown["points_total"],
        ) != (
            samples[-1]["progress"],
            samples[-1]["points_done"],
            samples[-1]["points_total"],
        ):
            samples.append(shown)

    sample(mission.created_at)
    for at, kind, ticket_id, data in events:
        ticket = by_id.get(ticket_id)
        if ticket is None:
            continue
        if kind == "created":
            scope += progress.points(ticket)
        elif kind == "state":
            to = str(data.get("to") or "")
            if to == "done" and states[ticket_id] != "done":
                done += progress.points(ticket)
            if to == "wont_do" and states[ticket_id] != "wont_do":
                scope -= progress.points(ticket)
            states[ticket_id] = to
        sample(at)
    done_now = sum(progress.points(t) for t in tickets if t.state == "done")
    scope_now = sum(progress.points(t) for t in tickets if t.state != "wont_do")
    final = {
        "at": datetime.now(UTC).isoformat(),
        "progress": round(100 * done_now / scope_now) if scope_now else 0,
        "points_done": round(float(done_now), 2),
        "points_total": round(float(scope_now), 2),
    }
    if samples and (
        samples[-1]["progress"],
        samples[-1]["points_done"],
        samples[-1]["points_total"],
    ) == (final["progress"], final["points_done"], final["points_total"]):
        samples[-1] = final  # the burn-up is flat since the last change; still reach the present
    else:
        samples.append(final)
    return samples[-500:]


def _eta(mission: Mission, tickets, tasks) -> tuple[dict | None, str | None]:
    """about N–M, only with two done tickets, a rate from the last six hours, and nothing waiting on the owner."""
    done = [t for t in tickets if t.state == "done" and t.done_at]
    if len(done) < 2:
        return None, "needs at least two done tickets"
    if any(t.state in ("blocked", "proposed") for t in tickets) or any(t.status == "waiting" for t in tasks):
        return None, "waiting on you"
    if any(ticketlib.open_question(t) for t in tickets):
        return None, "waiting on you"
    if any(
        (criterion.get("result") or {}).get("passed") is not True
        for ticket in tickets
        if ticket.state in ("in_review", "verifying")
        for criterion in ticket.criteria or []
        if isinstance(criterion, dict) and criterion.get("check") == "owner"
    ):
        return None, "waiting on you"
    now = datetime.now(UTC)
    start = max(mission.created_at, now - timedelta(hours=6))
    hours = (now - start).total_seconds() / 3600
    recent = sum(progress.points(t) for t in done if t.done_at >= start)
    total = sum(progress.points(t) for t in tickets if t.state != "wont_do")
    remaining = total - sum(progress.points(t) for t in done)
    if remaining <= 0:
        return None, "nothing left to do"
    if hours <= 0 or recent <= 0:
        return None, "not enough done work in the last six hours"
    rate = recent / hours
    seconds = remaining / rate * 3600
    lo, hi = round(seconds * 0.5), round(seconds * 1.5)
    return (
        {
            "seconds": round(seconds),
            "lo": lo,
            "hi": hi,
            "points_remaining": remaining,
            "points_per_hour": round(rate, 3),
            "label": f"about {_span(lo)}–{_span(hi)}",
        },
        None,
    )


@router.get("/missions/{mission_id}/progress")
def mission_progress(mission_id: int, session: Session = Depends(get_session)) -> dict:
    """Mission progress now, the burn-up series from ticket events, and an ETA when there is enough done work."""
    mission = _mission(session, mission_id)
    tickets = ticketlib.by_mission(mission_id)
    tasks = _tasks(session, mission_id)
    plans = {t.id: ticketlib.plan_for(t.id) for t in tickets}
    live = [t for t in tickets if t.state != "wont_do"]
    eta, why = _eta(mission, tickets, tasks)
    current = progress.mission_progress(tickets, plans)
    return {
        "data": {
            "total": current,  # the existing MissionProgress shape the header already reads
            "counts": {state: sum(1 for t in tickets if t.state == state) for state in ticketlib.STATES},
            "progress": current,
            "points_done": sum(progress.points(t) for t in tickets if t.state == "done"),
            "points_total": sum(progress.points(t) for t in live),
            "history": _history(mission, tickets, session),
            "history_kind": "burn-up: done points over total scope",
            "eta": eta,
            "eta_reason": why,
            "at": datetime.now(UTC).isoformat(),
        }
    }


@router.patch("/missions/{mission_id}")
def patch_mission(mission_id: int, body: MissionUpdate, session: Session = Depends(get_session)) -> dict:
    mission = _mission(session, mission_id)
    if body.title is not None:
        mission.title = body.title.strip()[:120] or mission.title
    if body.repo is not None:
        mission.repo = _repo(body.repo)
    if body.key_prefix is not None:
        mission.key_prefix = _prefix(body.key_prefix) or ticketlib.default_prefix(mission)
    if body.status is not None:
        if body.status not in ("active", "archived"):
            raise HTTPException(422, "Status is active or archived.")
        mission.status = body.status
    if body.nodes is not None:
        mission.nodes = _nodes(body.nodes)
    if body.autonomy is not None:
        chat = session.get(AgentSession, mission.session_id)
        if chat is None:
            raise HTTPException(409, "This mission has lost its lead chat.")
        chat.autonomy = _autonomy(body.autonomy)
        session.add(chat)
    session.add(mission)
    session.commit()
    session.refresh(mission)
    events.publish_mission(mission)
    return {"data": events.mission_out(mission)}


@router.post("/missions/{mission_id}/stop")
async def stop_mission(mission_id: int, tasks: bool = True, session: Session = Depends(get_session)) -> dict:
    mission = _mission(session, mission_id)
    mission.held = True  # the owner's Stop holds: the reconciler and a restart leave this lead asleep (docs/33)
    session.add(mission)
    session.commit()
    lead_stopped = await claude.stop(mission.session_id)
    stopped = await scheduler.stop_mission(mission_id, tasks)
    return {"data": {"lead": lead_stopped, "tasks": stopped}}


@router.post("/missions/{mission_id}/tasks", status_code=201)
async def create_task(mission_id: int, body: TaskSpec) -> dict:
    try:
        task = await scheduler.spawn(mission_id, body.model_dump())
    except scheduler.SpecError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": events.task_out(task)}


@router.get("/missions/{mission_id}/tickets")
def list_tickets(mission_id: int, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    tickets = ticketlib.by_mission(mission_id)
    return {"data": [events.ticket_out(t, ticketlib.plan_for(t.id)) for t in tickets]}


@router.post("/missions/{mission_id}/tickets", status_code=201)
async def create_ticket(mission_id: int, body: TicketCreate, session: Session = Depends(get_session)) -> dict:
    mission = _mission(session, mission_id)
    try:
        ticket = ticketlib.create(mission, body.model_dump(), actor="owner")
    except ticketlib.TicketError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": events.ticket_out(ticket, ticketlib.plan_for(ticket.id))}


@router.post("/missions/{mission_id}/tickets/approve")
def approve_plan(mission_id: int, session: Session = Depends(get_session)) -> dict:
    mission = _mission(session, mission_id)
    moved = ticketlib.approve_plan(mission, actor="owner")
    return {
        "data": [events.ticket_out(t, ticketlib.plan_for(t.id)) for t in moved],
        "moved": len(moved),
    }


@router.get("/tickets/{key}")
def get_ticket(key: str, session: Session = Depends(get_session)) -> dict:
    ticket = ticketlib.find(key)
    if ticket is None:
        raise HTTPException(404, "No such ticket.")
    with Session(engine) as s:
        from app.features.orchestra.models import TicketEvent

        events_tail = list(
            s.exec(
                select(TicketEvent).where(TicketEvent.ticket_id == ticket.id).order_by(TicketEvent.id.desc()).limit(100)
            ).all()
        )
    out = events.ticket_out(ticket, ticketlib.plan_for(ticket.id))
    out["events"] = [
        {"id": e.id, "at": e.at.isoformat(), "kind": e.kind, "actor": e.actor, "data": e.data}
        for e in reversed(events_tail)
    ]
    out["attempts"] = [events.task_out(t) for t in ticketlib.attempts(ticket.id)]
    return {"data": out}


@router.patch("/tickets/{key}")
def patch_ticket(key: str, body: TicketPatch, session: Session = Depends(get_session)) -> dict:
    ticket = ticketlib.find(key)
    if ticket is None:
        raise HTTPException(404, "No such ticket.")
    changed: dict = {}
    for field in ("title", "description", "kind", "size", "priority", "owns"):
        value = getattr(body, field)
        if value is not None:
            setattr(ticket, field, value)
            changed[field] = value
    if body.kind is not None and body.kind not in ticketlib.KINDS:
        raise HTTPException(422, f"Kind is one of {', '.join(ticketlib.KINDS)}.")
    if body.size is not None and str(body.size).upper() not in ticketlib.SIZES:
        raise HTTPException(422, f"Size is one of {', '.join(ticketlib.SIZES)}.")
    if body.criteria is not None:
        try:
            ticket.criteria = ticketlib.normalize_criteria(body.criteria)
        except ticketlib.TicketError as exc:
            raise HTTPException(422, str(exc)) from None
        changed["criteria"] = True
    if body.depends_on is not None:
        ticket.depends_on = [int(d) for d in body.depends_on]
        changed["depends_on"] = ticket.depends_on
    if changed:
        ticketlib.record(ticket, "edited", "owner", {"fields": list(changed)})
    for criterion_id, passed in (body.ticks or {}).items():
        from app.features.orchestra import verifier

        verifier.tick_owner(ticket, criterion_id, passed)
    if body.state is not None:
        try:
            ticketlib.transition(ticket, body.state, "owner", body.why or "moved by the owner")
        except ticketlib.TicketError as exc:
            raise HTTPException(422, str(exc)) from None
    fresh = ticketlib.find(key) or ticket
    events.publish_ticket(fresh, ticketlib.plan_for(fresh.id))
    return {"data": events.ticket_out(fresh, ticketlib.plan_for(fresh.id))}


@router.get("/tickets/{key}/attempts")
def ticket_attempts(key: str) -> dict:
    ticket = ticketlib.find(key)
    if ticket is None:
        raise HTTPException(404, "No such ticket.")
    return {"data": [events.task_out(t) for t in ticketlib.attempts(ticket.id)]}


@router.get("/tickets/{key}/diff")
async def ticket_diff(key: str, session: Session = Depends(get_session)) -> dict:
    ticket = ticketlib.find(key)
    if ticket is None:
        raise HTTPException(404, "No such ticket.")
    if not ticket.branch or not ticket.base_commit:
        return {"data": {"stat": "", "patch": "", "files": []}}
    mission = session.get(Mission, ticket.mission_id)
    repo = (mission.repo if mission and mission.repo else "") or str(workspace.root())
    try:
        shown = await worktree.diff(repo, ticket.base_commit, ticket.branch)
        files = await worktree.changed_files(repo, ticket.base_commit, ticket.branch)
    except worktree.WorktreeError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"data": {**shown, "files": files}}


@router.post("/tickets/{key}/start", status_code=201)
async def start_ticket(key: str, body: StartBody) -> dict:
    try:
        task = await scheduler.ticket_start(key, body.agent, body.role)
    except scheduler.SpecError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": events.task_out(task)}


@router.post("/tickets/{key}/answer", status_code=202)
async def answer_ticket(key: str, body: TextBody) -> dict:
    try:
        await scheduler.answer_ticket(key, body.text)
    except scheduler.SpecError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": {"answered": True}}


@router.post("/tickets/{key}/merge")
async def merge_ticket(key: str) -> dict:
    return {"data": await scheduler.merge_ticket(key)}


@router.get("/missions/{mission_id}/board")
def board(mission_id: int, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    out = []
    now = datetime.now(UTC)
    for task in _tasks(session, mission_id):
        numbers = metrics.for_task(task)
        minutes = 0
        if task.started_at:
            end = task.finished_at or now
            minutes = int((end - task.started_at).total_seconds() // 60)
        out.append(
            {
                "id": task.id,
                "agent": task.agent,
                "title": task.title,
                "status": task.status,
                "stalled": task.stalled,
                "review": task.review,
                "last_tool": numbers["last_tool"],
                "minutes": minutes,
                "cost_usd": numbers["cost_usd"],
            }
        )
    return {"data": out}


@router.get("/tasks/{task_id}")
def get_task(task_id: int, session: Session = Depends(get_session)) -> dict:
    task = _task(session, task_id)
    recent = session.exec(
        select(AgentMessage)
        .where(AgentMessage.session_id == task.session_id, AgentMessage.kind == "tool")
        .order_by(AgentMessage.id.desc())
        .limit(10)
    ).all()
    return {
        "data": {
            **events.task_out(task),
            "recent": [
                {
                    "name": (m.data or {}).get("name", ""),
                    "summary": m.content[:200],
                    "ok": bool((m.data or {}).get("ok")),
                    "ms": (m.data or {}).get("ms", 0),
                }
                for m in reversed(recent)
            ],
        }
    }


@router.get("/tasks/{task_id}/timeline")
def timeline(task_id: int, after: int = 0, session: Session = Depends(get_session)) -> dict:
    task = _task(session, task_id)
    if not task.session_id:
        return {"data": []}
    rows_ = session.exec(
        select(AgentMessage)
        .where(
            AgentMessage.session_id == task.session_id,
            AgentMessage.id > after,
            AgentMessage.kind.in_(("tool", "assistant")),
        )
        .order_by(AgentMessage.id)
        .limit(300)
    ).all()
    out = []
    for row in rows_:
        data = row.data or {}
        out.append(
            {
                "id": row.id,
                "kind": row.kind,
                "at": row.created_at.isoformat(),
                "name": data.get("name", ""),
                "text": row.content[:4000],
                "args": data.get("args"),
                "result": str(data.get("result") or "")[:2000],
                "ok": data.get("ok"),
                "ms": data.get("ms", 0),
            }
        )
    return {"data": out}


@router.post("/tasks/wait")
async def wait(body: WaitBody) -> dict:
    return {"data": await scheduler.wait_for(body.ids, body.max_s)}


@router.get("/tasks/{task_id}/result")
async def result(task_id: int, patch: bool = False, session: Session = Depends(get_session)) -> dict:
    task = _task(session, task_id)
    out = dict(task.result or {})
    if patch and task.branch and task.base_commit:
        mission = session.get(Mission, task.mission_id)
        repo = (mission.repo if mission and mission.repo else "") or str(workspace.root())
        try:
            out.update(await worktree.diff(repo, task.base_commit, task.branch))
        except worktree.WorktreeError as exc:
            out["patch_error"] = str(exc)
    return {"data": out}


@router.post("/tasks/{task_id}/message", status_code=202)
async def message(task_id: int, body: TextBody) -> dict:
    try:
        task = await scheduler.message(task_id, body.text)
    except scheduler.SpecError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": events.task_out(task)}


@router.post("/tasks/{task_id}/stop")
async def stop_task(task_id: int) -> dict:
    task = await scheduler.stop(task_id)
    if task is None:
        raise HTTPException(404, "No such task.")
    return {"data": events.task_out(task)}


@router.post("/tasks/{task_id}/resume")
async def resume_task(task_id: int) -> dict:
    try:
        task = await scheduler.resume(task_id)
    except scheduler.SpecError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": events.task_out(task)}


@router.post("/tasks/{task_id}/merge")
async def merge_task(task_id: int) -> dict:
    return {"data": await scheduler.merge(task_id)}


@router.post("/tasks/{task_id}/discard")
async def discard_task(task_id: int, body: DiscardBody) -> dict:
    try:
        out = await scheduler.discard(task_id, body.confirm)
    except scheduler.SpecError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": out}


# --- docs/31 Phase 8: the panel dock (agent detail, ticket inspector, waiting on you) ---------------------------


@router.get("/missions/{mission_id}/agents/{agent}")
def agent_detail(mission_id: int, agent: str, session: Session = Depends(get_session)) -> dict:
    """Everything the §15.4 agent panels need for one crew member, in batched queries (see metrics.mission_agent_detail)."""
    mission = _mission(session, mission_id)
    chat = session.get(AgentSession, mission.session_id)
    from app.features.crew import agents as crew

    roster = crew.sync()
    member = scheduler._member(mission_id, agent)  # a team member's node is named after it (arkhic-2), not its crew profile
    who = roster.get(member.agent if member else agent)
    autonomy = crew.autonomy_for(chat.autonomy if chat else "ask", who.profile_id if who else "worker")
    detail = metrics.mission_agent_detail(mission_id, agent, autonomy)
    if detail is None:
        raise HTTPException(404, f"This mission has no agent named {agent}.")
    return {"data": detail}


@router.get("/tickets/{key}/inspector")
def ticket_inspector(key: str, session: Session = Depends(get_session)) -> dict:
    """The §14.8 ticket inspector data. The diff is the separate /tickets/{key}/diff route, not repeated here."""
    ticket = ticketlib.find(key)
    if ticket is None:
        raise HTTPException(404, "No such ticket.")
    plan = ticketlib.plan_for(ticket.id)
    attempts = ticketlib.attempts(ticket.id)
    numbers = metrics.attempt_numbers(attempts)
    rows = list(
        session.exec(
            select(TicketEvent).where(TicketEvent.ticket_id == ticket.id).order_by(TicketEvent.id)
        ).all()
    )
    activity = [
        {"id": row.id, "at": row.at.isoformat(), "kind": row.kind, "actor": row.actor, "data": row.data or {}}
        for row in rows
    ]
    answers = [row for row in rows if row.kind == "answer"]
    blockers = [
        {
            "id": row.id,
            "at": row.at.isoformat(),
            "kind": row.kind,
            "actor": row.actor,
            "text": str((row.data or {}).get("text") or ""),
            "answered_at": next((a.at.isoformat() for a in answers if a.id > row.id), None),
        }
        for row in rows
        if row.kind in ("blocker", "question")
    ]
    now = datetime.now(UTC)
    attempt_rows = []
    for task in attempts:
        numbers_for_task = numbers.get(task.id, {"tokens": {"prompt": 0, "cached": 0, "completion": 0}, "cost_usd": 0.0, "models": []})
        duration = int(((task.finished_at or now) - task.started_at).total_seconds()) if task.started_at else 0
        attempt_rows.append(
            {
                "task_id": task.id,
                "session_id": task.session_id,
                "role": task.role,
                "agent": task.agent,
                "status": task.status,
                "started_at": task.started_at.isoformat() if task.started_at else None,
                "finished_at": task.finished_at.isoformat() if task.finished_at else None,
                "duration_s": duration,
                "tokens": numbers_for_task["tokens"],
                "cost_usd": numbers_for_task["cost_usd"],
                "models": numbers_for_task["models"],
                "model": ", ".join(numbers_for_task["models"]),
                "commit": (task.result or {}).get("commit", ""),
                "review": task.review,
            }
        )
    active = next((t for t in attempts if t.status in ("starting", "running", "waiting")), None)
    budget = None
    if active is not None:
        from app.foundation.config import settings

        spec_budget = (active.spec or {}).get("budget") or {}
        minutes = int(spec_budget.get("minutes") or settings.orchestra_task_minutes)
        token_budget = int(spec_budget.get("tokens") or 0)
        active_numbers = numbers.get(active.id, {"tokens": {"prompt": 0, "cached": 0, "completion": 0}})
        tokens_used = active_numbers["tokens"]["prompt"] + active_numbers["tokens"]["completion"]
        elapsed = int((now - active.started_at).total_seconds()) if active.started_at else 0
        shares = [elapsed / (minutes * 60)] if minutes else []
        if token_budget:
            shares.append(tokens_used / token_budget)
        budget = {
            "task_id": active.id,
            "minutes": minutes,
            "tokens_budget": token_budget,
            "elapsed_s": elapsed,
            "tokens_used": tokens_used,
            "burn": round(max(shares), 3) if shares else 0.0,
        }
    return {
        "data": {
            "ticket": events.ticket_out(ticket, plan),
            "criteria": ticket.criteria,
            "review": ticket.review,
            "blockers": blockers,
            "attempts": attempt_rows,
            "activity": activity,
            "budget": budget,
        }
    }


@router.get("/missions/{mission_id}/waiting")
def mission_waiting(mission_id: int, session: Session = Depends(get_session)) -> dict:
    """What waits on the owner in this mission. Read-only: nothing here approves or changes a ticket."""
    mission = _mission(session, mission_id)
    tickets = ticketlib.by_mission(mission_id)
    tasks = _tasks(session, mission_id)
    by_ticket = {ticket.id: ticket for ticket in tickets}
    by_session = {task.session_id: task for task in tasks if task.session_id}
    session_ids = [mission.session_id, *(t.session_id for t in tasks if t.session_id)]

    approval_rows = session.exec(
        select(AgentMessage)
        .where(AgentMessage.session_id.in_(session_ids), AgentMessage.kind == "approval")
        .order_by(AgentMessage.id)
    ).all()
    approvals = []
    for row in approval_rows:
        data = row.data or {}
        if data.get("state") != "pending" or data.get("from_chat"):  # a mirror card: the child's own card is listed
            continue
        task = by_session.get(row.session_id)
        ticket = by_ticket.get(task.ticket_id) if task and task.ticket_id else None
        approvals.append(
            {
                "message_id": row.id,
                "session_id": row.session_id,
                "task_id": task.id if task else None,
                "agent": task.agent if task else "",
                "ticket_key": ticket.key if ticket else "",
                "what": row.content,
                "at": row.created_at.isoformat(),
            }
        )

    plan = [
        {
            "key": ticket.key,
            "title": ticket.title,
            "size": ticket.size,
            "points": progress.points(ticket),
            "depends_on": ticket.depends_on,
            "created_at": ticket.created_at.isoformat(),
        }
        for ticket in tickets
        if ticket.state == "proposed"
    ]

    ticket_ids = [ticket.id for ticket in tickets]
    event_rows = (
        list(
            session.exec(
                select(TicketEvent)
                .where(TicketEvent.ticket_id.in_(ticket_ids), TicketEvent.kind.in_(("blocker", "question", "answer")))
                .order_by(TicketEvent.id)
            ).all()
        )
        if ticket_ids
        else []
    )
    by_events: dict[int, list[TicketEvent]] = {}
    for row in event_rows:
        by_events.setdefault(row.ticket_id, []).append(row)
    questions = []
    for ticket_id, rows_for_ticket in by_events.items():
        answers = [row for row in rows_for_ticket if row.kind == "answer"]
        ticket = by_ticket.get(ticket_id)
        for row in rows_for_ticket:
            if row.kind not in ("blocker", "question") or any(answer.id > row.id for answer in answers):
                continue
            questions.append(
                {
                    "ticket_key": ticket.key if ticket else "",
                    "title": ticket.title if ticket else "",
                    "state": ticket.state if ticket else "",
                    "kind": row.kind,
                    "text": str((row.data or {}).get("text") or ""),
                    "at": row.at.isoformat(),
                }
            )

    owner_criteria = []
    for ticket in tickets:
        if ticket.state in ("done", "wont_do"):
            continue
        for criterion in ticket.criteria or []:
            if not isinstance(criterion, dict) or criterion.get("check") != "owner":
                continue
            if (criterion.get("result") or {}).get("passed") is True:
                continue
            owner_criteria.append(
                {
                    "ticket_key": ticket.key,
                    "title": ticket.title,
                    "state": ticket.state,
                    "criterion_id": str(criterion.get("id") or ""),
                    "text": str(criterion.get("text") or ""),
                }
            )

    return {
        "data": {
            "approvals": approvals,
            "plan": plan,
            "questions": questions,
            "owner_criteria": owner_criteria,
            "count": len(approvals) + len(plan) + len(questions) + len(owner_criteria),
        }
    }


# --- team mode (owner decision 2026-11-14): Claude spawns its team once and keeps handing members tasks -----------


class TeamSpawnBody(BaseModel):
    members: list[dict]


class TeamAssignBody(BaseModel):
    member: str
    key: str
    role: str | None = None


class WaitBody(BaseModel):
    max_s: int = 120


@router.get("/missions/{mission_id}/team")
def team_status(mission_id: int, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    return {"data": scheduler.team_status(mission_id)}


@router.post("/missions/{mission_id}/team", status_code=201)
def team_spawn(mission_id: int, body: TeamSpawnBody, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    try:
        scheduler.team_spawn(mission_id, body.members)
    except scheduler.TeamError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": scheduler.team_status(mission_id)}


@router.post("/missions/{mission_id}/team/assign", status_code=201)
async def team_assign(mission_id: int, body: TeamAssignBody, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    ticket = ticketlib.find(body.key)
    if ticket is None or ticket.mission_id != mission_id:
        raise HTTPException(404, f"There is no ticket {body.key} in this mission.")
    try:
        task = await scheduler.ticket_start(body.key, role=body.role, member=body.member)
    except scheduler.SpecError as exc:
        raise HTTPException(422, str(exc)) from None
    return {"data": events.task_out(task)}


@router.post("/missions/{mission_id}/team/wait")
async def team_wait(mission_id: int, body: WaitBody, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    return {"data": await scheduler.team_wait(mission_id, body.max_s)}


@router.post("/missions/{mission_id}/team/{name}/release")
def team_release(mission_id: int, name: str, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    try:
        scheduler.team_release(mission_id, name)
    except scheduler.TeamError as exc:
        raise HTTPException(409, str(exc)) from None
    return {"data": scheduler.team_status(mission_id)}


@router.get("/tickets/{key}/file")
def ticket_file(key: str, path: str) -> dict:
    """Read one file from a ticket's worktree, read-only, so the lead can check the work it verifies (its own Claude
    file tools are confined to the mission repo, and worktrees live outside it)."""
    ticket = ticketlib.find(key)
    if ticket is None:
        raise HTTPException(404, "No such ticket.")
    if not ticket.worktree or not Path(ticket.worktree).is_dir():
        raise HTTPException(409, f"{ticket.key} has no worktree yet; start an attempt first.")
    root = Path(ticket.worktree).resolve()
    target = (root / path).resolve()
    if root != target and root not in target.parents:
        raise HTTPException(422, "That path leaves the ticket's worktree.")
    if target.is_dir():
        entries = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir() if p.name != ".git")
        return {"data": {"path": path, "dir": True, "entries": entries[:500]}}
    if not target.is_file():
        raise HTTPException(404, f"There is no {path} in {ticket.key}'s worktree.")
    raw = target.read_bytes()[:200_000]
    return {"data": {"path": path, "dir": False, "text": raw.decode(errors="replace"), "truncated": target.stat().st_size > 200_000}}


# --- docs/31 Phase 5: the owner talks to a mission's lead (Claude Code) ---------------------------------------


class SayBody(BaseModel):
    prompt: str


def message_source(request: Request) -> str:
    """"page" when a browser sent it from Sanctuary's own page, "api" for anything else (curl, a script, an agent). Page
    scripts cannot change either signal: Sec-Fetch-Site (sent only on HTTPS pages, like a dashboard served over HTTPS) or Origin
    (sent on every POST, and the only signal on a plain-HTTP page). It labels who wrote a message for the lead;
    it is not an access check (the token is that). Until 2026-11-15 it required x-forwarded-host, which only
    an HTTPS proxy adds, so on a plain-HTTP install every message the owner typed was labelled "api"."""
    if request.headers.get("sec-fetch-site") == "same-origin":
        return "page"
    origin = request.headers.get("origin")
    return "page" if origin and origin in settings.cors_origins else "api"


def _launch_lead(mission: Mission, chat: AgentSession | None, prompt: str) -> None:
    """One lead turn; when it ends with owner notes still unread (the owner wrote after its last tool call), the next
    turn starts at once with them, so nothing the owner says is ever dropped."""
    root = mission.session_id
    lines = []
    for provide in list(spawn.LEAD_CONTEXT):
        try:
            lines.append(provide(mission.id) or "")
        except Exception:  # noqa: BLE001 — a plugin's line is never worth losing the owner's turn
            log.exception("lead context provider failed")
    prompt = "".join(lines) + prompt
    rows.set_status(root, "running")  # the dev server's reload gate waits for a "running" chat; a lead turn is one
    events.mark(mission.id, "detail")
    task = claude.launch(
        root,
        prompt,
        by="person",
        autonomy=chat.autonomy if chat else "ask",
        lead_mission=mission.id,
        cwd=Path(mission.repo) if mission.repo else None,
    )
    mission_id = mission.id

    def after(_done) -> None:
        rows.set_status(root, "idle")
        events.mark(mission_id, "detail")
        asyncio.get_running_loop().call_later(1.0, _continue_lead, mission_id)

    task.add_done_callback(after)


def _continue_lead(mission_id: int) -> None:
    with Session(engine) as session:
        mission = session.get(Mission, mission_id)
        if mission is None or mission.status != "active" or "claude" not in (mission.nodes or []):
            return
        if claude.is_running(mission.session_id) or claude.lock(mission.session_id).locked():
            return
        taken = scheduler.take_notes(mission_id)
        if not taken:
            return
        chat = session.get(AgentSession, mission.session_id)
        session.expunge(mission)
    _launch_lead(mission, chat, scheduler.notes_prompt(taken))


RESUME_PROMPT = (
    "The Sanctuary backend restarted and cut your last turn off; your conversation is intact. Carry on with the mission: "
    "check team_status and ticket_list, put idle members back to work, and tell the owner in one line what you resumed."
)


def resume_leads() -> None:
    """Startup: a lead turn the restart cut off (engine.recover marked it interrupted and stopped its process) carries on
    in the same Claude session, so a mission survives a backend restart instead of going quiet."""
    with Session(engine) as session:
        missions = list(session.exec(select(Mission).where(Mission.status == "active")).all())
        for mission in missions:
            if "claude" not in (mission.nodes or []) or mission.origin != "page" or mission.held:
                continue
            if claude.is_running(mission.session_id):
                continue
            last = (claude.turns(mission.session_id) or [None])[-1]
            if not last or last.get("status") != "interrupted":
                continue
            chat = session.get(AgentSession, mission.session_id)
            session.expunge(mission)
            log.info("resuming the lead of mission m%s after a restart", mission.id)
            notes = scheduler.take_notes(mission.id)
            _launch_lead(mission, chat, RESUME_PROMPT + (f"\n\n{scheduler.notes_prompt(notes)}" if notes else ""))


RECONCILE_PROMPT = (
    "You went quiet with the mission unfinished (docs/33): a lead run may have ended — Claude usage, a crash — while "
    "tickets still needed you. Carry on: check team_status and ticket_list, review and merge what is ready, promote and "
    "assign what is waiting, put idle members back to work, and tell the owner in one line what you picked back up."
)

# Anti-thrash state for the reconciler: mission id -> {"fp": actionable fingerprint, "at": last wake, "strikes": int}.
_reconcile_state: dict[int, dict] = {}


def _reconcile_once() -> None:
    """One pass: re-wake any active mission whose lead is asleep while actionable work remains (docs/33 §2.1). The thrash
    guard waits for the board to change, or for a cooldown within a retry budget, so a lead that wakes and does nothing
    never loops on the owner's usage."""
    with Session(engine) as session:
        missions = list(session.exec(select(Mission).where(Mission.status == "active")).all())
    now = datetime.now(UTC)
    live = set()
    for row in missions:
        mission_id = row.id
        if "claude" not in (row.nodes or []) or row.origin != "page" or row.held:
            continue
        if claude.is_running(row.session_id) or claude.lock(row.session_id).locked():
            continue
        if scheduler.unread_notes(mission_id):  # the normal note path owns this; don't double-drive
            continue
        actionable = ticketlib.actionable_for_lead(ticketlib.by_mission(mission_id))
        if not actionable:
            _reconcile_state.pop(mission_id, None)
            continue
        live.add(mission_id)
        fp = "|".join(actionable)
        prev = _reconcile_state.get(mission_id)
        if prev is not None and prev["fp"] == fp:
            cooled = (now - prev["at"]).total_seconds() >= settings.orchestra_reconcile_cooldown_s
            if not cooled or prev["strikes"] >= settings.orchestra_reconcile_max_retries:
                continue
            strikes = prev["strikes"] + 1
        else:
            strikes = 0
        _reconcile_state[mission_id] = {"fp": fp, "at": now, "strikes": strikes}
        with Session(engine) as session:
            mission = session.get(Mission, mission_id)
            if mission is None or mission.status != "active":
                continue
            if claude.is_running(mission.session_id) or claude.lock(mission.session_id).locked():
                continue
            chat = session.get(AgentSession, mission.session_id)
            session.expunge(mission)
        log.info("reconciler re-waking the lead of mission m%s (%d actionable, strike %d)", mission_id, len(actionable), strikes)
        _launch_lead(mission, chat, RECONCILE_PROMPT)
    for stale in [m for m in _reconcile_state if m not in live]:
        _reconcile_state.pop(stale, None)


async def _reconcile_loop() -> None:
    """The reconciler heartbeat; stays alive across a failing pass. orchestra_reconcile_s = 0 turns it off."""
    while True:
        period = settings.orchestra_reconcile_s
        if period <= 0:
            return
        await asyncio.sleep(period)
        try:
            _reconcile_once()
        except Exception:  # a bad pass must never end the heartbeat
            log.exception("the lead reconciler pass failed")


def _note_out(note) -> dict:
    return {
        "id": note.id,
        "text": note.text,
        "source": note.source,
        "at": note.created_at.isoformat(),
        "read_at": note.read_at.isoformat() if note.read_at else None,
    }


@router.post("/missions/{mission_id}/say", status_code=202)
async def say(mission_id: int, body: SayBody, request: Request, session: Session = Depends(get_session)) -> dict:
    """The owner talks to the lead (docs/31 §5, §7). Never refused for being busy: while a lead turn runs the words wait
    as a note the lead reads at its next sanctuary tool call; otherwise a turn starts now.

    The prompt is never logged (docs/30 rule 12): it lives once, in the note or the lead chat's turn record."""
    mission = _mission(session, mission_id)
    if "claude" not in (mission.nodes or []):
        raise HTTPException(409, "This mission has no Claude node yet; add Claude from the Nodes panel first.")
    prompt = (body.prompt or "").strip()
    if not prompt:
        raise HTTPException(422, "Give Claude a task.")
    root = mission.session_id
    if mission.held:  # the owner speaks again: the hold is over
        mission.held = False
        session.add(mission)
        session.commit()
    if claude.is_running(root) or claude.lock(root).locked():
        note = scheduler.add_note(mission.id, prompt, message_source(request))
        return {"data": {"started": False, "queued": True, "note": _note_out(note), "root": root, "mission": mission.id}}
    earlier = scheduler.take_notes(mission.id)  # anything still unread goes first, in order
    chat = session.get(AgentSession, mission.session_id)
    prompt = scheduler.labelled(prompt, message_source(request))
    if earlier:
        prompt = scheduler.notes_prompt(earlier) + f"\n\nAnd now: {prompt}"
    _launch_lead(mission, chat, prompt)
    return {"data": {"started": True, "queued": False, "root": root, "mission": mission.id}}


@router.get("/missions/{mission_id}/notes")
def lead_notes(mission_id: int, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    return {"data": [_note_out(note) for note in scheduler.notes(mission_id)]}


@router.post("/missions/{mission_id}/notes/take")
def take_lead_notes(mission_id: int, session: Session = Depends(get_session)) -> dict:
    """The MCP server calls this around every lead tool call: unread owner notes, now marked read."""
    _mission(session, mission_id)
    return {"data": [_note_out(note) for note in scheduler.take_notes(mission_id)]}
