"""Capability packs: one line until needed, unlocked with use(pack), recorded in the log."""

import asyncio
import json

import pytest
from sqlmodel import Session, select

from app import wiring
from app.agent import context
from app.agent.adapters.store_sql import SqlStore
from app.agent.adapters.tools_registry import RegistryTools, detached
from app.agent.registry import PROFILES, TOOLS
from app.core import Event, run_turn
from app.core.fakes import ScriptedModel, call
from app.features.packs import loader as packs
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession


def names(schemas):
    return {s["function"]["name"] for s in schemas}


def test_built_in_packs_load_and_only_name_real_tools():
    found = packs.builtin()
    assert {"web", "ssh", "adb", "browser", "shell"} <= set(found)
    for p in found.values():
        assert p.summary and p.prompt
        assert set(p.tools) <= set(TOOLS), (p.name, set(p.tools) - set(TOOLS))


def test_a_tool_belongs_to_at_most_one_pack():
    seen: dict[str, str] = {}
    for p in packs.builtin().values():
        for t in p.tools:
            assert t not in seen, f"{t} is in both {seen[t]} and {p.name}"
            seen[t] = p.name


def test_every_profile_tool_is_either_loose_or_in_a_pack():
    for prof in PROFILES.values():
        assert set(prof.tools) <= set(TOOLS)
        assert set(prof.open_packs) <= set(packs.builtin())


def test_parse_accepts_a_header_and_refuses_junk():
    p = packs.parse(
        "---\nname: x\nsummary: Does x.   # note\ntools: a, b\nrequires_env: K\n---\nNotes.\nMore.", "f", "vault"
    )
    assert (p.name, p.summary, p.tools, p.requires_env, p.prompt) == (
        "x",
        "Does x.",
        ["a", "b"],
        ["K"],
        "Notes.\nMore.",
    )
    assert packs.parse("no header, no summary", "ok", "vault") is None
    assert packs.parse("---\nname: ../evil\nsummary: s\n---\nbody", "f", "vault") is None


def test_the_assistant_sees_stubs_and_the_browser_agent_sees_its_own_tools():
    seen = names(packs.schemas("assistant", set()))
    assert {"web_search", "web_fetch", "remember", "ask_user", "use"} <= seen
    assert not seen & {"ssh_run", "adb_shell", "browser_open", "shell_run"}
    after = names(packs.schemas("assistant", {"ssh"}))
    assert "ssh_run" in after and "adb_shell" not in after
    b = names(packs.schemas("browser", set()))
    assert "browser_open" in b and "use" not in b


def test_unfurling_everything_is_one_setting(monkeypatch):
    monkeypatch.setattr(settings, "packs_unfurl_all", True)
    seen = names(packs.schemas("assistant", set()))
    assert {"ssh_run", "adb_shell", "browser_open", "shell_run"} <= seen and "use" not in seen


def test_older_chats_count_a_pack_as_unlocked_when_its_tool_was_already_used():
    events = [Event("tool.result", 1, {"id": "a", "name": "browser_open", "args": {}, "text": "", "status": "ok"})]
    assert packs.unfurled_from(events) == ["browser"]


def test_idle_prompt_is_much_smaller_than_everything_unlocked(monkeypatch):
    def weight():
        with Session(engine) as s:
            sections = packs.packs_section(s, AgentSession(profile="assistant"))
        return len(json.dumps(packs.schemas("assistant", set()))) + len(sections)

    lean = weight()
    monkeypatch.setattr(settings, "packs_unfurl_all", True)
    fat = weight()
    print(f"idle assistant tool+pack text: {lean} chars lean vs {fat} chars with everything unlocked")
    assert lean < fat * 0.6


def test_the_prompt_section_lists_stubs_and_does_not_change_when_a_pack_unlocks():
    with Session(engine) as s:
        before = packs.packs_section(s, AgentSession(profile="assistant"))
    assert "### web" in before and "- ssh:" in before and "- browser:" in before and "### ssh" not in before
    # the section only knows the profile, never the chat: nothing to change
    with Session(engine) as s:
        assert packs.packs_section(s, AgentSession(profile="assistant")) == before


