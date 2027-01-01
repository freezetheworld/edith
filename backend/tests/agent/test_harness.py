import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.agent.registry import tool
from app.agent.types import ACT, ToolResult
from app.features.safety import decide as policy
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession
from app.main import app
from app.providers import client as providers
from tests.coreutil import run_core


def test_policy_matrix():
    assert policy.decide("read", "read_only") == policy.ALLOW
    assert policy.decide(ACT, "read_only") == policy.DENY
    assert policy.decide(ACT, "ask") == policy.NEEDS_APPROVAL
    assert policy.decide(ACT, "yolo") == policy.ALLOW


@pytest.fixture
def agent():
    with Session(engine) as s:
        a = AgentSession(title="t", autonomy="ask")
        s.add(a)
        s.commit()
        s.refresh(a)
        yield a
        for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == a.id)).all():
            s.delete(m)
        for e in s.exec(select(AgentEvent).where(AgentEvent.session_id == a.id)).all():
            s.delete(e)
        s.flush()
        s.delete(s.get(AgentSession, a.id))
        s.commit()


def _scripted(replies):
    it = iter(replies)

    async def fake(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None):
        reply = next(it)
        if reply.get("content"):
            yield "delta", reply["content"]
        yield "done", reply

    return fake


def test_turn_runs_tools_then_answers(agent, monkeypatch):
    @tool("test_echo", "echo", {"type": "object", "properties": {"x": {"type": "string"}}})
    async def echo(args, ctx):
        return ToolResult(text=f"echo {args['x']}", summary="Echoed")

    from app.agent.registry import PROFILES

    PROFILES[agent.profile].tools.append("test_echo")
    call = {"id": "c1", "type": "function", "function": {"name": "test_echo", "arguments": '{"x": "hi"}'}}
    monkeypatch.setattr(
        providers, "stream", _scripted([{"content": "Looking.", "tool_calls": [call]}, {"content": "All done."}])
    )

    try:
        run_core(agent.id)
    finally:
        PROFILES[agent.profile].tools.remove("test_echo")
    with Session(engine) as s:
        kinds = [
            m.kind for m in s.query(AgentMessage).filter(AgentMessage.session_id == agent.id).order_by(AgentMessage.id)
        ]
        assert kinds == ["assistant", "tool", "assistant"], [
            m.content for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == agent.id))
        ]
    from app.agent.adapters.store_sql import SqlStore
    from app.core.messages import build_messages

    msgs = build_messages(SqlStore().read(agent.id))
    assert [m["role"] for m in msgs] == ["assistant", "tool", "assistant"]
    assert msgs[1]["content"] == "echo hi" and msgs[0]["tool_calls"][0]["id"] == "c1"


def test_sessions_api_validates_autonomy():
    with TestClient(app) as client:
        assert client.post("/api/v1/agent/sessions", json={"autonomy": "bogus"}).status_code == 422
        made = client.post("/api/v1/agent/sessions", json={}).json()["data"]
        assert client.post(f"/api/v1/agent/sessions/{made['id']}/messages", json={"text": " "}).status_code == 422
        assert client.get("/api/v1/agent/profiles").json()["data"][0]["id"] == "browser"
        assert client.delete(f"/api/v1/agent/sessions/{made['id']}").status_code == 204


def test_danger_needs_approval_except_in_yolo():
    assert policy.decide("danger", "ask") == policy.NEEDS_APPROVAL
    assert policy.decide("danger", "read_only") == policy.DENY
    assert policy.decide("danger", "yolo") == policy.ALLOW  # yolo means yolo: not even the shell asks
    assert policy.decide("danger", "auto") == policy.ALLOW  # the old name still works for saved chats


def test_vault_is_sandboxed(tmp_path, monkeypatch):
    from app.features.vault import store as vault
    from app.foundation.config import settings

    monkeypatch.setattr(settings, "vault_dir", str(tmp_path))
    assert (tmp_path / "CHARTER.md").exists() is False
    vault.root()
    assert (tmp_path / "CHARTER.md").exists() and (tmp_path / "skills").is_dir()
    vault.write("notes/a.md", "hi")
    vault.write("notes/a.md", "more", append=True)
    assert vault.read("notes/a.md") == "hi\n\nmore"
    for bad in ("../x.md", "/etc/passwd", "notes/../../x.md", "notes/script.sh"):
        with pytest.raises(ValueError):
            vault.write(bad, "x")


