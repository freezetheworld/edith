"""Goals as an extension: the core's turn.end hook keeps a goal going, with no goal code in the loop."""

import asyncio

import pytest
from sqlmodel import Session, select

from app.agent.adapters.projection import Projector
from app.agent.adapters.store_sql import SqlStore
from app.agent.adapters.tools_registry import RegistryTools, detached
from app.core import Bus, run_turn
from app.core.fakes import ScriptedModel, call
from app.features.goal import plugin as goal
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession


@pytest.fixture
def sid():
    with Session(engine) as s:
        a = AgentSession(title="goal", autonomy="yolo", goal="demo", goal_state="active")
        s.add(a)
        s.commit()
        s.refresh(a)
        s.add(AgentMessage(session_id=a.id, kind="user", content="New goal: demo"))
        s.commit()
        i = a.id
    yield i
    with Session(engine) as s:
        for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == i)).all():
            s.delete(m)
        for e in s.exec(select(AgentEvent).where(AgentEvent.session_id == i)).all():
            s.delete(e)
        s.flush()
        s.delete(s.get(AgentSession, i))
        s.commit()


def _run(sid, *replies):
    bus = Bus()
    bus.on("*", Projector().handle)
    goal.install(bus)
    reason = asyncio.run(
        run_turn(
            sid,
            model=ScriptedModel(*replies),
            store=SqlStore(),
            tools=RegistryTools(detached(sid), SqlStore()),
            bus=bus,
        )
    )
    with Session(engine) as s:
        rows = s.exec(select(AgentMessage).where(AgentMessage.session_id == sid).order_by(AgentMessage.id)).all()
        return reason, s.get(AgentSession, sid), rows


def test_goal_keeps_working_until_complete(sid):
    done = {"content": "", "tool_calls": [call("g1", "goal_complete", summary="All done.")]}
    _, agent, rows = _run(sid, {"content": "Working on it."}, done)
    assert agent.goal_state == "done" and agent.goal_cycles == 1
    assert [r.kind for r in rows] == ["user", "assistant", "user", "assistant", "tool", "assistant"]
    assert rows[2].data["auto"] and "Continuing toward the goal (1/" in rows[2].data["display"]
    assert rows[-1].content == "All done."


def test_goal_pauses_at_the_cycle_cap(sid, monkeypatch):
    monkeypatch.setattr(settings, "goal_max_cycles", 1)
    _, agent, rows = _run(sid, {"content": "one"}, {"content": "two"})
    assert agent.goal_state == "paused" and agent.goal_cycles == 1
    assert rows[-1].kind == "notice" and "Paused after 1 cycles" in rows[-1].content


def test_asking_the_owner_ends_the_goal_loop_without_another_cycle(sid):
    ask = {"content": "", "tool_calls": [call("a", "ask_user", message="Which account?")]}
    reason, agent, rows = _run(sid, ask)
    assert reason == "waiting" and agent.goal_state == "active" and agent.goal_cycles == 0
    assert rows[-1].content == "Which account?"


def test_an_inactive_goal_never_continues(sid):
    with Session(engine) as s:
        a = s.get(AgentSession, sid)
        a.goal_state = "paused"
        s.add(a)
        s.commit()
    reason, agent, rows = _run(sid, {"content": "hi"})
    assert reason == "answered" and agent.goal_cycles == 0 and [r.kind for r in rows] == ["user", "assistant"]
