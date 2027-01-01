"""children: create a crew member's chat and run it to its answer, the one way every part of Sanctuary starts an agent.

EDITH's `delegate` starts several children at once and waits for their answers; the orchestra's scheduler (/claude
missions) starts one per task in the background, or keeps one alive across tasks for a team member. Keeping the rules
here means the budgets, the handoff when time runs out, the approval cards that mirror into the parent chat, and the
cleanup after a run cannot drift apart. It lives in the crew feature because the crew is what it starts.
"""

import asyncio
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.agent import modes
from app.agent.adapters import mailbox, rows
from app.agent.adapters.tools_registry import LEASE
from app.agent.registry import PROFILES
from app.agent.serialize import announce_session
from app.features.budget import budget
from app.features.safety import injection
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession

HANDOFF_SECONDS = 45  # a model may take this long to send its first token (settings.first_token_s)


def last_answer(cid: int) -> str:
    with Session(engine) as s:
        last = s.exec(
            select(AgentMessage)
            .where(AgentMessage.session_id == cid, AgentMessage.kind.in_(["assistant", "error"]))
            .order_by(AgentMessage.id.desc())
        ).first()
    return (last.content if last else "").strip()


def make_child(task: str, who, parent: AgentSession, title: str = "", idle: bool = False) -> int:  # who: an agents.Agent, or None for a general worker
    """Create the child chat for one task: its profile, autonomy, provider, mode, budget and first message. Returns its id.

    `title` is the short label the dashboard shows; without one the first 48 characters of the task are used. With
    `idle` the chat is a team member's (team mode): it is made idle, `task` is shown as a notice, and nothing runs until
    the scheduler gives it its first task.
    """
    from app.agent import runner  # imported late: the runner imports the tools
    from app.features.crew import agents

    profile_id = who.profile_id if who else "worker"
    profile = PROFILES[profile_id]
    name = who.label if who else "Worker"
    mode = agents.autonomy_for(parent.autonomy, profile_id)  # a YOLO chat means YOLO for its agents too
    chat_mode = modes.for_session(parent)  # the conversation's mode, inherited by every squad member
    pinned = not (
        profile.tier
    )  # an agent that states a preference is routed by it, not pinned to the parent's provider
    with Session(engine) as s:
        child = AgentSession(
            title=f"{name}: {(title or task)[:48]}",
            profile=profile_id,
            mode_id=chat_mode.id if chat_mode else None,
            autonomy=mode,
            provider_id=parent.provider_id if pinned else None,
            model=parent.model if pinned else "",
            reasoning=parent.reasoning,
            status="idle" if idle else "running",
            project_id=parent.project_id,
            parent_id=parent.id,
            updated_at=datetime.now(UTC),
        )
        s.add(child)
        s.commit()
        s.refresh(child)
        cid = child.id
        announce_session(child)
    injection.inherit(cid, parent.id)  # a member of a flagged chat starts flagged: approvals carry over
    if idle:
        rows.add(cid, "notice", task)
        return cid
    rows.add(cid, "user", task, {"auto": True, "display": f"{name} · delegated by chat {parent.id}"})
    runner.PARENTS[cid] = (parent.id, name)
    seconds = profile.max_seconds or 0
    if seconds:
        budget.set_deadline(cid, seconds)
    if profile.max_tokens:
        budget.set_token_limit(cid, profile.max_tokens)
    return cid


async def run_child(cid: int, who, profile) -> str:  # who: an agents.Agent, or None for a general worker
    """Run one child to its answer under its time budget, with a handoff when time runs out, then clean up after it."""
    from app.agent import runner  # imported late: the runner imports the tools

    name = who.label if who else "Worker"
    seconds = profile.max_seconds or 0
    reserve = min(
        seconds * 0.25, max(seconds * 0.1, HANDOFF_SECONDS)
    )  # time kept back for the agent to write its handoff
    try:
        async with asyncio.timeout((seconds - reserve) if seconds else None):
            await runner._run_with_goal(cid)
    except TimeoutError:
        rows.add(cid, "notice", f"Time is nearly up: {name} is writing its handoff.")
        written = False
        try:
            async with asyncio.timeout(reserve):
                written = await runner.write_handoff(cid)
        except TimeoutError:
            pass
        said = last_answer(cid)
        if written:
            return f"{name} reached its {seconds} s budget. Its handoff:\n{said}"
        rows.add(cid, "notice", f"Out of time: {name} stopped after {seconds} s.")
        return f"{name} ran out of its {seconds} s budget." + (f" What it had so far:\n{said}" if said else "")
    except Exception as exc:
        return f"{name} crashed: {str(exc)[:200]}"
    finally:
        budget.forget(cid)
        link = runner.PARENTS.pop(cid, None)
        runner._stop.discard(cid)  # a Stop aimed at this member must not outlive it
        LEASE.release(cid)  # in case it ever held the browser itself
        rows.set_status(cid, "idle")
        if mailbox.withdraw(cid) and link:  # the member finished before it could read what the person sent it
            rows.add(link[0], "notice", f"{name} had already finished, so your message to it was not read.")
    return last_answer(cid) or f"({name} produced no answer)"
