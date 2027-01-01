"""Agent modes: generated profiles, EDITH as the locked default, and limits that follow the mode."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlmodel import Session

from app.agent import modes
from app.agent.registry import PROFILES
from app.features.packs import loader as packs
from app.foundation.db import engine
from app.foundation.models import Meta


def _slug(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


def test_a_mode_becomes_a_profile_with_start_and_on_demand_packs():
    modes.sync()
    slug = _slug("coding-test")
    mode = modes.create(
        {
            "slug": slug,
            "name": "Coding test",
            "packs_start": ["code"],
            "packs_allowed": ["web"],
            "core_tools": ["ask_user"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 4,
            "crew_max": 4,
        }
    )
    try:
        profile = PROFILES[f"mode-{slug}"]
        assert profile.hidden and profile.open_packs == ["code"]
        assert set(packs.all_packs()["code"].tools) <= set(profile.tools)
        assert "web_search" in profile.tools  # allowed ...
        assert "web_search" not in {s["function"]["name"] for s in packs.schemas(profile.id, [])}  # ... but on demand
        assert "web_search" in {s["function"]["name"] for s in packs.schemas(profile.id, ["web"])}
    finally:
        modes.remove(mode.id)


def test_edith_is_the_locked_default_and_limits_clamp_the_chat():
    modes.sync()
    edith = modes.default()
    assert edith and edith.is_builtin and edith.slug == "edith"
    assert all(m.slug == "edith" for m in modes.MODES.values() if m.is_builtin)  # no template modes
    with pytest.raises(PermissionError):
        modes.update(edith.id, {"name": "Not EDITH"})

    slug = _slug("strict-test")
    strict = modes.create(
        {
            "slug": slug,
            "name": "Strict test",
            "packs_start": ["web"],
            "core_tools": ["ask_user"],
            "autonomy_default": "read_only",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 4,
        }
    )
    try:
        chat = SimpleNamespace(mode_id=strict.id, autonomy="yolo", crew_size=8)
        assert modes.autonomy_for(chat) == "ask"  # never above the mode ceiling
        assert modes.crew_limit(chat) == 4
    finally:
        modes.remove(strict.id)


def test_edith_defaults_are_read_from_settings_not_a_private_copy():
    with Session(engine) as s:
        for key, value in (("default_autonomy", "yolo"), ("default_crew_size", "6")):
            row = s.get(Meta, key) or Meta(key=key)
            row.value = value
            s.add(row)
        s.commit()
    modes.sync()
    with Session(engine) as s:
        out = modes.mode_out(modes.default(), modes.edith_defaults(s))
    assert out["autonomy_default"] == "yolo"
    assert out["crew_default"] == 6
    with Session(engine) as s:  # keep the shared test DB tidy for tests that run after this one
        row = s.get(Meta, "default_crew_size")
        if row:
            row.value = "4"
            s.add(row)
        s.commit()


def test_a_mode_cannot_run_a_tool_it_does_not_offer():
    """Visibility is not enforcement: a model can name a tool outside its schema. The tool port must refuse it."""
    import asyncio

    from app.agent.adapters.store_sql import SqlStore
    from app.agent.adapters.tools_registry import RegistryTools
    from app.foundation.models import AgentSession

    modes.sync()
    slug = _slug("isolation-test")
    mode = modes.create(
        {
            "slug": slug,
            "name": "Isolation test",
            "packs_start": [],
            "packs_allowed": [],
            "core_tools": ["vault_list", "vault_read"],
            "disabled_tools": ["vault_read"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    with Session(engine) as s:
        chat = AgentSession(title="isolation", profile=mode.profile_id, mode_id=mode.id, autonomy="yolo", crew_size=8)
        s.add(chat)
        s.commit()
        s.refresh(chat)
        chat_id = chat.id
        s.expunge(chat)
    try:
        tools = RegistryTools(chat, SqlStore())
        ctx = SimpleNamespace(session=chat_id)
        offered = asyncio.run(tools.call("vault_list", {}, ctx))
        disabled = asyncio.run(tools.call("vault_read", {"path": "CHARTER.md"}, ctx))
        other_mode = asyncio.run(tools.call("remember", {"text": "must not be saved"}, ctx))
        assert offered.ok is True
        assert disabled.ok is False and "not available" in disabled.text.lower()
        assert other_mode.ok is False and "not available" in other_mode.text.lower()
        assert modes.autonomy_for(chat) == "ask"  # yolo is clamped to the mode's ceiling
        assert modes.crew_limit(chat) == 2  # eight is clamped to the mode's maximum
        assert "vault_read" not in modes.profile_tools(mode)  # disabled, not merely hidden
    finally:
        with Session(engine) as s:
            s.delete(s.get(AgentSession, chat_id))
            s.commit()
        modes.remove(mode.id)


def test_an_unlocked_pack_does_not_follow_the_chat_into_a_mode_that_forbids_it():
    modes.sync()
    a = modes.create(
        {
            "slug": _slug("unlock-a"),
            "name": "Unlock A",
            "packs_start": ["code"],
            "packs_allowed": ["code"],
            "core_tools": ["vault_list"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    b = modes.create(
        {
            "slug": _slug("unlock-b"),
            "name": "Unlock B",
            "packs_start": [],
            "packs_allowed": [],
            "core_tools": ["vault_list"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    try:
        assert "code" in packs.open_names(a.profile_id, ["code"])
        assert "code" not in packs.open_names(b.profile_id, ["code"])  # the unlock is not carried across modes
        assert "code_read" not in {t.name for t in packs.visible_tools(b.profile_id, ["code"])}
    finally:
        modes.remove(a.id)
        modes.remove(b.id)


def test_the_prompt_names_the_real_mode_for_edith_and_once_for_a_custom_mode():
    from app.agent import context
    from app.foundation.models import AgentSession

    modes.sync()
    with Session(engine) as s:
        chat = AgentSession(title="edith prompt", profile="assistant")  # mode_id is missing on old chats
        s.add(chat)
        s.commit()
        s.refresh(chat)
        text = context.system_prompt(s, chat)
        assert "## Agent mode: EDITH" in text
        assert "If an earlier message in this conversation named a different mode" in text
        assert "## Managing agent modes" in text and "mode_create" in text
        s.delete(s.get(AgentSession, chat.id))
        s.commit()

    mode = modes.create(
        {
            "slug": _slug("prompt-test"),
            "name": "Prompt test",
            "instructions": "PROMPT UNIQUE LINE",
            "packs_start": [],
            "packs_allowed": [],
            "core_tools": ["vault_list"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    try:
        with Session(engine) as s:
            chat = AgentSession(title="custom prompt", profile=mode.profile_id)  # resolved from the profile, not mode_id
            s.add(chat)
            s.commit()
            s.refresh(chat)
            text = context.system_prompt(s, chat)
            assert "## Agent mode: Prompt test" in text
            assert text.count("PROMPT UNIQUE LINE") == 1
            assert "## Managing agent modes" not in text  # this mode was not given the manager tools  # no copy in the profile and again in the prompt
            s.delete(s.get(AgentSession, chat.id))
            s.commit()
    finally:
        modes.remove(mode.id)


def test_a_crew_member_reads_the_parent_mode_and_keeps_its_own_profile_when_the_mode_goes():
    from app.agent import context
    from app.foundation.models import AgentSession

    modes.sync()
    mode = modes.create(
        {
            "slug": _slug("squad-prompt"),
            "name": "Squad prompt",
            "instructions": "SQUAD UNIQUE LINE",
            "packs_start": [],
            "packs_allowed": [],
            "core_tools": ["vault_list"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    with Session(engine) as s:
        parent = AgentSession(title="squad parent", profile=mode.profile_id, mode_id=mode.id)
        s.add(parent)
        s.commit()
        s.refresh(parent)
        child = AgentSession(title="worker", profile="worker", mode_id=mode.id, parent_id=parent.id)
        s.add(child)
        s.commit()
        s.refresh(child)
        pid, cid = parent.id, child.id
        text = context.system_prompt(s, child)
        assert "## Agent mode: Squad prompt" in text
        assert "SQUAD UNIQUE LINE" in text
        assert "member of this conversation's crew" in text and "Worker" in text

    modes.remove(mode.id)  # the mode disappears: the conversation falls back, the crew member stays itself
    with Session(engine) as s:
        parent = s.get(AgentSession, pid)
        child = s.get(AgentSession, cid)
        assert parent.mode_id is None and parent.profile == "assistant"
        assert child.mode_id == modes.default().id and child.profile == "worker"  # falls back to EDITH, stays itself
        s.delete(child)
        s.delete(parent)
        s.commit()


def test_editing_a_mode_does_not_rewrite_crew_profiles():

    from app.foundation.models import AgentSession

    modes.sync()
    mode = modes.create(
        {
            "slug": _slug("edit-crew"),
            "name": "Edit crew",
            "packs_start": [],
            "packs_allowed": [],
            "core_tools": ["vault_list"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    with Session(engine) as s:
        parent = AgentSession(title="edit parent", profile=mode.profile_id, mode_id=mode.id)
        s.add(parent)
        s.commit()
        s.refresh(parent)
        child = AgentSession(title="worker", profile="worker", mode_id=mode.id, parent_id=parent.id)
        s.add(child)
        s.commit()
        s.refresh(child)
        pid, cid = parent.id, child.id
    try:
        renamed = _slug("renamed-crew")
        modes.update(mode.id, {"slug": renamed})
        with Session(engine) as s:
            assert s.get(AgentSession, pid).profile == f"mode-{renamed}"  # the parent follows the generated profile
            kid = s.get(AgentSession, cid)
            assert kid.profile == "worker" and kid.mode_id == mode.id  # the crew member keeps its identity
    finally:
        with Session(engine) as s:
            s.delete(s.get(AgentSession, cid))
            s.delete(s.get(AgentSession, pid))
            s.commit()
        modes.remove(mode.id)


def test_crew_chats_from_before_modes_inherit_the_parent_mode():
    from app.foundation.models import AgentSession

    modes.sync()
    mode = modes.create(
        {
            "slug": _slug("legacy-crew"),
            "name": "Legacy crew",
            "packs_start": [],
            "packs_allowed": [],
            "core_tools": ["vault_list"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    with Session(engine) as s:
        parent = AgentSession(title="legacy parent", profile=mode.profile_id, mode_id=mode.id)
        s.add(parent)
        s.commit()
        s.refresh(parent)
        child = AgentSession(title="old worker", profile="worker", parent_id=parent.id, autonomy="yolo")
        s.add(child)
        s.commit()
        s.refresh(child)
        pid, cid = parent.id, child.id
    try:
        modes.sync()  # the startup/sync pass fills the missing mode_id
        with Session(engine) as s:
            kid = s.get(AgentSession, cid)
            assert kid.mode_id == mode.id
            assert kid.profile == "worker"
            assert kid.autonomy == "ask"  # clamped by the parent mode's ceiling
    finally:
        with Session(engine) as s:
            s.delete(s.get(AgentSession, cid))
            s.delete(s.get(AgentSession, pid))
            s.commit()
        modes.remove(mode.id)
