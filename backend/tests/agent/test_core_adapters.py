"""The core wired to the real database, providers and tool registry must look exactly like the old loop to the dashboard."""

import asyncio

import pytest
from sqlmodel import Session, select

from app.agent.adapters.model_providers import ProviderModel
from app.agent.adapters.projection import Projector
from app.agent.adapters.store_sql import SqlStore
from app.agent.adapters.tools_registry import RegistryTools, detached
from app.agent.registry import PROFILES, tool
from app.agent.types import ToolResult
from app.core import Bus, run_turn
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession
from app.providers import client as providers


def _make():
    with Session(engine) as s:
        a = AgentSession(title="adapter", autonomy="ask")
        s.add(a)
        s.commit()
        s.refresh(a)
        s.add(AgentMessage(session_id=a.id, kind="user", content="go"))
        s.commit()
        return a.id


def _drop(*ids):
    with Session(engine) as s:
        for i in ids:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == i)).all():
                s.delete(m)
            for e in s.exec(select(AgentEvent).where(AgentEvent.session_id == i)).all():
                s.delete(e)
            s.flush()
            if a := s.get(AgentSession, i):
                s.delete(a)
        s.commit()


@pytest.fixture
def two_chats():
    old, new = _make(), _make()
    yield old, new
    _drop(old, new)


def _scripted(replies):
    it = iter(replies)

    async def fake(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None):
        reply = next(it)
        if reply.get("content"):
            yield "delta", reply["content"]
        yield "done", reply

    return fake


def _shape(session_id):
    with Session(engine) as s:
        rows = s.exec(select(AgentMessage).where(AgentMessage.session_id == session_id).order_by(AgentMessage.id)).all()
    out = []
    for r in rows:
        d = {k: v for k, v in r.data.items() if k not in ("ms",)}
        out.append((r.kind, r.content, d))
    return out


def _new_turn(session_id, **kw):
    bus = Bus()
    bus.on("*", Projector().handle)
    return asyncio.run(
        run_turn(
            session_id,
            model=ProviderModel(None, "", session_id),
            store=SqlStore(),
            tools=RegistryTools(detached(session_id), SqlStore()),
            bus=bus,
            **kw,
        )
    )


def test_core_turn_shows_the_dashboard_the_rows_the_old_loop_wrote(two_chats, monkeypatch):
    _, sid = two_chats

    @tool("adapter_echo", "echo", {"type": "object", "properties": {"x": {"type": "string"}}})
    async def echo(args, ctx):
        return ToolResult(text=f"echo {args['x']}", summary="Echoed", tab="t1")

    call = {"id": "c1", "type": "function", "function": {"name": "adapter_echo", "arguments": '{"x": "hi"}'}}
    PROFILES["assistant"].tools.append("adapter_echo")
    try:
        monkeypatch.setattr(
            providers, "stream", _scripted([{"content": "Looking.", "tool_calls": [call]}, {"content": "All done."}])
        )
        assert _new_turn(sid) == "answered"
    finally:
        PROFILES["assistant"].tools.remove("adapter_echo")
    rows = _shape(sid)
    assert [r[:2] for r in rows] == [
        ("user", "go"),
        ("assistant", "Looking."),
        ("tool", "Echoed"),
        ("assistant", "All done."),
    ]
    assert rows[1][2] == {
        "tool_calls": [{"id": "c1", "name": "adapter_echo", "args": {"x": "hi"}}]
    }  # no "streaming" left
    assert rows[2][2] == {
        "call_id": "c1",
        "name": "adapter_echo",
        "args": {"x": "hi"},
        "result": "echo hi",
        "status": "ok",
        "ok": True,
        "tab": "t1",
    }
    assert rows[3][2] == {}


def test_the_log_rebuilds_the_same_messages_the_old_history_does(two_chats, monkeypatch):
    old, new = two_chats
    monkeypatch.setattr(providers, "stream", _scripted([{"content": "Hi there."}]))
    _new_turn(new)
    events = SqlStore().read(new)
    from app.core.messages import build_messages

    assert build_messages(events) == [{"role": "user", "content": "go"}, {"role": "assistant", "content": "Hi there."}]


def test_a_message_that_arrives_mid_turn_is_not_lost(two_chats):
    _, sid = two_chats
    store = SqlStore()
    store.read(sid)  # imports "go"
    # the projector creates rows with higher ids than the message the router writes next
    with Session(engine) as s:
        later = AgentMessage(session_id=sid, kind="user", content="and also this")
        s.add(AgentMessage(session_id=sid, kind="notice", content="x"))
        s.add(later)
        s.add(AgentMessage(session_id=sid, kind="notice", content="y"))
        s.commit()
    texts = [e.data["text"] for e in store.read(sid) if e.type == "input"]
    assert texts == ["go", "and also this"]
    assert [e.data["text"] for e in store.read(sid) if e.type == "input"] == texts  # importing twice adds nothing


def test_an_old_chat_is_imported_whole_once(two_chats):
    _, sid = two_chats
    with Session(engine) as s:
        s.add(
            AgentMessage(
                session_id=sid,
                kind="assistant",
                content="",
                data={"tool_calls": [{"id": "k", "name": "t", "args": {}}]},
            )
        )
        s.add(
            AgentMessage(
                session_id=sid,
                kind="tool",
                content="Did t",
                data={"call_id": "k", "name": "t", "result": "R", "status": "ok"},
            )
        )
        s.add(AgentMessage(session_id=sid, kind="approval", content="Click", data={"state": "approved"}))
        s.add(AgentMessage(session_id=sid, kind="assistant", content="Done."))
        s.commit()
    store = SqlStore()
    kinds = [e.type for e in store.read(sid)]
    assert kinds == ["input", "model.reply", "tool.result", "model.reply"]  # approval cards stay dashboard-only
    assert [e.type for e in store.read(sid)] == kinds


def test_a_provider_failure_becomes_an_error_row(two_chats, monkeypatch):
    _, sid = two_chats

    async def broken(*_a, **_k):
        raise providers.ProviderError("no route")
        yield  # pragma: no cover

    monkeypatch.setattr(providers, "stream", broken)
    assert _new_turn(sid) == "error"
    last = _shape(sid)[-1]
    assert last[0] == "error" and "no route" in last[1]


def test_the_session_payload_shows_the_real_step_limit_and_the_free_rounds(monkeypatch):
    from app.agent import serialize
    from app.foundation.config import settings

    a = AgentSession(title="limits", profile="assistant")
    out = serialize.session_out(a)
    assert out["max_steps"] == settings.agent_max_steps
    assert set(out["bookkeeping"]) == {"use", "plan_set", "goal_complete", "goal_blocked"}
    monkeypatch.setattr(settings, "cheap_mode", True)
    assert serialize.session_out(a)["max_steps"] == max(settings.agent_max_steps // 2, 1)
