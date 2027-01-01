"""The orchestra's live events and payloads, through the one bus the SSE stream already reads (§8.1).

`task` goes out on every status, review or stalled change. A tool pulse needs no orchestra event: the child's tool rows
already arrive as `{"type": "message", "session_id": …}`.
"""

import asyncio
import json
import logging
import time

from app.agent import live_bus
from app.features.orchestra import metrics, progress
from app.features.orchestra.models import AgentTask, Mission, Ticket


def mission_out(mission: Mission) -> dict:
    return {
        "id": mission.id,
        "session_id": mission.session_id,
        "title": mission.title,
        "origin": mission.origin,
        "repo": mission.repo,
        "base_ref": mission.base_ref,
        "key_prefix": mission.key_prefix,
        "status": mission.status,
        "nodes": list(mission.nodes or []),
        "created_at": mission.created_at.isoformat(),
        "updated_at": mission.updated_at.isoformat(),
    }


def ticket_out(ticket: Ticket, plan: list | None = None) -> dict:
    return {
        "id": ticket.id,
        "mission_id": ticket.mission_id,
        "key": ticket.key,
        "title": ticket.title,
        "description": ticket.description,
        "kind": ticket.kind,
        "size": ticket.size,
        "priority": ticket.priority,
        "state": ticket.state,
        "owns": ticket.owns,
        "criteria": ticket.criteria,
        "depends_on": ticket.depends_on,
        "parent_id": ticket.parent_id,
        "branch": ticket.branch,
        "worktree": ticket.worktree,
        "base_commit": ticket.base_commit,
        "review": ticket.review,
        "created_by": ticket.created_by,
        "points": progress.points(ticket),
        "progress": progress.progress(ticket, plan),
        "created_at": ticket.created_at.isoformat(),
        "updated_at": ticket.updated_at.isoformat(),
        "started_at": ticket.started_at.isoformat() if ticket.started_at else None,
        "done_at": ticket.done_at.isoformat() if ticket.done_at else None,
    }


def task_out(task: AgentTask, numbers: dict | None = None) -> dict:
    return {
        "id": task.id,
        "mission_id": task.mission_id,
        "session_id": task.session_id,
        "ticket_id": task.ticket_id,
        "member_id": task.member_id,
        "role": task.role,
        "agent": task.agent,
        "title": task.title,
        "spec": task.spec,
        "status": task.status,
        "review": task.review,
        "stalled": task.stalled,
        "depends_on": task.depends_on,
        "isolation": task.isolation,
        "worktree": task.worktree,
        "branch": task.branch,
        "base_commit": task.base_commit,
        "result": task.result,
        "created_at": task.created_at.isoformat(),
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "metrics": numbers if numbers is not None else metrics.for_task(task),
    }


def publish_mission(mission: Mission) -> None:
    live_bus.publish({"type": "orchestra", "kind": "mission", "mission": mission_out(mission)})
    mark(mission.id, "detail")


def publish_task(task: AgentTask, numbers: dict | None = None) -> None:
    live_bus.publish(
        {"type": "orchestra", "kind": "task", "mission_id": task.mission_id, "task": task_out(task, numbers)}
    )
    mark(task.mission_id, "detail", "board", "agents", "team", "waiting")


def publish_ticket(ticket: Ticket, plan: list | None = None) -> None:
    live_bus.publish(
        {
            "type": "orchestra",
            "kind": "ticket",
            "mission_id": ticket.mission_id,
            "ticket": ticket_out(ticket, plan),
        }
    )
    mark(ticket.mission_id, "detail", "board", "agents", "waiting")


def publish_move(mission_id: int, ticket_key: str, from_agent: str, to_agent: str, state: str) -> None:
    """A ticket chip: Claude -> agent on a start, agent -> Claude on done/failed, or a plain state change."""
    live_bus.publish(
        {
            "type": "orchestra",
            "kind": "move",
            "mission_id": mission_id,
            "ticket_key": ticket_key,
            "from_agent": from_agent,
            "to_agent": to_agent,
            "state": state,
            "at": int(time.time() * 1000),
        }
    )
    mark(mission_id, "agents", "board")


def publish_team(mission_id: int) -> None:
    """The team changed (a member spawned or released): the page refetches /agents, where members are drawn."""
    live_bus.publish({"type": "orchestra", "kind": "team", "mission_id": mission_id})
    mark(mission_id, "team", "agents")


# --- mission frames: live deltas -------------------------------------------------------------------------------------
# Every orchestra change marks its mission dirty (mark). While a page watches the mission, one builder per mission
# sends at most one frame every FRAME_S (a status, ticket, team or note change) or METRICS_S (tokens, cost, progress
# from tool calls): the parts that changed, each diffed against what the watchers last got, so a frame carries only the
# rows that changed. The parts are the routes' own payloads (one code path); GET /missions/{id}/snapshot is all of them
# at once, for a page that opens a mission, reconnects or misses a frame (seq has a gap).

