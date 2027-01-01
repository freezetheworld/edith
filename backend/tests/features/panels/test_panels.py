"""Shared panels: the person's choice always beats the agent's, and panel choices must not disturb a chat's history."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import wiring
from app.agent.adapters.store_sql import SqlStore
from app.core.messages import build_messages
from app.features.panels import plugin, state
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession
from app.main import app


@pytest.fixture
def sid():
    with Session(engine) as s:
        chat = AgentSession(title="panels", autonomy="yolo")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        i = chat.id
    yield i
    with Session(engine) as s:
        for table in (AgentEvent, AgentMessage):
            for row in s.exec(select(table).where(table.session_id == i)).all():
                s.delete(row)
        s.flush()
        s.delete(s.get(AgentSession, i))
        s.commit()


def entry(view, panel):
    return next(p for p in view["panels"] if p["id"] == panel)


def agent_tool(sid, **args):
    return asyncio.run(plugin.panel(args, SimpleNamespace(session=SimpleNamespace(id=sid))))


def test_the_agent_cannot_change_what_the_person_decided_and_the_attempt_is_logged(sid):
    assert agent_tool(sid, action="open", panel="tools", reason="Look.").ok
    state.request(sid, "tools", "close", state.PERSON)  # the person overrules the agent
    done = agent_tool(sid, action="open", panel="tools", reason="I want to.")
    assert not done.ok
    assert entry(state.read(sid), "tools")["open"] is False
    with Session(engine) as s:
        last = s.exec(select(AgentEvent).where(AgentEvent.session_id == sid).order_by(AgentEvent.id.desc())).first()
    assert (last.data["by"], last.data["action"]) == ("agent", "open") and last.data["refused"]


def test_the_agent_can_change_what_the_person_decided_when_the_person_asked_for_it(sid):
    state.request(sid, "terminals", "open", state.PERSON)  # the person opened it themselves
    assert not agent_tool(sid, action="close", panel="terminals", reason="Tidy up.").ok  # not asked: refused
    done = agent_tool(sid, action="close", panel="terminals", reason="Close all panels.", asked=True)
    assert done.ok, done.text
    assert entry(state.read(sid), "terminals")["open"] is False
    with Session(engine) as s:
        last = s.exec(select(AgentEvent).where(AgentEvent.session_id == sid).order_by(AgentEvent.id.desc())).first()
    assert last.data["asked"] is True and not last.data.get("refused")


def test_asked_does_not_let_the_agent_close_the_chat(sid):
    assert not agent_tool(sid, action="close", panel="chat", reason="Close all panels.", asked=True).ok


def test_once_the_person_has_placed_a_panel_the_agent_cannot_reorder_any(sid):
    state.request(sid, "tools", "move", state.PERSON, position=0)
    assert not agent_tool(sid, action="move", panel="sources", position=0, reason="Tidier.").ok
    assert state.read(sid)["panels"][0]["id"] == "tools"


def test_a_panel_choice_stays_out_of_the_prompt_and_does_not_hide_an_old_chats_history(sid):
    with Session(engine) as s:  # the regression: one panel event used to make an old chat look already imported
        s.add(AgentMessage(session_id=sid, kind="user", content="from before events existed"))
        s.commit()
    state.request(sid, "sources", "close", state.PERSON, reason="SECRET-MARKER")
    prompt = str(build_messages(SqlStore().read(sid)))
    assert "from before events existed" in prompt and "SECRET-MARKER" not in prompt


def test_unloading_a_plugin_takes_its_panel_away_and_reloading_restores_it_in_place(sid):
    kernel = wiring.build_kernel(None, titles=False)
    state.request(sid, "sources", "open", state.PERSON)
    try:
        kernel.unmount("tools.web")
        assert "sources" not in [p["id"] for p in state.read(sid)["panels"]]
    finally:
        kernel.remount("tools.web")
    before = [p["id"] for p in state.read(sid)["panels"]]
    sources_at = before.index("sources")
    panels = state.read(sid)["panels"]
    assert [p["id"] for p in panels].index("sources") == sources_at  # back in its place
    assert next(p for p in panels if p["id"] == "sources")["open"] is True


def test_the_api_acts_as_the_person(sid):
    with TestClient(app) as client:
        url = f"/api/v1/agent/sessions/{sid}/panels"
        moved = client.post(url, json={"panel": "tools", "action": "move", "position": 0}).json()["data"]
        assert moved["panels"][0]["id"] == "tools" and moved["panels"][0]["order_by"] == "person"
        assert client.post(url, json={"panel": "nope", "action": "open"}).status_code == 422


def test_the_chat_is_always_shown_cannot_be_closed_but_can_be_moved(sid):
    assert entry(state.read(sid), "chat")["title"] == "Chat"
    refused = agent_tool(sid, action="close", panel="chat", reason="Tidy up.")
    assert not refused.ok and "always shown" in refused.text
    view, why = state.request(sid, "chat", "close", state.PERSON)
    assert why and entry(view, "chat")["open"] is not False  # the person cannot hide it either
    state.request(sid, "chat", "move", state.PERSON, position=2)
    assert state.read(sid)["panels"][2]["id"] == "chat"


def test_the_agent_arranges_a_grid_that_opens_its_panels_and_keeps_the_chat_alone(sid):
    done = agent_tool(
        sid, action="arrange", columns=[["chat", "tools"], ["sources", "browser", "sources"]], reason="Tidy."
    )
    assert done.ok, done.text
    view = state.read(sid)
    assert view["grid"][:3] == [["chat"], ["tools"], ["sources"]]  # chat alone, browser left out, no duplicates
    assert view["grid_by"] == "agent" and entry(view, "tools")["open"] is True
    assert [p["id"] for p in view["panels"]][:3] == ["chat", "tools", "sources"]  # the row order follows the grid
    assert "[tools]" in done.text  # she is told the layout she made


def test_a_grid_the_person_made_stands_until_they_hand_it_back(sid):
    state.arrange(sid, [["tools", "sources"], ["chat"]], state.PERSON)
    assert not agent_tool(sid, action="arrange", columns=[["chat"], ["tools"]], reason="Mine.").ok
    assert not agent_tool(sid, action="move", panel="tools", position=3, reason="Mine.").ok
    assert state.read(sid)["grid"][0] == ["tools", "sources"]
    state.arrange(sid, None, state.PERSON)  # Layout → Auto
    assert state.read(sid)["grid"] is None
    assert agent_tool(sid, action="arrange", columns=[["chat"], ["tools", "sources"]], reason="Asked to.").ok

