"""delegate: hand independent tasks to specialist agents (child chats on the same core) and get their answers back.

Each task can name an agent from the crew (see app/features/crew/agents.py): its own role, tools, preferred models and budget. Without a
name the task goes to a general worker. A chat starts as many at once as its crew size allows (2, 4, 6 or 8; cheap mode caps it at 2).
Specialists cannot delegate further. A specialist never does
more on its own than the chat that started it allows (and never more than its own ceiling); anything it needs approval for is
shown in this chat as well as its own. Stop on this chat stops them too: they run inside this turn.
"""

import asyncio
from difflib import SequenceMatcher

from sqlmodel import Session

from app.agent import modes
from app.agent.registry import PROFILES, tool
from app.agent.types import ACT, ToolContext, ToolResult
from app.features.crew import children
from app.features.safety import injection
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentSession

MAX_TASKS = 8  # the most a chat may allow (its crew_size, 2/4/6/8; see api/agent.py)
DEFAULT_TASKS = 4  # a chat without a chosen size
CHEAP_TASKS = 2
SAME_TASK = 0.9


async def _run_child(task: str, who, parent: AgentSession, spawned: list[int]) -> str:  # who: an agents.Agent, or None for a general worker
    cid = children.make_child(task, who, parent)
    spawned.append(cid)
    return await children.run_child(cid, who, PROFILES[who.profile_id if who else "worker"])


@tool(
    "delegate",
    f"Give up to {MAX_TASKS} independent tasks to specialist agents that run at the same time, then read their answers. Each task is "
    "{task, agent}: the task must be self-contained (the agent sees only that text); agent is optional and names who should do it "
    "(without one, a general worker does). This chat may allow fewer than that; any extra tasks are reported back, not started. "
    "Specialists only do as much on their own as this chat allows, and anything needing your "
    "approval is shown here. Good for splitting work: a spec, a build, a review, research. The crew is listed in the delegate pack notes.",
    {
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array",
                "maxItems": MAX_TASKS,
                "items": {
                    "type": "object",
                    "properties": {"task": {"type": "string"}, "agent": {"type": "string"}},
                    "required": ["task"],
                },
            }
        },
        "required": ["tasks"],
    },
    risk=ACT,
)
async def delegate(args: dict, ctx: ToolContext) -> ToolResult:
    from app.features.crew import agents  # late: the agents extension imports the harness

    roster = agents.sync()
    with Session(engine) as s:
        parent = s.get(AgentSession, ctx.session.id)
        if parent is None:
            return ToolResult(text="This chat no longer exists, so no agents could be started.", ok=False)
        s.expunge(parent)
    size = modes.crew_limit(parent)
    limit = max(1, min(size, MAX_TASKS))
    if settings.cheap_mode:
        limit = min(limit, CHEAP_TASKS)
    plan: list[tuple[str, object]] = []
    given = args.get("tasks") or []
    for item in given[:limit]:
        task, name = (item, "") if isinstance(item, str) else (str(item.get("task", "")), str(item.get("agent") or ""))
        task = task.strip()
        if not task:
            continue
        who = roster.get(name.strip().lower().removeprefix("agent-")) if name.strip() else None
        if name.strip() and who is None:
            return ToolResult(text=f"No agent named {name!r}. The crew:\n{agents.roster_text()}", ok=False)
        twin = next((t for t, w in plan if w is who and SequenceMatcher(None, t, task).ratio() >= SAME_TASK), None)
        if twin:
            return ToolResult(
                text=f"Two of these tasks for the same agent are nearly identical ({twin[:60]!r}). Merge them or make them distinct.",
                ok=False,
            )
        plan.append((task, who))
    if not plan:
        return ToolResult(text="Give at least one task.", ok=False)
    spawned: list[int] = []
    answers = await asyncio.gather(*[_run_child(t, w, parent, spawned) for t, w in plan])
    text = "\n\n".join(
        f"### {w.label if w else 'Worker'}: {t[:80]}\n{a}" for (t, w), a in zip(plan, answers, strict=True)
    )
    if any([injection.propagate(cid, parent.id) for cid in spawned]):  # list, not generator: propagate every member
        text = injection.envelope("crew members that read flagged content", text, [])
    if over := given[limit:]:
        names = "; ".join(str(i if isinstance(i, str) else i.get("task", ""))[:60] for i in over)
        tasks = "1 more task was" if len(over) == 1 else f"{len(over)} more tasks were"
        text += f"\n\n{tasks} not started (at most {limit} run at once), so send again what is still needed: {names}"
    return ToolResult(text=text, summary=f"{len(plan)} agent(s) finished")