log = logging.getLogger(__name__)
FRAME_S = 0.25
METRICS_S = 1.0
PARTS = ("detail", "board", "agents", "waiting", "team", "notes")
# How each part is diffed: None = replaced whole; "field" = a list of rows keyed by that field; a dict = an object whose
# named list fields are keyed rows (its other fields are replaced when they change). frontend: lib/live-store.ts KEYS.
KEYS = {
    "detail": {"tasks": "id", "tickets": "key"},
    "board": "id",
    "agents": {"agents": "agent"},
    "waiting": None,
    "team": "name",
    "notes": "id",
}
_dirty: dict[int, set[str]] = {}
_due: dict[int, float] = {}
_handles: dict[int, asyncio.TimerHandle] = {}
_busy: set[int] = set()
_sent: dict[int, dict] = {}
_seq: dict[int, int] = {}


def mark(mission_id: int | None, *parts: str, slow: bool = False) -> None:
    """Something in this mission changed; safe from any thread. No parts = all of them."""
    if mission_id:
        live_bus.call_soon(_mark, int(mission_id), parts or PARTS, slow)


def _mark(mission_id: int, parts, slow: bool) -> None:
    if not live_bus.watched(mission_id):
        _dirty.pop(mission_id, None)
        _sent.pop(mission_id, None)  # nobody shows it; the next page to watch it starts from a snapshot
        return
    _dirty.setdefault(mission_id, set()).update(parts)
    if mission_id in _busy:
        return  # the frame being built looks at _dirty again when it ends
    loop = live_bus.loop()
    if loop is None:
        return
    due = loop.time() + (METRICS_S if slow else FRAME_S)
    handle = _handles.get(mission_id)
    if handle is not None and _due.get(mission_id, due) <= due:
        return  # a frame is already due sooner
    if handle is not None:
        handle.cancel()
    _due[mission_id] = due
    _handles[mission_id] = loop.call_at(due, _start, mission_id)


def _start(mission_id: int) -> None:
    _handles.pop(mission_id, None)
    _due.pop(mission_id, None)
    task = asyncio.get_running_loop().create_task(_flush(mission_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


_tasks: set[asyncio.Task] = set()


def _plain(value):
    """The JSON the page gets, so a comparison never trips on a datetime that serialises the same."""
    return json.loads(json.dumps(value, default=str))


def compute(mission_id: int, parts) -> dict:
    """The routes' own payloads for these parts (sync: run it in a thread)."""
    from sqlmodel import Session

    from app.features.orchestra import router
    from app.foundation.db import engine

    build = {
        "detail": router.get_mission,
        "board": router.board,
        "agents": router.mission_agents,
        "waiting": router.mission_waiting,
        "team": router.team_status,
        "notes": router.lead_notes,
    }
    out = {}
    with Session(engine) as session:
        for part in PARTS:
            if part in parts:
                out[part] = _plain(build[part](mission_id, session)["data"])
    return out


def _list_diff(old: list | None, new: list, key: str) -> dict | None:
    if old is None:
        return {"replace": new}
    before = {row.get(key): row for row in old}
    upsert = [row for row in new if before.get(row.get(key)) != row]
    keys = [row.get(key) for row in new]
    remove = [k for k in before if k not in set(keys)]
    out: dict = {}
    if upsert:
        out["upsert"] = upsert
    if remove:
        out["remove"] = remove
    if keys != [row.get(key) for row in old]:
        out["order"] = keys
    return out or None


def diff(old, new, spec):
    """What turns `old` into `new` under `spec` (KEYS); None when nothing changed."""
    if old is None or spec is None or not isinstance(new, (dict, list)) or type(old) is not type(new):
        return None if old == new else {"replace": new}
    if isinstance(spec, str):
        return _list_diff(old, new, spec)
    changed = {k: v for k, v in new.items() if k not in spec and old.get(k) != v}
    lists = {}
    for field, key in spec.items():
        d = _list_diff(old.get(field), new.get(field) or [], key)
        if d is not None:
            lists[field] = d
    if not changed and not lists:
        return None
    out: dict = {}
    if changed:
        out["set"] = changed
    if lists:
        out["lists"] = lists
    return out


async def _flush(mission_id: int) -> None:
    _busy.add(mission_id)
    try:
        parts = _dirty.pop(mission_id, set())
        if not parts or not live_bus.watched(mission_id):
            return
        try:
            values = await asyncio.to_thread(compute, mission_id, parts)
        except Exception as exc:  # noqa: BLE001 — a deleted mission or a bad row must not stop the next frames
            log.debug("mission %s frame skipped: %r", mission_id, exc)
            return
        sent = _sent.setdefault(mission_id, {})
        frame = {}
        for part, value in values.items():
            d = diff(sent.get(part), value, KEYS[part])
            if d is not None:
                frame[part] = d
                sent[part] = value
        if frame:
            seq = _seq[mission_id] = _seq.get(mission_id, 0) + 1
            live_bus.publish(
                {
                    "type": "orchestra",
                    "kind": "frame",
                    "mission_id": mission_id,
                    "seq": seq,
                    "watch": mission_id,
                    "parts": frame,
                }
            )
    finally:
        _busy.discard(mission_id)
        if _dirty.get(mission_id):
            _mark(mission_id, (), False)


def snapshot(mission_id: int) -> dict:
    """Every part now, with the seq of the last frame sent: the page applies only frames after it. A frame follows
    shortly with anything that changed while this was read, so a race between the two heals itself."""
    seq = _seq.get(mission_id, 0)
    values = compute(mission_id, PARTS)
    mark(mission_id)
    return {"seq": seq, **values}
