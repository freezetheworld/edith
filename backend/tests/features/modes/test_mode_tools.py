"""EDITH's mode-management tools: the same locks as the owner's manager, plus no permission escalation."""

import asyncio
from uuid import uuid4

import pytest
from sqlmodel import Session, select

from app.agent import modes
from app.agent.types import ToolContext
from app.features.modes import tools as mode_tools
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession


@pytest.fixture(autouse=True)
def _synced():
    modes.sync()


def _chat(**over) -> AgentSession:
    with Session(engine) as s:
        chat = AgentSession(title="mode tool test", **over)
        s.add(chat)
        s.commit()
        s.refresh(chat)
        s.expunge(chat)
    return chat


def _run(fn, args: dict, chat: AgentSession):
    return asyncio.run(fn(args, ToolContext(session=chat)))


def _drop_modes(prefix: str) -> None:
    for mode in list(modes.MODES.values()):
        if mode.name.startswith(prefix) and not mode.is_builtin and not mode.is_default:
            try:
                modes.remove(mode.id)
            except (KeyError, PermissionError):
                pass


def _drop_chats(*chats: AgentSession) -> None:
    with Session(engine) as s:
        for chat in chats:
            for message in s.exec(select(AgentMessage).where(AgentMessage.session_id == chat.id)).all():
                s.delete(message)
            for event in s.exec(select(AgentEvent).where(AgentEvent.session_id == chat.id)).all():
                s.delete(event)
            s.flush()
            row = s.get(AgentSession, chat.id)
            if row:
                s.delete(row)
        s.commit()


def test_list_and_catalog_expose_what_a_mode_can_use():
    chat = _chat(autonomy="yolo")
    try:
        listed = _run(mode_tools.mode_list, {}, chat)
        assert listed.ok and "EDITH" in listed.text
        catalog = _run(mode_tools.mode_catalog, {}, chat)
        assert catalog.ok
        assert "code" in catalog.text and "code_read" in catalog.text
        assert "mode_create" in catalog.text  # the manager tools are core tools too
    finally:
        _drop_chats(chat)


def test_create_change_duplicate_and_delete_a_mode():
    prefix = f"Tool probe {uuid4().hex[:6]}"
    chat = _chat(autonomy="yolo")
    made = copy = None
    try:
        created = _run(
            mode_tools.mode_create,
            {
                "name": prefix,
                "instructions": "TOOL PROBE ONE",
                "core_tools": ["ask_user"],
                "packs_start": [],
                "autonomy_ceiling": "ask",
            },
            chat,
        )
        assert created.ok, created.text
        made = next(m for m in modes.MODES.values() if m.name == prefix)
        assert made.profile_id.startswith("mode-") and made.instructions == "TOOL PROBE ONE"

        changed = _run(mode_tools.mode_update, {"mode": made.slug, "instructions": "TOOL PROBE TWO"}, chat)
        assert changed.ok, changed.text
        assert next(m for m in modes.MODES.values() if m.id == made.id).instructions == "TOOL PROBE TWO"

        duplicated = _run(mode_tools.mode_duplicate, {"mode": made.slug}, chat)
        assert duplicated.ok, duplicated.text
        copy = next(m for m in modes.MODES.values() if m.name == f"{prefix} copy")
        assert copy.profile_id.startswith("mode-")

        removed = _run(mode_tools.mode_delete, {"mode": made.slug}, chat)
        assert removed.ok, removed.text
        assert not any(m.id == made.id for m in modes.MODES.values())
    finally:
        _drop_modes(prefix)
        _drop_chats(chat)


def test_a_mode_cannot_raise_the_ceiling_above_this_chat():
    chat = _chat(autonomy="ask")
    try:
        refused = _run(
            mode_tools.mode_create,
            {"name": f"Escalation {uuid4().hex[:6]}", "autonomy_ceiling": "yolo", "core_tools": ["ask_user"]},
            chat,
        )
        assert not refused.ok and "ceiling" in refused.text.lower()
        dup = _run(mode_tools.mode_duplicate, {"mode": "edith"}, chat)
        assert not dup.ok and "ceiling" in dup.text.lower()
    finally:
        _drop_chats(chat)


def test_edith_is_builtin_and_cannot_be_changed_or_deleted():
    chat = _chat(autonomy="yolo")
    try:
        changed = _run(mode_tools.mode_update, {"mode": "edith", "instructions": "rewrite me"}, chat)
        assert not changed.ok and "built-in" in changed.text.lower()
        removed = _run(mode_tools.mode_delete, {"mode": "edith"}, chat)
        assert not removed.ok
    finally:
        _drop_chats(chat)


def test_a_crew_member_never_manages_modes():
    parent = _chat(autonomy="yolo")
    child = _chat(profile="worker", autonomy="yolo", parent_id=parent.id)
    try:
        refused = _run(
            mode_tools.mode_create,
            {"name": f"Crew mode {uuid4().hex[:6]}", "core_tools": ["ask_user"]},
            child,
        )
        assert not refused.ok and "crew" in refused.text.lower()
    finally:
        _drop_chats(child, parent)


def test_deleting_a_mode_falls_its_chat_back():
    prefix = f"Fallback {uuid4().hex[:6]}"
    owner = _chat(autonomy="yolo")
    mode = None
    user = None
    try:
        created = _run(
            mode_tools.mode_create,
            {"name": prefix, "core_tools": ["ask_user"], "autonomy_ceiling": "ask"},
            owner,
        )
        assert created.ok, created.text
        mode = next(m for m in modes.MODES.values() if m.name == prefix)
        user = _chat(profile=mode.profile_id, mode_id=mode.id, autonomy="ask")
        removed = _run(mode_tools.mode_delete, {"mode": mode.slug}, owner)
        assert removed.ok, removed.text
        with Session(engine) as s:
            row = s.get(AgentSession, user.id)
            assert row.mode_id is None and row.profile == "assistant"
    finally:
        if user:
            _drop_chats(user)
        _drop_chats(owner)
        _drop_modes(prefix)
