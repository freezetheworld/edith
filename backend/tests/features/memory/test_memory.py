"""Memory v2: two small stores that force consolidation, and a prompt that does not change in the middle of a turn."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

from sqlmodel import Session, select

from app.agent import context
from app.core import Bus, Event
from app.features.memory import remember as memory
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import Memory

CTX = SimpleNamespace(session=SimpleNamespace(id=4343))


def _cleanup(tag: str) -> None:
    with Session(engine) as s:
        for m in s.exec(select(Memory)).all():
            if tag in m.text:
                s.delete(m)
        s.commit()


def test_a_full_store_asks_for_consolidation_and_replace_keeps_it_within_budget(monkeypatch):
    """The 12 Nov benchmark filled memory with task trivia; a budget makes EDITH merge or drop instead of piling on."""
    tag = uuid4().hex[:8]
    with Session(engine) as s:
        base = memory.used(s, "owner")
    monkeypatch.setattr(settings, "memory_owner_chars", base + 90)
    try:
        first = asyncio.run(memory.remember({"text": f"The owner {tag} likes short answers.", "scope": "owner"}, CTX))
        assert first.ok
        full = asyncio.run(memory.remember({"text": f"The owner {tag} also likes tables for comparisons of many items.", "scope": "owner"}, CTX))
        assert not full.ok and "full" in full.text and tag in full.text  # it lists what is there to merge
        merged = asyncio.run(memory.remember({"text": f"The owner {tag} likes short answers, tables.", "scope": "owner", "replace": tag}, CTX))
        assert merged.ok and "Updated" in merged.text
        with Session(engine) as s:
            assert len([m for m in s.exec(select(Memory)).all() if tag in m.text]) == 1
    finally:
        _cleanup(tag)


def test_memory_written_mid_turn_reaches_the_next_turn_not_the_current_prompt():
    """A remember mid-turn used to rewrite the system prompt on the next step, throwing away the provider's cache."""
    tag = uuid4().hex[:8]
    bus = Bus()
    from app.agent.adapters.tools_registry import detached

    context.install(bus, detached, lambda: Session(engine))
    with Session(engine) as s:
        from app.foundation.models import AgentSession

        chat = AgentSession(title="memory freeze test")
        s.add(chat)
        s.commit()
        sid = chat.id

    def prompt() -> str:
        out = asyncio.run(bus.emit(Event("model.request", sid, {"messages": [{"role": "user", "content": "hi"}], "tools": []})))
        return out.event.data["messages"][0]["content"]

    try:
        asyncio.run(bus.emit(Event("turn.start", sid)))
        before = prompt()
        asyncio.run(memory.remember({"text": f"The owner {tag} keeps bees.", "scope": "owner"}, CTX))
        assert prompt() == before  # same turn: unchanged
        asyncio.run(bus.emit(Event("turn.start", sid)))
        assert tag in prompt()  # next turn: there
    finally:
        _cleanup(tag)
        with Session(engine) as s:
            from app.foundation.models import AgentSession

            s.delete(s.get(AgentSession, sid))
            s.commit()


def test_what_she_saves_on_her_own_is_journaled_and_undoes_without_clobbering_later_edits():
    """Memories save without approval now, so the Activity page must be able to take one back, and never overwrite an
    entry the owner changed after it."""
    from app.foundation import journal
    from app.foundation.models import ActivityEntry

    tag = uuid4().hex[:8]
    try:
        asyncio.run(memory.remember({"text": f"The owner {tag} uses Linux.", "scope": "owner"}, CTX))
        asyncio.run(memory.remember({"text": f"The owner {tag} uses Ubuntu Linux.", "scope": "owner", "replace": tag}, CTX))
        with Session(engine) as s:
            added, replaced = s.exec(select(ActivityEntry).where(ActivityEntry.title.contains(tag)).order_by(ActivityEntry.id)).all()
            row = s.exec(select(Memory).where(Memory.text.contains(tag))).one()
        assert (added.action, replaced.action, replaced.before) == ("added", "replaced", f"The owner {tag} uses Linux.")
        journal.undo(replaced.id)  # back to the first text
        with Session(engine) as s:
            assert s.get(Memory, row.id).text == f"The owner {tag} uses Linux."
            s.get(Memory, row.id).text = f"The owner {tag} uses Fedora."  # the owner edits it afterwards
            s.commit()
        try:
            journal.undo(added.id)  # the entry no longer says what that save wrote: left alone
            raise AssertionError("undo overwrote a changed memory")
        except ValueError:
            pass
        with Session(engine) as s:
            assert s.get(Memory, row.id) is not None
    finally:
        _cleanup(tag)
        with Session(engine) as s:
            for a in s.exec(select(ActivityEntry).where(ActivityEntry.title.contains(tag))).all():
                s.delete(a)
            s.commit()
