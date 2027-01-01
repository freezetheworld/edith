"""Panels the agent and the person share. The agent can open, close and move them with one tool, the person with the
dashboard's buttons; both are logged as `panel.request` events with who asked and why, and the person always wins.

The `panels` plugin owns the tool, the prompt note and the Tools panel; the plugins that provide the other panels own those.
"""

from sqlmodel import Session

from app.agent.context import section
from app.agent.registry import tool
from app.agent.types import Tool, ToolContext, ToolResult
from app.features.panels import state
from app.features.panels.registry import PANELS
from app.foundation.models import AgentSession


def layout_line(view: dict) -> str:
    grid = view.get("grid")
    if not grid:
        return "Layout: one row, left to right in the order above; the dashboard stacks panels by itself when the room is short."
    who = "the person" if view.get("grid_by") == state.PERSON else "you"
    return (
        "Layout (columns left to right, each top to bottom), arranged by "
        + who
        + ": "
        + " ".join(f"[{', '.join(c)}]" for c in grid)
    )


def describe(view: dict) -> str:
    lines = []
    for p in view["panels"]:
        if p["id"] == "chat":
            now = "always shown; it cannot be closed or hidden"
        elif p["open"] is None:
            now = "nobody has decided (it opens by itself when it has something to show)"
        else:
            now = f"{'open' if p['open'] else 'closed'}, by {'the person' if p['open_by'] == state.PERSON else 'you'}"
        lines.append(f"- {p['id']}: {p['summary']}. {now}")
    lines.append(layout_line(view))
    return "\n".join(lines)


def refresh(tool_entry: Tool) -> None:
    """Rebuild the panel list in the schema at call time, so a published panel or a new one appears on its own."""
    tool_entry.description = (
        f"Show the person something beside the chat: open, close, move or arrange the dashboard panels ({', '.join(PANELS)}) "
        "or list them. arrange lays them out as a grid: `columns` is a list of columns left to right, each a list of "
        'panel ids stacked top to bottom, at most 3 per column, e.g. [["chat"], ["tools", "terminals"], ["sources"]]; '
        "it also opens the panels it lists. reset hands the layout back to the default. "
        "The chat is always shown, cannot be closed and keeps a column to itself; the browser always sits on the right "
        "and is not part of the grid. Give a one-sentence reason; the person sees it. Their own choices always win and "
        "you are told when one blocks you, unless the person asked you for that change in their own words: then pass "
        "asked=true and it goes through. Do not use it for anything else."
    )
    tool_entry.parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["list", *state.ACTIONS, *state.LAYOUT_ACTIONS]},
            "panel": {"type": "string", "enum": list(PANELS)},
            "reason": {"type": "string", "description": "Why, in one short sentence."},
            "position": {"type": "integer", "description": "For move: 0 is leftmost."},
            "asked": {
                "type": "boolean",
                "description": "True only when the person asked you in their own words for this change to a panel they opened, closed or moved themselves.",
            },
            "columns": {
                "type": "array",
                "description": "For arrange: columns left to right, each a list of panel ids from top to bottom.",
                "items": {
                    "type": "array",
                    "items": {"type": "string", "enum": [p for p in PANELS if p not in state.OUTSIDE_GRID]},
                },
            },
        },
        "required": ["action"],
    }


@section("panels", 80, tier="stable")
def panels_section(session: Session, agent: AgentSession) -> str:
    view = state.read(agent.id)
    decided = [p for p in view["panels"] if p["open_by"] == state.PERSON or p["order_by"] == state.PERSON]
    if not decided and view.get("grid_by") != state.PERSON:
        return ""
    mine = ", ".join(
        f"{p['id']} ({'open' if p['open'] else 'closed'})" for p in decided if p["open_by"] == state.PERSON
    )
    return (
        "## Panels\nThe person arranged their dashboard and their choices stand: "
        + (mine or "they arranged the panels")
        + ". You cannot change these. If they want one changed, they can use the button above the chat."
    )


@tool(
    "panel",
    "",  # rebuilt from PANELS at call time by refresh(), so every panel appears automatically
    {},
    dynamic=refresh,
)
async def panel(args: dict, ctx: ToolContext) -> ToolResult:
    action = str(args.get("action", ""))
    if action == "list":
        return ToolResult(text=describe(state.read(ctx.session.id)), summary="Looked at the panels")
    name = str(args.get("panel", ""))
    reason = str(args.get("reason", "")).strip()
    if action in state.LAYOUT_ACTIONS and reason:
        columns = None if action == "reset" else args.get("columns")
        if action == "arrange" and not isinstance(columns, list):
            return ToolResult(
                text='Give `columns`, e.g. [["chat"], ["tools", "terminals"]].', summary="Panels: bad request", ok=False
            )
        view, why = state.arrange(ctx.session.id, columns, state.AGENT, reason)
        if why:
            return ToolResult(text=f"Not done. {why}", summary="Arrange panels: refused", ok=False)
        return ToolResult(
            text=f"Done.\n{describe(view)}",
            summary="Arranged the panels" if columns is not None else "Reset the panel layout",
        )
    if action not in state.ACTIONS or not reason:
        return ToolResult(
            text="Give an action (list, open, close, move, arrange or reset) and, to change a panel, a one-sentence reason.",
            summary="Panel: bad request",
            ok=False,
        )
    view, why = state.request(
        ctx.session.id, name, action, state.AGENT, reason, args.get("position"), asked=bool(args.get("asked"))
    )
    if why:
        return ToolResult(text=f"Not done. {why}", summary=f"Panel {name}: refused", ok=False)
    return ToolResult(text=f"Done: {action} {name}.\n{describe(view)}", summary=f"{action.capitalize()} {name}")
