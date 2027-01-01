"""Goals: the agent keeps working across turns until it calls goal_complete, asks the person, is stopped, or runs out of cycles.

One extension owns the whole feature: the tools (goal_complete, goal_blocked, plan_set), the /goal command, the
prompt section, and the turn.end subscriber that says "keep going". The core knows none of it.
"""

from sqlmodel import Session

from app.agent.adapters import rows
from app.agent.commands import Result, command
from app.agent.context import section
from app.agent.registry import tool
from app.agent.serialize import announce_session
from app.agent.types import ToolContext, ToolResult
from app.core import Continue, Event, Stop
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentSession

CONTINUE = (
    "Continue toward the goal. If it is achieved, call goal_complete. If you need me, call ask_user or goal_blocked."
)


@section("goal", 40)
def goal_section(session: Session, agent: AgentSession) -> str:
    if not (agent.goal and agent.goal_state in ("active", "paused", "blocked")):
        return ""
    plan = (
        "Plan so far:\n" + "\n".join(f"- [{'x' if i['done'] else ' '}] {i['text']}" for i in agent.plan) + "\n"
        if agent.plan
        else ""
    )
    return (
        f"## Active goal ({agent.goal_state})\n{agent.goal}\n{plan}"
        "Work toward it step by step. When it is truly achieved call goal_complete with a short summary. "
        "If you cannot continue without the owner call goal_blocked or ask_user."
    )


def _set_goal(session_id: int, state: str) -> None:
    with Session(engine) as s:
        agent = s.get(AgentSession, session_id)
        agent.goal_state = state
        s.add(agent)
        s.commit()
        s.refresh(agent)
        announce_session(agent)


@tool(
    "goal_complete",
    "Call this when the active goal is fully achieved. The summary is your final message to the owner: what was done and where to find results.",
    {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]},
)
async def goal_complete(args: dict, ctx: ToolContext) -> ToolResult:
    _set_goal(ctx.session.id, "done")
    return ToolResult(
        text="Goal marked complete.",
        summary="Goal complete",
        ends_turn=True,
        reply=str(args.get("summary", "Goal complete.")),
    )


@tool(
    "goal_blocked",
    "Call this when you cannot continue toward the goal without the owner (missing access, a decision, something you can't do). Say exactly what you need.",
    {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]},
)
async def goal_blocked(args: dict, ctx: ToolContext) -> ToolResult:
    _set_goal(ctx.session.id, "blocked")
    return ToolResult(
        text="Goal marked blocked.", summary="Blocked", ends_turn=True, waits=True, reply=str(args.get("reason", ""))
    )


@tool(
    "plan_set",
    "Write or update your plan for the current goal as a short checklist the owner can see. Call it once at the start and again "
    "as steps are finished (send the whole list each time, with done=true for finished steps).",
    {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}, "done": {"type": "boolean"}},
                    "required": ["text"],
                },
            }
        },
        "required": ["items"],
    },
)
async def plan_set(args: dict, ctx: ToolContext) -> ToolResult:
    items = [{"text": str(i.get("text", ""))[:200], "done": bool(i.get("done"))} for i in (args.get("items") or [])][
        :20
    ]
    with Session(engine) as s:
        agent = s.get(AgentSession, ctx.session.id)
        agent.plan = items
        s.add(agent)
        s.commit()
        s.refresh(agent)
        announce_session(agent)
    done = sum(i["done"] for i in items)
    return ToolResult(text="Plan saved.", summary=f"Plan: {done}/{len(items)} steps done")


def _save(session: Session, agent: AgentSession) -> None:
    session.add(agent)
    session.commit()


@command(
    "goal",
    "/goal <what you want done>",
    "Give the agent a goal it works on across turns until done. Also: /goal pause, resume, clear.",
    group="Plan & goals",
)
def goal_command(session, agent, args):
    word = args.lower()
    if not args:
        if not agent.goal:
            return Result(notice="No goal set. Use /goal followed by what you want done.")
        cap = agent.goal_cycle_cap or settings.goal_max_cycles
        return Result(
            notice=f"Goal ({agent.goal_state or 'not started'}, cycle {agent.goal_cycles}/{cap}): {agent.goal}"
        )
    if word == "clear":
        agent.goal, agent.goal_state, agent.goal_cycles = "", "", 0
        _save(session, agent)
        return Result(notice="Goal cleared.")
    if word == "pause":
        agent.goal_state = "paused"
        _save(session, agent)
        return Result(notice="Goal paused. /goal resume continues it.")
    if word == "resume":
        if not agent.goal:
            return Result(notice="There is no goal to resume.")
        agent.goal_state, agent.goal_cycles = "active", 0
        _save(session, agent)
        return Result(notice="Goal resumed.", prompt="Resume working toward the goal.", display="/goal resume")
    agent.goal, agent.goal_state, agent.goal_cycles = args, "active", 0
    _save(session, agent)
    return Result(
        notice=f"Goal set: {args}",
        prompt=f"New goal: {args}\n\nMake a brief plan, then work on it step by step with your tools. Call goal_complete when it is achieved.",
        display=f"/goal {args}",
    )


def on_turn_end(e: Event):
    """While a goal is active: another cycle, within the budget, unless the turn ended because it asked, was stopped, or failed."""
    if e.data["reason"] != "answered" or e.data.get("continued"):
        return None
    with Session(engine) as s:
        agent = s.get(AgentSession, e.session)
        if not agent or agent.goal_state != "active":
            return None
        cap = agent.goal_cycle_cap or settings.goal_max_cycles
        if agent.goal_cycles >= cap:
            agent.goal_state = "paused"
            s.add(agent)
            s.commit()
            s.refresh(agent)
            announce_session(agent)
            rows.add(e.session, "notice", f"Paused after {cap} cycles. /goal resume continues.")
            return Stop("cycle budget")
        agent.goal_cycles += 1
        s.add(agent)
        s.commit()
        cycle = agent.goal_cycles
    return Continue(CONTINUE, {"display": f"Continuing toward the goal ({cycle}/{cap})"})


def install(scope) -> None:
    scope.on("turn.end", on_turn_end)
