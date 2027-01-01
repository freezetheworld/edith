"""Slash commands: metadata, aliases, and the chat actions the composer cannot do alone."""

import asyncio

from sqlmodel import Session, select

from app.agent import commands
from app.agent.adapters.store_sql import SqlStore
from app.core import Event
from app.core.messages import build_messages
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession, UsageEvent


def _chat(**over) -> AgentSession:
    with Session(engine) as s:
        agent = AgentSession(title=over.pop("title", "command test"), **over)
        s.add(agent)
        s.commit()
        s.refresh(agent)
        s.expunge(agent)
    return agent


def _call(name: str, agent: AgentSession, args: str = ""):
    with Session(engine) as s:
        row = s.get(AgentSession, agent.id)
        return commands.COMMANDS[name].handler(s, row, args)


def test_every_command_has_a_group_and_aliases_resolve():
    for cmd in commands.COMMANDS.values():
        assert cmd.group in commands.GROUPS
    assert commands.resolve("steer") is commands.COMMANDS["btw"]
    assert commands.resolve("help") is commands.COMMANDS["help"]
    assert commands.resolve("nope") is None
    assert commands.COMMANDS["compact"].running is False
    assert commands.COMMANDS["status"].running is True
    assert commands.COMMANDS["model"].action == "model_picker"
    assert commands.COMMANDS["provider"].action == "model_picker"  # /provider opens the same popup


def test_help_lists_commands_by_group():
    result = _call("help", _chat())
    assert "Chat" in result.notice and "Memory" in result.notice and "Learning" in result.notice
    assert "/compact" in result.notice and "/btw" in result.notice and "alias /steer" in result.notice


def test_rename_sets_the_title_and_marks_it_chosen():
    agent = _chat()
    result = _call("rename", agent, "Deploy notes")
    assert "Renamed" in result.notice
    with Session(engine) as s:
        row = s.get(AgentSession, agent.id)
        assert row.title == "Deploy notes" and row.title_set is True


def test_status_reports_mode_model_steps_and_tokens():
    agent = _chat()
    with Session(engine) as s:
        s.add(AgentMessage(session_id=agent.id, kind="user", content="go"))
        s.add(AgentMessage(session_id=agent.id, kind="assistant", content="", data={"tool_calls": [{"id": "c1"}]}))
        s.add(UsageEvent(session_id=agent.id, provider_id=None, model="m", prompt_tokens=1200, cached_prompt_tokens=900, completion_tokens=30))
        s.commit()
    notice = _call("status", agent).notice
    assert "step 1/" in notice and "1 model calls" in notice and "1,200 tokens in" in notice and "900 cached" in notice


def test_export_writes_a_readable_note(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "vault_dir", str(tmp_path / "vault"))
    agent = _chat(title="A test chat")
    with Session(engine) as s:
        s.add(AgentMessage(session_id=agent.id, kind="user", content="What is up?"))
        s.add(AgentMessage(session_id=agent.id, kind="assistant", content="Not much."))
        s.commit()
    from app.features.vault import store as vault

    result = _call("export", agent)
    assert result.notice.startswith("Saved to notes/")
    path = result.notice.removeprefix("Saved to ").removesuffix(".")
    body = vault.read(path)
    assert "# A test chat" in body and "## You" in body and "What is up?" in body and "## EDITH" in body


def test_compact_summarises_older_rounds_now(monkeypatch):
    from app.features.tokens import compress

    agent = _chat(title="compact test")
    store = SqlStore()
    store.append(Event("input", agent.id, {"text": "THE TASK"}))
    for i in range(5):
        store.append(Event("model.reply", agent.id, {"content": f"reply {i}", "tool_calls": []}))

    async def fake(session, transcript):
        return "- summary of earlier work"

    monkeypatch.setattr(compress, "_summarize", fake)
    ok, before, after = asyncio.run(compress.compact_now(agent.id))
    assert ok and before >= 0
    assert any(e.type == "context.checkpoint" for e in store.read(agent.id))
    assert "summary of earlier work" in "\n".join(m.get("content") or "" for m in build_messages(store.read(agent.id)))


