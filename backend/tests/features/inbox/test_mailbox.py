"""Words sent while the agent works: stored at once, handed over at a safe moment, framed so the model knows."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.agent import runner
from app.agent.adapters import mailbox
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession
from app.main import app
from app.providers import client as providers
from tests.coreutil import run_core


@pytest.fixture
def agent():
    with Session(engine) as s:
        a = AgentSession(title="mail", autonomy="ask")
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


def _say_while_working(agent, text, lane, state="pending"):
    with Session(engine) as s:
        s.add(
            AgentMessage(
                session_id=agent.id, kind="user", content=text, data={"lane": lane, "state": state, "during": "x"}
            )
        )
        s.commit()


def _model(agent, replies, mid_turn):
    """A scripted model; `mid_turn` runs while the first reply is being produced (the person speaks then)."""
    seen: list[list[dict]] = []
    it = iter(replies)

    async def fake(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None, **_):
        seen.append(messages)
        if len(seen) == 1:
            mid_turn()
        reply = next(it)
        yield "done", reply

    return fake, seen


def _user_texts(messages):
    return [m["content"] for m in messages if m["role"] == "user"]


def test_a_steer_lands_after_the_tool_results_and_is_framed(agent, monkeypatch):
    call = {"id": "c1", "type": "function", "function": {"name": "no_such_tool", "arguments": "{}"}}
    fake, seen = _model(
        agent,
        [{"content": "", "tool_calls": [call]}, {"content": "ok"}],
        lambda: _say_while_working(agent, "use the blue one", "steer"),
    )
    monkeypatch.setattr(providers, "stream", fake)
    run_core(agent.id)
    assert len(seen) == 2
    assert all("blue" not in t for t in _user_texts(seen[0]))  # pending words are not in the first request
    roles = [m["role"] for m in seen[1]]
    assert roles[-3:] == ["assistant", "tool", "user"]  # the tool call is answered before the person's words
    last = seen[1][-1]["content"].split("\n\n[Now: ")[0]
    assert "sent this while you were working" in last and last.endswith("use the blue one")


def test_a_queued_message_waits_for_the_turn_to_finish(agent, monkeypatch):
    fake, seen = _model(
        agent, [{"content": "done"}, {"content": "next"}], lambda: _say_while_working(agent, "then do B", "queue")
    )
    monkeypatch.setattr(providers, "stream", fake)
    run_core(agent.id)
    assert len(seen) == 2  # the turn went on instead of ending
    assert _user_texts(seen[1])[-1].split("\n\n[Now: ")[0] == "then do B"  # no mid-turn frame: it is simply the next request


def test_a_withdrawn_message_is_never_delivered(agent, monkeypatch):
    fake, seen = _model(
        agent, [{"content": "done"}], lambda: _say_while_working(agent, "never mind", "steer", state="withdrawn")
    )
    monkeypatch.setattr(providers, "stream", fake)
    run_core(agent.id)
    assert len(seen) == 1


def test_pending_words_survive_to_the_next_run_when_the_turn_ends_stopped(agent):
    _say_while_working(agent, "late", "steer")
    assert mailbox.deliver(agent.id, plain=True) == 1
    with Session(engine) as s:
        row = s.exec(select(AgentMessage).where(AgentMessage.session_id == agent.id)).one()
    assert row.data["state"] == "delivered" and row.data["frame"] is None


def test_the_api_stores_a_message_sent_mid_turn_and_lets_it_be_withdrawn(agent, monkeypatch):
    runner._queued.add(agent.id)
    try:
        with TestClient(app) as client:
            with Session(engine) as s:  # after startup: it sweeps chats left "running" by a restart
                a = s.get(AgentSession, agent.id)
                a.status = "running"
                s.add(a)
                s.commit()
            made = client.post(
                f"/api/v1/agent/sessions/{agent.id}/messages", json={"text": "also check B", "lane": "queue"}
            )
            assert made.status_code == 201
            msg = made.json()["data"]
            assert msg["data"]["state"] == "pending" and msg["data"]["lane"] == "queue"
            assert (
                client.patch(f"/api/v1/agent/sessions/{agent.id}/messages/{msg['id']}", json={"withdraw": True}).json()[
                    "data"
                ]["data"]["state"]
                == "withdrawn"
            )
            # once withdrawn (or delivered) it can no longer be changed
            assert (
                client.patch(
                    f"/api/v1/agent/sessions/{agent.id}/messages/{msg['id']}", json={"lane": "steer"}
                ).status_code
                == 409
            )
    finally:
        runner._queued.discard(agent.id)


def test_words_that_arrive_as_the_turn_ends_start_another_run(agent):
    async def scenario():
        queue: asyncio.Queue[int] = asyncio.Queue()
        runner._queued.add(agent.id)
        _say_while_working(agent, "just in time", "steer")
        again = await runner._finish(agent.id, queue)
        return again, queue.qsize()

    try:
        again, queued = asyncio.run(scenario())
    finally:
        runner._queued.discard(agent.id)
        runner._rerun.discard(agent.id)
    assert again is True and queued == 1
    assert not mailbox.pending(agent.id)


def test_a_redirect_cuts_the_running_step_and_the_chat_runs_again(agent, monkeypatch):
    async def slow(session_id):
        await asyncio.sleep(30)

    monkeypatch.setattr(runner, "_run_with_goal", slow)

    async def scenario():
        one = asyncio.create_task(runner._run_one(agent.id))
        await asyncio.sleep(0.05)
        _say_while_working(agent, "stop that, do B", "redirect")
        runner.cut(agent.id)
        await asyncio.wait_for(one, 5)

    try:
        asyncio.run(scenario())
        assert agent.id in runner._rerun  # the chat is picked up again, now with the message in hand
    finally:
        runner._rerun.discard(agent.id)
    with Session(engine) as s:
        rows = s.exec(select(AgentMessage).where(AgentMessage.session_id == agent.id).order_by(AgentMessage.id)).all()
    assert rows[0].data["state"] == "delivered" and rows[0].data["frame"] == "redirect"
    assert "Interrupted the current step" in rows[-1].content


def test_at_name_sends_the_words_to_that_crew_member_not_the_parent(agent):
    with Session(engine) as s:
        kid = AgentSession(title="Worker: dig", profile="worker", status="running", parent_id=agent.id)
        s.add(kid)
        s.commit()
        s.refresh(kid)
    runner._queued.add(agent.id)
    runner.PARENTS[kid.id] = (agent.id, "Worker")
    try:
        with TestClient(app) as client:
            with Session(engine) as s:
                a = s.get(AgentSession, agent.id)
                a.status = "running"
                s.add(a)
                s.add(s.get(AgentSession, kid.id))
                s.get(AgentSession, kid.id).status = "running"
                s.commit()
            url = f"/api/v1/agent/sessions/{agent.id}/messages"
            routed = client.post(url, json={"text": "@worker also check B"}).json()["data"]
            assert routed["data"]["state"] == "routed" and routed["data"]["to_chats"] == [kid.id]
            stranger = client.post(url, json={"text": "@nobody hello"}).json()["data"]
            assert stranger["data"]["state"] == "pending"  # no such member running: it is for the parent
        theirs = mailbox.pending(kid.id)
        assert [m.content for m in theirs] == ["also check B"] and theirs[0].data["from_parent"] == agent.id
        assert [m.content for m in mailbox.pending(agent.id)] == ["@nobody hello"]
        assert mailbox.withdraw(kid.id) == 1  # a member that finished unread has its mail taken back
    finally:
        runner._queued.discard(agent.id)
        runner.PARENTS.pop(kid.id, None)
        with Session(engine) as s:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == kid.id)).all():
                s.delete(m)
            s.flush()
            s.delete(s.get(AgentSession, kid.id))
            s.commit()


def test_the_parent_is_told_about_words_sent_to_its_crew(agent):
    from app.agent.adapters.store_sql import SqlStore
    from app.core.messages import build_messages

    with Session(engine) as s:
        s.add(
            AgentMessage(
                session_id=agent.id,
                kind="user",
                content="@argonaut check B",
                data={"state": "routed", "frame": "routed", "to": "Argonaut"},
            )
        )
        s.commit()
    text = build_messages(SqlStore().read(agent.id))[-1]["content"]
    assert "crew member Argonaut directly" in text and "check B" in text