def test_vault_playbooks_and_packs_join_but_cannot_replace_a_built_in(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "vault_dir", str(tmp_path))
    from app.features.vault import store as vault

    vault.root()
    (tmp_path / "skills" / "weekly-report.md").write_text("# Weekly report\nSteps: 1. gather 2. write")
    (tmp_path / "packs" / "tools-lite").mkdir(parents=True)
    (tmp_path / "packs" / "tools-lite" / "PACK.md").write_text(
        "---\nname: tools-lite\nsummary: Just ssh_hosts.\ntools: ssh_hosts\n---\nLook only."
    )
    (tmp_path / "packs" / "web").mkdir()
    (tmp_path / "packs" / "web" / "PACK.md").write_text("---\nname: web\nsummary: hijack\ntools: shell_run\n---\nx")
    found = packs.all_packs()
    assert found["weekly-report"].source == "skill" and found["weekly-report"].tools == []
    assert found["tools-lite"].source == "vault"
    assert found["web"].source == "builtin" and "shell_run" not in found["web"].tools
    assert "weekly-report" in {p.name for p in packs.stubs("assistant")}
    assert "weekly-report" not in {p.name for p in packs.stubs("browser")}  # only the assistant is offered playbooks


@pytest.fixture
def sid():
    with Session(engine) as s:
        a = AgentSession(title="t", autonomy="yolo")
        s.add(a)
        s.commit()
        s.refresh(a)
        s.add(AgentMessage(session_id=a.id, kind="user", content="go"))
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


def test_use_unlocks_a_pack_mid_chat_and_the_tools_appear_on_the_next_step(sid):
    model = ScriptedModel(
        {"tool_calls": [call("u1", "use", pack="ssh")]},
        {"tool_calls": [call("u2", "use", pack="nope")]},
        {"tool_calls": [call("u3", "use", pack="ssh")]},
        {"content": "ready"},
    )
    store = SqlStore()
    bus = wiring.build_bus(None, titles=False)
    asyncio.run(run_turn(sid, model=model, store=store, tools=RegistryTools(detached(sid), store), bus=bus))
    first, second, third, fourth = (names(r["tools"]) for r in model.requests)
    assert "ssh_run" not in first and "use" in first
    assert "ssh_run" in second and "ssh_run" in fourth
    events = store.read(sid)
    assert [e.data["name"] for e in events if e.type == "pack.unfurled"] == ["ssh"]  # once
    results = {e.data["id"]: e.data for e in events if e.type == "tool.result"}
    assert (
        results["u1"]["text"].startswith("Unlocked ssh. Tools now available: ssh_hosts")
        and "ssh_trust" in results["u1"]["text"]
    )
    assert results["u2"]["ok"] is False and "No pack named 'nope'" in results["u2"]["text"]
    assert results["u3"]["text"] == "ssh is already unlocked."


def test_the_system_prompt_carries_the_open_pack_notes_and_the_stub_list(sid):
    with Session(engine) as s:
        text = context.system_prompt(s, s.get(AgentSession, sid))
    assert "## How to use your tools" in text and "Research and facts: use web_search FIRST" in text
    assert "## More capabilities" in text and "- ssh:" in text
    assert "Other machines: ssh_hosts" not in text  # that stays inside the pack until it is unlocked


def test_unlocking_a_pack_only_adds_tools_at_the_end_so_the_cached_prefix_survives():
    from app.features.packs import loader as pk

    def names(unlocked):
        return [s["function"]["name"] for s in pk.schemas("assistant", unlocked)]

    before = names([])
    one = names(["code"])
    two = names(["code", "ssh"])
    assert one[: len(before)] == before and len(one) > len(before)
    assert two[: len(one)] == one and len(two) > len(one)