def test_commands_parse_and_goal_lifecycle(agent):
    from app.agent import commands

    assert commands.parse("/goal  find 3 jobs ") == ("goal", "find 3 jobs")
    assert commands.parse("/home/me/file") is None and commands.parse("hello /goal") is None
    with Session(engine) as s:
        a = s.get(AgentSession, agent.id)
        res = commands.COMMANDS["goal"].handler(s, a, "find 3 jobs")
        assert res.prompt.startswith("New goal: find 3 jobs") and a.goal_state == "active"
        commands.COMMANDS["goal"].handler(s, a, "pause")
        assert a.goal_state == "paused"
        assert commands.COMMANDS["goal"].handler(s, a, "resume").prompt and a.goal_state == "active"
        commands.COMMANDS["goal"].handler(s, a, "clear")
        assert a.goal == "" and a.goal_state == ""


def test_goal_keeps_working_until_complete(agent, monkeypatch):
    from app.agent import runner

    with Session(engine) as s:
        a = s.get(AgentSession, agent.id)
        a.goal, a.goal_state = "demo", "active"
        s.add(a)
        s.commit()
    complete = {
        "id": "g1",
        "type": "function",
        "function": {"name": "goal_complete", "arguments": '{"summary": "All done."}'},
    }
    # cycle 1: plain text (turn ends, goal still active) -> auto-continue; cycle 2: goal_complete
    monkeypatch.setattr(
        providers, "stream", _scripted([{"content": "Working on it."}, {"content": "", "tool_calls": [complete]}])
    )
    asyncio.run(runner._run_with_goal(agent.id))
    with Session(engine) as s:
        a = s.get(AgentSession, agent.id)
        rows = s.exec(select(AgentMessage).where(AgentMessage.session_id == agent.id).order_by(AgentMessage.id)).all()
    assert a.goal_state == "done" and a.goal_cycles == 1
    assert [r.kind for r in rows] == ["assistant", "user", "assistant", "tool", "assistant"]
    assert rows[1].data["auto"] and rows[-1].content == "All done."


def test_long_chats_load_in_pages(agent):
    with Session(engine) as s:
        for i in range(25):
            s.add(AgentMessage(session_id=agent.id, kind="user", content=f"m{i}"))
        s.commit()
    with TestClient(app) as client:
        newest = client.get(f"/api/v1/agent/sessions/{agent.id}?limit=10").json()["data"]
        assert [m["content"] for m in newest["messages"]] == [f"m{i}" for i in range(15, 25)] and newest["has_more"]
        older = client.get(f"/api/v1/agent/sessions/{agent.id}?limit=10&before={newest['messages'][0]['id']}").json()[
            "data"
        ]
        assert [m["content"] for m in older["messages"]] == [f"m{i}" for i in range(5, 15)] and older["has_more"]
        oldest = client.get(f"/api/v1/agent/sessions/{agent.id}?limit=10&before={older['messages'][0]['id']}").json()[
            "data"
        ]
        assert len(oldest["messages"]) == 5 and not oldest["has_more"] and oldest["goal_max_cycles"] == 12


def test_projects_group_chats_and_give_them_instructions(agent):
    from app.agent import context

    with TestClient(app) as client:
        project = client.post(
            "/api/v1/projects", json={"name": "Job hunt", "instructions": "Only Next.js roles in the EU."}
        ).json()["data"]
        try:
            assert client.post("/api/v1/projects", json={"name": "  "}).status_code == 422
            moved = client.patch(f"/api/v1/agent/sessions/{agent.id}", json={"project_id": project["id"]}).json()[
                "data"
            ]
            assert moved["project_id"] == project["id"]
            assert client.patch(f"/api/v1/agent/sessions/{agent.id}", json={"project_id": 999999}).status_code == 422
            with Session(engine) as s:
                prompt = context.build_sections(s, s.get(AgentSession, agent.id))
            assert "Project: Job hunt" in prompt and "Only Next.js roles in the EU." in prompt
            # deleting the project keeps the chat, ungrouped
            assert client.delete(f"/api/v1/projects/{project['id']}").status_code == 204
            assert client.get(f"/api/v1/agent/sessions/{agent.id}").json()["data"]["project_id"] is None
            # an explicit null takes a chat out of a project
            again = client.post("/api/v1/projects", json={"name": "Second"}).json()["data"]
            client.patch(f"/api/v1/agent/sessions/{agent.id}", json={"project_id": again["id"]})
            assert (
                client.patch(f"/api/v1/agent/sessions/{agent.id}", json={"project_id": None}).json()["data"][
                    "project_id"
                ]
                is None
            )
            client.delete(f"/api/v1/projects/{again['id']}")
        finally:
            client.delete(f"/api/v1/projects/{project['id']}")


