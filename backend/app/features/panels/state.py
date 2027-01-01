"""Who opened, closed or moved which panel, folded from the logged `panel.request` events (no table of its own).

Rule: the person's choice always wins, and the agent may only change it when the person asks it to. A panel the person
last opened or closed is changed by the agent only when the request carries `asked` (the person asked for it in their own
words); otherwise it is refused. Once the person has moved any panel or arranged the grid the agent cannot rearrange them,
since moving one shifts the rest; the person hands the arrangement back with `reset`. The agent's attempts are logged too
(with `refused`), so what it tried is never hidden. A panel nobody has decided about opens by itself when it has
something to show.

The grid: `arrange` stores the panels as columns, left to right, each a stack of panels top to bottom. The chat always has a
column of its own and the browser is not part of the grid (it sits on the right). Without a grid each panel is its own
column and the dashboard stacks them by itself when the room is short.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from sqlmodel import Session, select

from app.agent import live_bus
from app.agent.adapters.store_sql import SqlStore
from app.core import Event
from app.features.panels.registry import PANELS, Panel
from app.foundation.db import engine
from app.foundation.models import AgentEvent

EVENT = "panel.request"
PERSON, AGENT = "person", "agent"
ACTIONS = ("open", "close", "move")
LAYOUT_ACTIONS = ("arrange", "reset")
PER_COLUMN = 3  # more than three panels in one column leaves none of them readable
OUTSIDE_GRID = ("browser",)


def normalize(columns: object, known: Iterable[str]) -> list[list[str]]:
    """A grid that can be drawn: known panels once each, the chat alone in its column, no empty or overfull columns."""
    allowed = set(known) - set(OUTSIDE_GRID)
    seen: set[str] = set()
    out: list[list[str]] = []
    for column in columns if isinstance(columns, list) else []:
        stack = [p for p in (column if isinstance(column, list) else [column]) if isinstance(p, str)]
        stack = [p for p in stack if p in allowed and not (p in seen or seen.add(p))]
        if "chat" in stack:  # the chat keeps the full height: whatever was stacked with it gets the next column
            rest = [p for p in stack if p != "chat"]
            out += [["chat"]] + ([rest] if rest else [])
            continue
        out += [stack[i : i + PER_COLUMN] for i in range(0, len(stack), PER_COLUMN)]
    return out


def fold(events: Iterable[Event], registry: Mapping[str, Panel]) -> dict:
    """The panels in order, each with its open state (None: nobody decided) and who decided it and why."""
    order = sorted(registry, key=lambda pid: registry[pid].order)  # a reloaded plugin's panel keeps its place
    state: dict[str, dict[str, Any]] = {
        pid: {"open": None, "open_by": None, "order_by": None, "reason": "", "at": 0.0} for pid in registry
    }
    default = list(order)
    grid: list[list[str]] | None = None
    grid_by: str | None = None
    for e in events:
        d = e.data
        pid = d.get("panel")
        if e.type != EVENT or d.get("refused"):
            continue
        if d.get("action") == "arrange":
            grid = normalize(d.get("columns"), registry)
            placed = [p for column in grid for p in column]
            order = placed + [p for p in order if p not in placed]  # the row order follows the grid, left to right
            grid_by = d.get("by")
            continue
        if d.get("action") == "reset":  # back to the default row, and nobody holds the arrangement any more
            order, grid, grid_by = list(default), None, None
            for s in state.values():
                s["order_by"] = None
            continue
        if pid not in state:
            continue
        s = state[pid]
        if d.get("action") in ("open", "close"):
            s.update(open=d["action"] == "open", open_by=d.get("by"), reason=d.get("reason", ""), at=e.ts)
        elif d.get("action") == "move":
            order.remove(pid)
            order.insert(max(0, min(int(d.get("position") or 0), len(order))), pid)
            s.update(order_by=d.get("by"), reason=d.get("reason", ""), at=e.ts)
            grid = None  # a move is a one-row arrangement
    if grid is not None:  # a panel added since the grid was made gets a column of its own, where the order puts it
        placed = {p for column in grid for p in column}
        grid = grid + [[p] for p in order if p not in placed and p not in OUTSIDE_GRID]
        grid = [[p for p in column if p in registry] for column in grid]
        grid = [column for column in grid if column]
    return {
        "grid": grid,
        "grid_by": grid_by,
        "panels": [
            {
                "id": pid,
                "title": registry[pid].title,
                "summary": registry[pid].summary,
                "order": registry[pid].order,
                "icon": registry[pid].icon,
                "kind": registry[pid].kind,
                "wide": registry[pid].wide,
                "auto_open_on": list(registry[pid].auto_open_on),
                "source": registry[pid].source,
                **state[pid],
                "at": state[pid]["at"] * 1000,
            }
            for pid in order
        ],
    }


def refusal(view: dict, panel: str, action: str, by: str, asked: bool = False) -> str:
    """Why this request may not be carried out, or "" when it may. Only the agent can be refused."""
    entry = next((p for p in view["panels"] if p["id"] == panel), None)
    if entry is None:
        return f"There is no panel called {panel!r}. The panels are: {', '.join(p['id'] for p in view['panels'])}."
    if action == "move" and panel == "browser":
        return "The browser always sits to the right of the other panels, so it cannot be moved."
    if panel == "chat" and action == "close":
        return "The chat panel is always shown and cannot be closed."
    if by != AGENT:
        return ""
    if action in ("open", "close") and entry["open_by"] == PERSON and not asked:
        did = "opened" if entry["open"] else "closed"
        return f"The person {did} {entry['title']} themselves, so their choice stands and you cannot change it. If they want it changed, they can use the button above the chat, or ask you to."
    if action == "move" and arranged_by_person(view):
        return "The person arranged these panels themselves, so they stay as they are."  # moving any panel would shift theirs
    return ""


def arranged_by_person(view: dict) -> bool:
    return view.get("grid_by") == PERSON or any(p["order_by"] == PERSON for p in view["panels"])


def read(session_id: int) -> dict:
    with Session(engine) as s:
        rows = s.exec(
            select(AgentEvent)
            .where(AgentEvent.session_id == session_id, AgentEvent.type == EVENT)
            .order_by(AgentEvent.id)
        ).all()
    return fold([Event(r.type, r.session_id, dict(r.data or {}), id=r.id or 0, ts=r.ts) for r in rows], PANELS)


def request(
    session_id: int,
    panel: str,
    action: str,
    by: str,
    reason: str = "",
    position: int | None = None,
    asked: bool = False,
) -> tuple[dict, str]:
    """Log the request and, if it is allowed and changes something, make it so. Returns (state, refusal): a refusal is "" when carried out.

    `asked`: the person asked the agent for this change in their own words, so it may overrule their own earlier choice."""
    view = read(session_id)
    why = refusal(view, panel, action, by, asked)
    entry = next((p for p in view["panels"] if p["id"] == panel), None)
    if why and entry is None:  # nothing to log against: not a panel
        return view, why
    unchanged = (
        by == AGENT
        and entry is not None
        and not why
        and ((action == "open" and entry["open"] is True) or (action == "close" and entry["open"] is False))
    )
    if not unchanged:
        data: dict[str, Any] = {"panel": panel, "action": action, "by": by, "reason": reason}
        if position is not None:
            data["position"] = position
        if asked:
            data["asked"] = True
        if why:
            data["refused"] = why
        SqlStore().append(Event(EVENT, session_id, data))
    view = read(session_id)
    if not why and not unchanged:
        live_bus.publish(
            {
                "type": "panels",
                "session_id": session_id,
                "state": view,
                "by": by,
                "panel": panel,
                "action": action,
                "reason": reason,
            }
        )
    return view, why


def arrange(session_id: int, columns: list | None, by: str, reason: str = "") -> tuple[dict, str]:
    """Lay the panels out as columns (`columns`), or with `columns` None hand the layout back to the default (`reset`).

    The agent cannot change an arrangement the person made, and its grid opens the panels it lists unless the person
    closed them. Returns (state, refusal) like `request`."""
    view = read(session_id)
    action = "reset" if columns is None else "arrange"
    why = ""
    grid: list[list[str]] = []
    if by == AGENT and arranged_by_person(view):
        why = (
            "The person arranged these panels themselves, so they stay as they are. They can hand the layout back with "
            "Layout → Auto above the chat."
        )
    elif columns is not None:
        known = [p["id"] for p in view["panels"]]
        grid = normalize(columns, known)
        unknown = sorted({p for c in columns if isinstance(c, list) for p in c if isinstance(p, str)} - set(known))
        if unknown:
            why = f"There is no panel called {', '.join(unknown)}. The panels are: {', '.join(known)}."
        elif not grid:
            why = 'Give the columns as lists of panel ids, left to right, e.g. [["chat"], ["tools", "terminals"]].'
    data: dict[str, Any] = {"panel": "*", "action": action, "by": by, "reason": reason}
    if columns is not None:
        data["columns"] = grid or columns
    if why:
        data["refused"] = why
    SqlStore().append(Event(EVENT, session_id, data))
    if why:
        return read(session_id), why
    if by == AGENT:  # a panel the agent lays out is one it wants seen
        for p in view["panels"]:
            listed = any(p["id"] in c for c in grid)
            if listed and p["open"] is not True and p["open_by"] != PERSON and p["id"] != "chat":
                SqlStore().append(
                    Event(EVENT, session_id, {"panel": p["id"], "action": "open", "by": by, "reason": reason})
                )
    view = read(session_id)
    live_bus.publish(
        {
            "type": "panels",
            "session_id": session_id,
            "state": view,
            "by": by,
            "panel": "*",
            "action": action,
            "reason": reason,
        }
    )
    return view, ""
