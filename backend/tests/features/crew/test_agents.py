"""The crew: agents as data, least-privilege tools, autonomy clamping, tier routing, budgets, Stop and mirrored approvals."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlmodel import Session, col, select

from app.agent import live_bus as ui_bus
from app.agent import runner
from app.agent.registry import PROFILES
from app.features.crew import agents
from app.features.crew import delegate as delegate_tool
from app.features.vault import store as vault
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession, Provider
from app.providers import client as providers

CREW = {"mythos", "arkhic", "kritarch", "argonaut", "morphe", "kybernet"}


def schema_names(tools):
    return {t["function"]["name"] for t in tools or []}


def test_six_agents_are_built_in_and_each_becomes_a_hidden_profile():
    roster = agents.sync()
    assert CREW <= set(roster)
    for name in CREW:
        a, p = roster[name], PROFILES[f"agent-{name}"]
        assert a.role and a.voice and a.prompt and not a.emoji and a.max_steps and a.max_seconds
        assert p.hidden and p.tools and a.name.capitalize() in p.system and a.voice in p.system
        assert "Nobody can answer questions" not in p.system or "do not ask any" in p.system
    # The crew was renamed: old chats (agent-forge) and team members (forge-5) still find their successor.
    assert roster.get("forge").name == "arkhic" and "grit" in roster and "forge" not in list(roster)
    assert PROFILES["agent-forge"].label == "Arkhic"
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        shown = {x["id"] for x in client.get("/api/v1/agent/profiles").json()["data"]}
    assert not any(i.startswith("agent-") for i in shown) and "assistant" in shown


def test_every_agent_only_has_the_tools_its_job_needs():
    agents.sync()
    tools = {n: set(PROFILES[f"agent-{n}"].tools) for n in CREW}
    assert "code_patch" not in tools["mythos"] and "code_run" not in tools["mythos"] and "web_search" in tools["mythos"]
    assert {"code_patch", "code_run", "code_undo"} <= tools["arkhic"] and "ssh_run" not in tools["arkhic"]
    assert "code_run" in tools["kritarch"] and not tools["kritarch"] & {"code_patch", "code_write", "code_undo"}
    assert tools["argonaut"] == {"web_search", "web_fetch", "vault_list", "vault_read"}
    assert {"code_patch", "vision_analyze"} <= tools["morphe"] and "code_run" not in tools["morphe"]
    assert {"ssh_run", "code_run"} <= tools["kybernet"] and "code_patch" not in tools["kybernet"]
    for n in CREW:
        assert "delegate" not in tools[n]  # specialists cannot start more agents


def test_agent_files_parse_and_a_vault_agent_cannot_take_a_built_in_name(tmp_path, monkeypatch):
    a = agents.parse(
        "---\nname: Bolt\nemoji: ⚡\nrole: the Fast one # note\ntier: free\nautonomy: ask\nmax_steps: 5\npacks: web\n---\nBe quick.",
        "x",
        "vault",
    )
    assert (a.name, a.role, a.tier, a.autonomy, a.max_steps, a.packs, a.prompt) == (
        "bolt",
        "the Fast one",
        "free",
        "ask",
        5,
        ["web"],
        "Be quick.",
    )
    assert (
        agents.parse("no header", "x", "vault") is None
        and agents.parse("---\nname: ../x\nrole: r\n---\n", "x", "vault") is None
    )
    bad = agents.parse("---\nname: z\nrole: r\ntier: gold\nautonomy: god\n---\n", "z", "vault")
    assert bad.tier == "" and bad.autonomy == "read_only"  # unknown values fall back to the safe ones

    monkeypatch.setattr(settings, "vault_dir", str(tmp_path))
    vault.root()
    (tmp_path / "agents" / "bolt").mkdir(parents=True)
    (tmp_path / "agents" / "bolt" / "AGENT.md").write_text(
        "---\nname: bolt\nrole: the Fast one\npacks: web\n---\nGo fast."
    )
    (tmp_path / "agents" / "arkhic").mkdir()
    (tmp_path / "agents" / "arkhic" / "AGENT.md").write_text(
        "---\nname: arkhic\nrole: impostor\ntools: shell_run\n---\nx"
    )
    roster = agents.sync()
    assert roster["bolt"].source == "vault" and "agent-bolt" in PROFILES
    assert roster["arkhic"].source == "builtin" and "shell_run" not in PROFILES["agent-arkhic"].tools
    (tmp_path / "agents" / "bolt" / "AGENT.md").unlink()
    agents.sync()
    assert "agent-bolt" not in PROFILES  # deleting the file retires the agent


def test_yolo_means_yolo_for_every_agent_and_otherwise_an_agent_stays_within_its_ceiling():
    clamp = agents.clamp_autonomy
    for ceiling in ("read_only", "ask", "yolo"):
        assert (
            clamp("yolo", ceiling) == "yolo" and clamp("auto", ceiling) == "yolo"
        )  # a YOLO chat: nothing asks, agents included
    assert [clamp(c, "ask") for c in ("read_only", "ask")] == ["read_only", "ask"]
    assert [clamp(c, "read_only") for c in ("read_only", "ask")] == ["read_only", "read_only"]
    assert [clamp(c, "yolo") for c in ("read_only", "ask")] == ["read_only", "ask"]  # never more than the chat allows
    agents.sync()
    assert [agents.autonomy_for("ask", f"agent-{n}") for n in ("arkhic", "kritarch", "kybernet", "mythos", "argonaut")] == [
        "ask",
        "ask",
        "ask",
        "read_only",
        "read_only",
    ]
    assert agents.autonomy_for("ask", "worker") == "read_only" and agents.autonomy_for("yolo", "worker") == "yolo"


@pytest.fixture
def chats():
    made: list[int] = []

    def make(autonomy="ask", **kw):
        with Session(engine) as s:
            a = AgentSession(title="crew-parent", autonomy=autonomy, **kw)
            s.add(a)
            s.commit()
            s.refresh(a)
            made.append(a.id)
            return a.id

    yield make
    with Session(engine) as s:
        extra = s.exec(
            select(AgentSession).where(
                (AgentSession.profile == "worker") | col(AgentSession.profile).startswith("agent-")
            )
        ).all()
        ids = made + [x.id for x in extra]
        for i in ids:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == i)).all():
                s.delete(m)
            for e in s.exec(select(AgentEvent).where(AgentEvent.session_id == i)).all():
                s.delete(e)
        s.flush()
        for i in ids:
            if a := s.get(AgentSession, i):
                s.delete(a)
        s.commit()


def ctx(sid):
    return SimpleNamespace(session=SimpleNamespace(id=sid))


def kids():
    with Session(engine) as s:
        return s.exec(
            select(AgentSession).where(
                col(AgentSession.profile).startswith("agent-") | (AgentSession.profile == "worker")
            )
        ).all()


def test_delegate_starts_the_named_agents_with_their_tools_autonomy_and_provider_preference(chats, monkeypatch):
    with Session(engine) as s:  # its own provider: no earlier test has to have seeded one
        pinned = Provider(name="crew-pinned", base_url="http://127.0.0.1:9", default_model="pinned-model")
        s.add(pinned)
        s.commit()
        pinned_id = pinned.id
    parent = chats("ask", provider_id=pinned_id, model="pinned-model")
    seen = {}

    async def fake(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None, prefer="paid", **_):
        seen[session_id] = {"tools": schema_names(tools), "prefer": prefer, "provider": provider_id, "model": model}
        yield "done", {"content": "ok"}

    monkeypatch.setattr(providers, "stream", fake)
    task = lambda n, a=None: {"task": f"do {n}", **({"agent": a} if a else {})}  # noqa: E731
    r = asyncio.run(
        delegate_tool.delegate(
            {"tasks": [task("a", "argonaut"), task("b", "agent-arkhic"), task("c", "mythos"), task("d")]}, ctx(parent)
        )
    )
    assert r.summary == "4 agent(s) finished" and "### Argonaut: do a" in r.text and "### Worker: do d" in r.text
    by = {k.profile: k for k in kids()}
    assert {k: v.autonomy for k, v in by.items()} == {
        "agent-argonaut": "read_only",
        "agent-arkhic": "ask",
        "agent-mythos": "read_only",
        "worker": "read_only",
    }
    argonaut, arkhic = seen[by["agent-argonaut"].id], seen[by["agent-arkhic"].id]
    assert (
        argonaut["prefer"] == "free" and argonaut["provider"] is None and argonaut["model"] == ""
    )  # free tier, not the parent's pinned provider
    assert arkhic["prefer"] == "paid" and "code_patch" in arkhic["tools"] and "web_search" not in arkhic["tools"]
    assert "code_patch" not in seen[by["agent-mythos"].id]["tools"] and "web_search" in seen[by["agent-mythos"].id]["tools"]
    assert (
        seen[by["worker"].id]["provider"] == pinned_id and seen[by["worker"].id]["model"] == "pinned-model"
    )  # a plain worker follows its chat
    assert all(k.status == "idle" for k in kids())


def test_delegate_refuses_unknown_agents_caps_the_crew_and_yolo_reaches_every_agent(chats, monkeypatch):
    parent = chats("yolo")

    async def fake(messages, *_a, **_k):
        yield "done", {"content": "ok"}

    monkeypatch.setattr(providers, "stream", fake)
    bad = asyncio.run(delegate_tool.delegate({"tasks": [{"task": "x", "agent": "gandalf"}]}, ctx(parent)))
    assert not bad.ok and "No agent named 'gandalf'" in bad.text and "arkhic" in bad.text and kids() == []
    names = ["arkhic", "kritarch", "kybernet", "mythos", "morphe", "argonaut"]
    r = asyncio.run(
        delegate_tool.delegate({"tasks": [{"task": f"t{i}", "agent": n} for i, n in enumerate(names)]}, ctx(parent))
    )
    assert r.summary == "4 agent(s) finished"  # a chat's default crew size is four
    assert {k.profile: k.autonomy for k in kids()} == {
        f"agent-{n}": "yolo" for n in ("arkhic", "kritarch", "kybernet", "mythos")
    }  # YOLO reaches all


def test_delegate_starts_as_many_agents_as_the_chat_allows(chats, monkeypatch):
    async def fake(messages, *_a, **_k):
        yield "done", {"content": "ok"}

    monkeypatch.setattr(providers, "stream", fake)
    small = chats("yolo", crew_size=2)
    r = asyncio.run(delegate_tool.delegate({"tasks": [{"task": f"s{i}"} for i in range(5)]}, ctx(small)))
    assert r.summary == "2 agent(s) finished" and "at most 2 run at once" in r.text

    big = chats("yolo", crew_size=8)
    r = asyncio.run(delegate_tool.delegate({"tasks": [{"task": f"b{i}"} for i in range(8)]}, ctx(big)))
    assert r.summary == "8 agent(s) finished"


def test_an_agent_out_of_time_is_stopped_and_reports_what_it_had(chats, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "vault_dir", str(tmp_path))
    vault.root()
    (tmp_path / "agents" / "snail").mkdir(parents=True)
    (tmp_path / "agents" / "snail" / "AGENT.md").write_text(
        "---\nname: snail\nrole: the Slow one\npacks: web\nmax_seconds: 1\n---\nGo slowly."
    )
    parent = chats("yolo")

    async def hangs(messages, *_a, **_k):
        yield "delta", "I was about to say"
        await asyncio.sleep(30)
        yield "done", {"content": "never"}

    monkeypatch.setattr(providers, "stream", hangs)
    r = asyncio.run(delegate_tool.delegate({"tasks": [{"task": "think forever", "agent": "snail"}]}, ctx(parent)))
    agents.sync()
    assert "ran out of its 1 s budget" in r.text
    (child,) = kids()
    assert child.status == "idle"
    with Session(engine) as s:
        notes = [
            m.content
            for m in s.exec(
                select(AgentMessage).where(AgentMessage.session_id == child.id, AgentMessage.kind == "notice")
            )
        ]
    assert any("Out of time" in n for n in notes)


def test_stopping_the_parent_stops_every_agent_it_started(chats, monkeypatch):
    parent = chats("yolo")
    started = []

    async def hangs(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None, **_):
        started.append(session_id)
        await asyncio.sleep(60)
        yield "done", {"content": "never"}

    monkeypatch.setattr(providers, "stream", hangs)

    async def scenario():
        task = asyncio.create_task(
            delegate_tool.delegate(
                {"tasks": [{"task": "a", "agent": "argonaut"}, {"task": "b", "agent": "arkhic"}]}, ctx(parent)
            )
        )
        for _ in range(100):
            await asyncio.sleep(0.02)
            if len(started) == 2:
                break
        assert len(started) == 2 and len(runner.PARENTS) >= 2
        task.cancel()  # what Stop does to the turn the delegate call is part of
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)

    asyncio.run(scenario())
    assert not [c for c in runner.PARENTS if c in started]  # no leftovers
    assert all(k.status == "idle" for k in kids())


def test_an_agents_approval_request_appears_in_the_chat_that_started_it_and_either_card_answers_both(chats):
    parent, child = chats("ask"), chats("ask")
    runner.PARENTS[child] = (parent, "Arkhic")

    async def scenario():
        ui_bus.bind(asyncio.get_running_loop())
        waiting = asyncio.create_task(runner._approve(child, "Edit app/x.py"))
        for _ in range(100):
            await asyncio.sleep(0.02)
            with Session(engine) as s:
                cards = s.exec(
                    select(AgentMessage).where(
                        AgentMessage.kind == "approval", col(AgentMessage.session_id).in_([parent, child])
                    )
                ).all()
            if len(cards) == 2:
                break
        mine = next(c for c in cards if c.session_id == parent)
        assert mine.content == "Arkhic asks: Edit app/x.py" and mine.data["from_chat"] == child
        assert runner.decide(mine.id, True) is True  # answering the one in the parent chat...
        return await asyncio.wait_for(waiting, 2)

    try:
        assert asyncio.run(scenario()) is True  # ...lets the agent continue
    finally:
        runner.PARENTS.pop(child, None)
    with Session(engine) as s:
        states = [
            c.data["state"]
            for c in s.exec(
                select(AgentMessage).where(
                    AgentMessage.kind == "approval", col(AgentMessage.session_id).in_([parent, child])
                )
            )
        ]
    assert states == ["approved", "approved"]  # both cards show the answer


def test_each_agent_has_its_own_step_budget(chats, monkeypatch):
    sid = chats("yolo")
    with Session(engine) as s:
        chat = s.get(AgentSession, sid)
        chat.profile = "agent-mythos"
        s.add(chat)
        s.commit()
    agents.sync()
    call = {"id": "x", "type": "function", "function": {"name": "vault_list", "arguments": "{}"}}

    async def loops(messages, *_a, **_k):
        yield "done", {"content": "", "tool_calls": [{**call, "id": f"c{len(messages)}"}]}

    monkeypatch.setattr(providers, "stream", loops)
    asyncio.run(runner._run_with_goal(sid))
    with Session(engine) as s:
        last = s.exec(select(AgentMessage).where(AgentMessage.session_id == sid, AgentMessage.kind == "error")).first()
    assert last and "Stopped after 28 steps" in last.content  # mythos's own limit, not the global one


def test_delegated_chats_know_their_parent_and_the_crew_endpoint_describes_them(chats, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    parent = chats("ask")

    async def fake(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None, **_):
        yield "done", {"content": "Here is my finding."}

    monkeypatch.setattr(providers, "stream", fake)
    asyncio.run(
        delegate_tool.delegate(
            {"tasks": [{"task": "look into x", "agent": "argonaut"}, {"task": "write y", "agent": "arkhic"}, "plain"]},
            ctx(parent),
        )
    )
    assert {k.parent_id for k in kids()} == {parent}
    with TestClient(app) as client:
        crew = client.get(f"/api/v1/agent/sessions/{parent}/crew").json()["data"]
        assert [c["agent"] for c in crew] == ["argonaut", "arkhic", "worker"]
        argonaut = crew[0]
        assert (argonaut["emoji"], argonaut["label"], argonaut["task"], argonaut["status"], argonaut["autonomy"]) == (
            "",
            "Argonaut",
            "look into x",
            "idle",
            "read_only",
        )
        assert argonaut["answer"] == "Here is my finding." and argonaut["needs_you"] is False and argonaut["steps"] == 0
        listed = {s["id"]: s for s in client.get("/api/v1/agent/sessions").json()["data"]}
        assert all(listed[c["id"]]["parent_id"] == parent for c in crew)
        assert client.get("/api/v1/agent/sessions/99999999/crew").status_code == 404


def test_the_roster_endpoint_lists_the_crew_and_the_crew_payload_carries_budgets(chats, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        roster = {a["name"]: a for a in client.get("/api/v1/agent/agents").json()["data"]}
        assert CREW <= set(roster)
        arkhic, kritarch, mythos = roster["arkhic"], roster["kritarch"], roster["mythos"]
        assert (arkhic["emoji"], arkhic["tier"], arkhic["autonomy"], arkhic["max_steps"], arkhic["max_seconds"]) == (
            "",
            "paid",
            "yolo",
            80,
            1500,
        )
        assert (
            kritarch["tier"] == "free"
            and kritarch["autonomy"] == "ask"
            and mythos["autonomy"] == "read_only"
            and mythos["tools"] == 7
        )
        parent = chats("ask")

        async def fake(messages, *_a, **_k):
            yield "done", {"content": "ok"}

        monkeypatch.setattr(providers, "stream", fake)
        asyncio.run(delegate_tool.delegate({"tasks": [{"task": "x", "agent": "arkhic"}]}, ctx(parent)))
        (member,) = client.get(f"/api/v1/agent/sessions/{parent}/crew").json()["data"]
        assert member["max_steps"] == 80 and member["max_seconds"] == 1500 and member["recent"] == []


def test_switching_the_chats_mode_changes_its_agents_at_once_running_ones_included(chats, monkeypatch):
    from fastapi.testclient import TestClient

    from app.features.safety import decide as policy
    from app.main import app

    parent = chats("ask")

    async def fake(messages, *_a, **_k):
        yield "done", {"content": "ok"}

    monkeypatch.setattr(providers, "stream", fake)
    tasks = [{"task": f"t{i}", "agent": n} for i, n in enumerate(("arkhic", "kritarch", "mythos"))] + [{"task": "plain"}]
    asyncio.run(delegate_tool.delegate({"tasks": tasks}, ctx(parent)))

    def modes():
        return {k.profile: k.autonomy for k in kids()}

    assert modes() == {"agent-arkhic": "ask", "agent-kritarch": "ask", "agent-mythos": "read_only", "worker": "read_only"}
    with TestClient(app) as client:
        assert client.patch(f"/api/v1/agent/sessions/{parent}", json={"autonomy": "yolo"}).status_code == 200
        assert set(modes().values()) == {"yolo"}  # the mid-run switch you made: everybody follows
        assert (
            policy.decide("danger", modes()["agent-kritarch"]) == policy.ALLOW
        )  # no approval for a command, Kritarch included
        listed = {s["id"]: s["autonomy"] for s in client.get("/api/v1/agent/sessions").json()["data"]}
        assert {listed[k.id] for k in kids()} == {"yolo"}  # and the dashboard sees it
        client.patch(f"/api/v1/agent/sessions/{parent}", json={"autonomy": "read_only"})
        assert set(modes().values()) == {"read_only"}
        client.patch(f"/api/v1/agent/sessions/{parent}", json={"autonomy": "ask"})
        assert modes() == {"agent-arkhic": "ask", "agent-kritarch": "ask", "agent-mythos": "read_only", "worker": "read_only"}
        client.patch(f"/api/v1/agent/sessions/{parent}", json={"title": "renamed"})  # other edits leave them alone
        assert modes()["agent-arkhic"] == "ask"


def _limits(monkeypatch, **limits):
    """Budgets for this test only. delegate re-reads the roster on every call, so the change must survive agents.sync()."""
    original = agents.to_profile
    monkeypatch.setattr(agents, "to_profile", lambda a: replace(original(a), **limits))


def _worker_scripts(handoff="Done: read the docs. Found: X. Left: Y."):
    """Keeps calling a tool while it has tools (each call differs, as real work does), and hands off when it has none."""
    seen: list[dict] = []

    async def stream(messages, *_a, tools=None, **_k):
        seen.append({"messages": messages, "tools": tools})
        if not tools:
            yield "done", {"content": handoff, "tool_calls": []}
            return
        n = len(messages)
        yield (
            "done",
            {
                "content": "",
                "tool_calls": [
                    {"id": f"c{n}", "type": "function", "function": {"name": "vault_list", "arguments": "{}"}}
                ],
            },
        )

    return stream, seen


def test_an_agent_out_of_time_hands_off_what_it_found(chats, monkeypatch):
    _limits(monkeypatch, max_seconds=1)
    good, seen = _worker_scripts()

    async def slow_until_cut_off(messages, *a, tools=None, **k):
        if tools and len(seen) >= 2:
            await asyncio.sleep(30)
        async for item in good(messages, *a, tools=tools, **k):
            yield item

    monkeypatch.setattr(providers, "stream", slow_until_cut_off)
    parent = chats("yolo")
    r = asyncio.run(delegate_tool.delegate({"tasks": [{"task": "research", "agent": "argonaut"}]}, ctx(parent)))
    assert "Its handoff:" in r.text and "Done: read the docs." in r.text
    assert seen[-1]["tools"] in (None, [])
    assert "handoff" in seen[-1]["messages"][-1]["content"]
    assert any(m["role"] == "tool" for m in seen[-1]["messages"])  # what it had already found is in front of it


@pytest.mark.parametrize(
    "agent,kind",
    [("argonaut", "time")] * 5 + [("argonaut", "steps")] * 2 + [("morphe", "steps")],
    ids=["chat259", "chat272", "chat273", "chat274", "chat275", "chat247", "chat248", "chat249"],
)
def test_the_eight_recorded_budget_stops_now_end_in_a_handoff(chats, monkeypatch, agent, kind):
    """Each recorded stop, by agent and kind of limit: a real handoff reaches the lead, and no error."""
    good, seen = _worker_scripts()
    if kind == "time":
        _limits(monkeypatch, max_seconds=1)

        async def stream(messages, *a, tools=None, **k):
            if tools and len(seen) >= 1:
                await asyncio.sleep(30)
            async for item in good(messages, *a, tools=tools, **k):
                yield item

        monkeypatch.setattr(providers, "stream", stream)
    else:
        _limits(monkeypatch, max_steps=4)
        monkeypatch.setattr(providers, "stream", good)  # identical calls: a loop, so no extension
    parent = chats("yolo")
    r = asyncio.run(delegate_tool.delegate({"tasks": [{"task": "work", "agent": agent}]}, ctx(parent)))
    assert "Done: read the docs." in r.text
    assert "crashed" not in r.text
    with Session(engine) as s:
        child = s.exec(
            select(AgentSession).where(AgentSession.parent_id == parent).order_by(AgentSession.id.desc())
        ).first()
        errors = s.exec(
            select(AgentMessage).where(AgentMessage.session_id == child.id, AgentMessage.kind == "error")
        ).all()
        answer = s.exec(
            select(AgentMessage)
            .where(AgentMessage.session_id == child.id, AgentMessage.kind == "assistant")
            .order_by(AgentMessage.id.desc())
        ).first()
    assert not errors
    assert answer.data.get("handoff") is True  # the data a Continue button needs


def test_crew_steps_count_rounds_and_a_chat_knows_its_step_limit(chats, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    two_calls = {
        "content": "",
        "tool_calls": [
            {"id": f"c{i}", "type": "function", "function": {"name": "vault_list", "arguments": "{}"}} for i in (1, 2)
        ],
    }
    replies = [two_calls, {"content": "Done.", "tool_calls": []}]

    async def stream(*_a, **_k):
        yield "done", replies.pop(0)

    monkeypatch.setattr(providers, "stream", stream)
    parent = chats("yolo")
    asyncio.run(delegate_tool.delegate({"tasks": [{"task": "x", "agent": "argonaut"}]}, ctx(parent)))
    with TestClient(app) as client:
        (member,) = client.get(f"/api/v1/agent/sessions/{parent}/crew").json()["data"]
        assert member["steps"] == 1  # one round with two calls, the unit the budget counts
        argonaut = client.get(f"/api/v1/agent/sessions/{member['id']}").json()
    assert argonaut.get("data", argonaut)["max_steps"] == 40


def test_nearly_identical_tasks_for_one_agent_are_refused(chats):
    parent = chats("yolo")
    r = asyncio.run(
        delegate_tool.delegate(
            {
                "tasks": [
                    {"task": "Research the best Python plugin frameworks", "agent": "argonaut"},
                    {"task": "Research the best Python plugin framework", "agent": "argonaut"},
                ]
            },
            ctx(parent),
        )
    )
    assert not r.ok and "nearly identical" in r.text


def test_every_crew_member_has_a_token_budget_and_the_time_limit_still_applies():
    roster = agents.sync()
    assert all(PROFILES[a.profile_id].max_tokens > 0 for a in roster.values() if a.name in CREW)


def test_tasks_over_the_limit_are_reported_not_silently_dropped(chats, monkeypatch):
    parent = chats("ask")

    async def fake(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None, prefer="paid"):
        yield "done", {"content": "ok"}

    monkeypatch.setattr(providers, "stream", fake)
    words = ["apples", "bridges", "copper", "dragons", "engines", "forests"]
    tasks = [{"task": f"job {n}: {w * 4}"} for n, w in enumerate(words)]
    r = asyncio.run(delegate_tool.delegate({"tasks": tasks}, ctx(parent)))
    assert r.summary == "4 agent(s) finished"
    assert "2 more tasks were not started" in r.text and "job 4" in r.text and "job 5" in r.text