def test_reports_count_tools_tokens_and_price_them(agent):
    from app.foundation.models import UsageEvent

    with TestClient(app) as client:
        made = client.post(
            "/api/v1/providers",
            json={
                "name": "t-priced",
                "base_url": "https://x.test/v1",
                "default_model": "m",
                "input_per_mtok": 2,
                "output_per_mtok": 10,
            },
        ).json()["data"]
        with Session(engine) as s:
            for name, status, ms in (
                ("browser_open", "ok", 100),
                ("browser_open", "ok", 300),
                ("browser_click", "denied", 5),
                ("shell_run", "error", 50),
            ):
                s.add(
                    AgentMessage(
                        session_id=agent.id, kind="tool", content=name, data={"name": name, "status": status, "ms": ms}
                    )
                )
            s.add(AgentMessage(session_id=agent.id, kind="approval", content="Click Send", data={"state": "declined"}))
            s.add(AgentMessage(session_id=agent.id, kind="error", content="Boom"))
            s.add(
                UsageEvent(
                    provider_id=made["id"],
                    model="m",
                    prompt_tokens=1_000_000,
                    completion_tokens=500_000,
                    latency_ms=900,
                )
            )
            s.commit()
        try:
            tools = client.get("/api/v1/reports/tools?days=1").json()["data"]
            assert (tools["total"], tools["ok"], tools["denied"], tools["error"]) == (4, 2, 1, 1)
            open_ = next(t for t in tools["tools"] if t["name"] == "browser_open")
            assert open_["calls"] == 2 and open_["avg_ms"] == 200
            cost = client.get("/api/v1/reports/cost?days=1").json()["data"]
            row = next(r for r in cost["by_model"] if r["name"] == "t-priced · m")
            assert row["cost"] == 7.0 and row["priced"]  # 1M x $2 + 0.5M x $10
            assert client.get("/api/v1/reports/usage?days=1").json()["data"]["total"] >= 1_500_000
            assert client.get("/api/v1/reports/approvals?days=1").json()["data"][0]["decision"] == "declined"
            assert client.get("/api/v1/monitor/status").json()["data"]["database"]["ok"]
            cleared = client.patch(f"/api/v1/providers/{made['id']}", json={"input_per_mtok": None}).json()["data"]
            assert cleared["input_per_mtok"] is None and cleared["output_per_mtok"] == 10
        finally:
            with Session(engine) as s:
                for e in s.exec(select(UsageEvent).where(UsageEvent.provider_id == made["id"])).all():
                    s.delete(e)
                s.commit()
            client.delete(f"/api/v1/providers/{made['id']}")


def test_tool_result_returns_the_full_text_of_a_shortened_result(agent):
    from app.agent.adapters.store_sql import SqlStore
    from app.agent.registry import TOOLS
    from app.agent.types import ToolContext
    from app.core import Event

    SqlStore().append(Event("tool.result", agent.id, {"id": "abc", "name": "web_fetch", "args": {}, "text": "THE FULL PAGE"}))
    ctx = ToolContext(session=agent, emit=lambda _: None)
    got = asyncio.run(TOOLS["tool_result"].handler({"id": "abc"}, ctx))
    assert got.ok and got.text == "THE FULL PAGE"
    assert not asyncio.run(TOOLS["tool_result"].handler({"id": "nope"}, ctx)).ok