def test_compact_says_when_there_is_nothing_to_do(monkeypatch):
    from app.features.tokens import compress

    agent = _chat(title="short chat")
    store = SqlStore()
    store.append(Event("input", agent.id, {"text": "hi"}))
    store.append(Event("model.reply", agent.id, {"content": "hello", "tool_calls": []}))
    called = False

    async def fake(session, transcript):
        nonlocal called
        called = True
        return "should not run"

    monkeypatch.setattr(compress, "_summarize", fake)
    ok, _, _ = asyncio.run(compress.compact_now(agent.id))
    assert not ok and not called


def test_the_compact_command_wraps_the_compaction(monkeypatch):
    from app.features.tokens import compress

    agent = _chat(title="compact command")
    store = SqlStore()
    store.append(Event("input", agent.id, {"text": "THE TASK"}))
    for i in range(5):
        store.append(Event("model.reply", agent.id, {"content": f"reply {i}", "tool_calls": []}))

    async def fake(session, transcript):
        return "- short summary"

    monkeypatch.setattr(compress, "_summarize", fake)
    result = _call("compact", agent)
    assert "Compacted" in result.notice


def test_btw_is_a_normal_message_when_idle_and_a_side_note_while_running():
    assert commands.COMMANDS["btw"].running is True
    assert "steer" in commands.COMMANDS["btw"].aliases


def test_quick_wraps_the_task_and_marks_the_turn():
    result = _call("quick", _chat(), "rename the file to notes.md")
    assert "rename the file to notes.md" in result.prompt
    assert "Quick rules" in result.prompt and "at most three short sentences" in result.prompt
    assert result.display == "/quick rename the file to notes.md"
    assert result.data.get("quick") is True


def test_quick_requires_a_task():
    result = _call("quick", _chat(), "   ")
    assert "Use /quick" in result.notice


def test_quick_detection_and_step_ceiling(monkeypatch):
    from types import SimpleNamespace

    from app.agent import runner
    from app.core.memory_store import MemoryStore

    store = MemoryStore()
    store.append(Event("input", 1, {"text": "do it", "quick": True}))
    assert runner._quick(store, 1) is True
    store.append(Event("input", 1, {"text": "auto", "auto": True}))  # an auto continue does not change the task
    assert runner._quick(store, 1) is True
    store.append(Event("input", 1, {"text": "normal"}))
    assert runner._quick(store, 1) is False

    monkeypatch.setattr(settings, "quick_max_steps", 3)
    assert runner._step_limit(SimpleNamespace(max_steps=100), quick=True) == 3
    assert runner._step_limit(SimpleNamespace(max_steps=100)) == 100


def test_a_quick_chat_gets_its_title_without_a_model_call(monkeypatch):
    from app.features.title import plugin as title
    from app.providers import client as providers

    async def boom(*_a, **_k):
        raise AssertionError("a quick title must not call a model")

    monkeypatch.setattr(providers, "chat", boom)
    with Session(engine) as s:
        chat = AgentSession(title="New chat", autonomy="ask")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        s.add(AgentMessage(session_id=chat.id, kind="user", content="Do this", data={"display": "/quick Rename the file", "quick": True}))
        s.add(AgentMessage(session_id=chat.id, kind="assistant", content="Renamed."))
        s.commit()
        cid = chat.id
    try:
        asyncio.run(title.auto_title(cid))
        with Session(engine) as s:
            row = s.get(AgentSession, cid)
            assert row.title == "Rename the file" and row.title_set is True
    finally:
        with Session(engine) as s:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == cid)).all():
                s.delete(m)
            s.delete(s.get(AgentSession, cid))
            s.commit()
