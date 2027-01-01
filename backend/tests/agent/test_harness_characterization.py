"""Characterization tests: pin down harness behavior that the core/edges refactor (docs/08) must preserve.

They run against the current loop and runner, and later against the new core through the same expectations.
Complements test_harness.py (policy matrix, mid-turn mode change, goal-until-complete, paging).
"""

import asyncio

import pytest
from sqlmodel import Session, select

from app.agent import runner
from app.agent.adapters.store_sql import SqlStore
from app.core import Event
from app.core.messages import build_messages
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession
from app.providers import client as providers
from tests.coreutil import run_core


@pytest.fixture
def agent():
    with Session(engine) as s:
        a = AgentSession(title="char", autonomy="ask")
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


def _rows(agent):
    with Session(engine) as s:
        return s.exec(select(AgentMessage).where(AgentMessage.session_id == agent.id).order_by(AgentMessage.id)).all()


def _call(call_id, name, args="{}"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}


def test_ask_user_ends_the_turn_and_waits(agent, monkeypatch):
    ask = _call("a1", "ask_user", '{"message": "Which account?"}')
    monkeypatch.setattr(providers, "stream", _scripted([{"content": "", "tool_calls": [ask]}]))

    async def never(*_):
        raise AssertionError("ask_user is read-risk and never needs approval")

    run_core(agent.id, never)
    rows = _rows(agent)
    assert [r.kind for r in rows] == ["assistant", "tool", "assistant"]
    assert rows[-1].content == "Which account?" and rows[-1].data["asks"] is True
    with Session(engine) as s:
        assert s.get(AgentSession, agent.id).status == "waiting"


def test_stop_before_the_first_step_adds_a_notice_and_never_calls_the_model(agent, monkeypatch):
    async def boom(*_a, **_k):
        raise AssertionError("the model must not be called after a stop")
        yield  # pragma: no cover

    monkeypatch.setattr(providers, "stream", boom)

    async def never(*_):
        raise AssertionError

    run_core(agent.id, never, lambda: True)
    rows = _rows(agent)
    assert [(r.kind, r.content) for r in rows] == [("notice", "Stopped.")]


def test_stop_between_tool_calls_skips_the_rest(agent, monkeypatch):
    calls = [_call("c1", "ask_user_missing"), _call("c2", "ask_user_missing")]
    monkeypatch.setattr(providers, "stream", _scripted([{"content": "", "tool_calls": calls}]))
    state = {"n": 0}

    def should_stop():  # False at the top of the step, True before the first tool call
        state["n"] += 1
        return state["n"] > 1

    async def never(*_):
        raise AssertionError

    run_core(agent.id, never, should_stop)
    assert [r.kind for r in _rows(agent)] == ["assistant", "notice"]


def test_unknown_tool_is_an_error_result_the_model_sees(agent, monkeypatch):
    monkeypatch.setattr(
        providers,
        "stream",
        _scripted([{"content": "", "tool_calls": [_call("u1", "no_such_tool")]}, {"content": "Sorry."}]),
    )

    async def never(*_):
        raise AssertionError

    run_core(agent.id, never)
    tool_row = next(r for r in _rows(agent) if r.kind == "tool")
    assert tool_row.data["status"] == "error" and "Unknown tool" in tool_row.data["result"]


def test_provider_failure_becomes_an_error_row_not_a_crash(agent, monkeypatch):
    async def broken(*_a, **_k):
        raise providers.ProviderError("no route")
        yield  # pragma: no cover

    monkeypatch.setattr(providers, "stream", broken)

    async def never(*_):
        raise AssertionError

    run_core(agent.id, never)
    rows = _rows(agent)
    assert [r.kind for r in rows] == ["error"] and "no route" in rows[0].content


def test_step_budget_ends_a_runaway_turn(agent, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_steps", 2)
    again = {"content": "", "tool_calls": [_call("x", "no_such_tool")]}
    monkeypatch.setattr(providers, "stream", _scripted([again, again, again]))

    async def never(*_):
        raise AssertionError

    run_core(agent.id, never)
    rows = _rows(agent)
    assert rows[-1].kind == "error" and "Stopped after 2 steps" in rows[-1].content


def test_history_keeps_only_the_newest_tool_results_in_full(agent):
    with Session(engine) as s:
        for i in range(4):
            s.add(
                AgentMessage(
                    session_id=agent.id,
                    kind="assistant",
                    content="",
                    data={"tool_calls": [{"id": f"c{i}", "name": "t", "args": {}}]},
                )
            )
            s.add(
                AgentMessage(
                    session_id=agent.id,
                    kind="tool",
                    content="t",
                    data={"call_id": f"c{i}", "name": "t", "result": f"PAGE{i}", "status": "ok"},
                )
            )
        # a call whose run was interrupted before it produced a result
        s.add(
            AgentMessage(
                session_id=agent.id,
                kind="assistant",
                content="",
                data={"tool_calls": [{"id": "lost", "name": "t", "args": {}}]},
            )
        )
        s.commit()
    from app import wiring

    bus = wiring.build_bus(None, titles=False)
    out = asyncio.run(
        bus.emit(Event("model.request", agent.id, {"messages": build_messages(SqlStore().read(agent.id)), "tools": []}))
    ).event.data["messages"]
    by_id = {m["tool_call_id"]: m["content"] for m in out if m["role"] == "tool"}
    assert by_id["c0"] == "PAGE0" and by_id["c1"] == "PAGE1"  # shorter than any receipt
    assert by_id["c2"] == "PAGE2" and by_id["c3"] == "PAGE3"
    assert by_id["lost"].startswith("Interrupted before this ran.")
    assert out[0]["role"] == "system"


async def _approval_round(agent, approve: bool):
    task = asyncio.create_task(runner._approve(agent.id, "Click Send"))
    for _ in range(100):  # the card is stored before the future is awaited
        await asyncio.sleep(0.01)
        pending = [r for r in _rows(agent) if r.kind == "approval"]
        if pending:
            break
    assert pending and pending[0].data["state"] == "pending"
    assert runner.decide(pending[0].id, approve) is True
    allowed = await task
    return allowed, [r for r in _rows(agent) if r.kind == "approval"][0]


@pytest.mark.parametrize("approve", [True, False])
def test_approval_card_is_stored_pending_then_resolved(agent, approve):
    allowed, card = asyncio.run(_approval_round(agent, approve))
    assert allowed is approve
    assert card.data["state"] == ("approved" if approve else "declined")
    assert runner.decide(card.id, True) is False  # a decided card cannot be decided again


def test_a_new_message_cancels_a_pending_approval(agent):
    async def go():
        task = asyncio.create_task(runner._approve(agent.id, "Send it"))
        await asyncio.sleep(0.05)
        assert runner.decline_pending(agent.id) is True
        return await task

    assert asyncio.run(go()) is False


def test_goal_pauses_at_the_cycle_cap(agent, monkeypatch):
    monkeypatch.setattr(settings, "goal_max_cycles", 1)
    with Session(engine) as s:
        a = s.get(AgentSession, agent.id)
        a.goal, a.goal_state = "demo", "active"
        s.add(a)
        s.commit()
    monkeypatch.setattr(providers, "stream", _scripted([{"content": "Step one."}, {"content": "Step two."}]))
    asyncio.run(runner._run_with_goal(agent.id))
    with Session(engine) as s:
        a = s.get(AgentSession, agent.id)
    assert a.goal_state == "paused" and a.goal_cycles == 1
    assert "Paused after 1 cycles" in _rows(agent)[-1].content


def test_stopping_pauses_an_active_goal(agent):
    with Session(engine) as s:
        a = s.get(AgentSession, agent.id)
        a.goal, a.goal_state = "demo", "active"
        s.add(a)
        s.commit()
    try:
        runner.stop(agent.id)
        with Session(engine) as s:
            assert s.get(AgentSession, agent.id).goal_state == "paused"
    finally:
        runner._stop.discard(agent.id)


def test_a_chat_that_has_to_wait_for_a_free_slot_says_so(agent, monkeypatch):
    async def scenario():
        runner._queue = asyncio.Queue()
        monkeypatch.setattr(runner.settings, "max_parallel_turns", 2)
        monkeypatch.setattr(runner, "_active", {999001, 999002})  # both slots are taken
        runner.submit(agent.id)

    asyncio.run(scenario())
    notes = [r.content for r in _rows(agent) if r.kind == "notice"]
    assert notes == ["2 chats are already running; this one starts as soon as one finishes."]
    runner._queued.discard(agent.id)
    runner.owners.release(agent.id)


def test_the_worker_survives_a_failure_while_finishing_a_chat(agent, monkeypatch):
    async def scenario():
        queue: asyncio.Queue[int] = asyncio.Queue()
        calls = []

        async def run(session_id):
            calls.append(session_id)

        async def broken_finish(session_id, q):
            raise RuntimeError("the chat was deleted mid-turn")

        monkeypatch.setattr(runner, "_run_with_goal", run)
        monkeypatch.setattr(runner, "_finish", broken_finish)
        worker = asyncio.create_task(runner._work(queue))
        queue.put_nowait(1)
        queue.put_nowait(2)
        for _ in range(50):
            await asyncio.sleep(0.01)
            if calls == [1, 2]:
                break
        alive = not worker.done()
        worker.cancel()
        return calls, alive

    calls, alive = asyncio.run(scenario())
    assert calls == [1, 2] and alive  # the second chat ran although finishing the first one failed


def test_a_dead_worker_is_replaced(monkeypatch):
    async def scenario():
        runner._queue = asyncio.Queue()
        dead = asyncio.create_task(asyncio.sleep(0))
        await dead
        runner._workers[:] = [dead]
        sleeps = []
        real_sleep = asyncio.sleep

        async def quick(_):
            sleeps.append(1)
            await real_sleep(0)

        monkeypatch.setattr(runner.asyncio, "sleep", quick)
        watcher = asyncio.create_task(runner._watch())
        for _ in range(20):
            await real_sleep(0)
            if runner._workers[0] is not dead:
                break
        replaced = runner._workers[0] is not dead and not runner._workers[0].done()
        watcher.cancel()
        runner._workers[0].cancel()
        return replaced

    assert asyncio.run(scenario())


def test_a_route_thread_hands_runner_changes_to_the_event_loop(agent):
    """Routes run in a worker thread; the queue and futures belong to the loop. A put from the thread never woke it."""
    import threading

    from app.agent import live_bus

    async def scenario():
        live_bus.bind(asyncio.get_running_loop())
        runner._queue = asyncio.Queue()
        threads: list[int] = []
        real = runner._queue.put_nowait

        def put(item):
            threads.append(threading.get_ident())
            real(item)

        runner._queue.put_nowait = put
        await asyncio.to_thread(runner.submit, agent.id)
        return threads, threading.get_ident()

    try:
        threads, loop_thread = asyncio.run(scenario())
    finally:
        runner._queued.discard(agent.id)
        runner.owners.release(agent.id)
    assert threads == [loop_thread]


def test_stop_with_no_turn_running_does_not_stop_the_next_one(agent):
    """Stop on an idle or waiting chat used to leave a flag that ended the next turn at its first step ("Stopped.")."""
    with Session(engine) as s:
        a = s.get(AgentSession, agent.id)
        a.status = "waiting"
        s.add(a)
        s.commit()
    runner.stop(agent.id)
    with Session(engine) as s:
        status = s.get(AgentSession, agent.id).status
    assert agent.id not in runner._stop and status == "idle"


def test_a_client_that_falls_behind_is_closed_so_it_reconnects():
    from app.agent import live_bus

    async def scenario():
        live_bus.bind(asyncio.get_running_loop())
        q = live_bus.subscribe()
        for i in range(1001):  # one more than the client's queue holds
            live_bus.publish({"n": i})
        items = []
        while not q.empty():
            items.append(q.get_nowait())
        return items, q in live_bus._subs

    items, still_subscribed = asyncio.run(scenario())
    assert items[-1] is live_bus.CLOSED and not still_subscribed


def test_failover_after_hidden_reasoning_and_no_cooldown_for_a_refused_request(monkeypatch):
    """Thinking is not an answer: a provider that thinks then dies fails over. A 400 says nothing about its health."""
    from types import SimpleNamespace

    from app.providers import routing

    async def fake_one(messages, pid, model, tools, temperature, session_id):
        if pid == 101:
            yield "reasoning", "let me think"
            raise providers.ProviderError("first dropped the stream", failover=True)
        yield "delta", "from the second"
        yield "done", {"content": "from the second"}

    monkeypatch.setattr(providers, "_stream_one", fake_one)
    monkeypatch.setattr(providers.routing, "plan", lambda *a, **k: [101, 102])
    monkeypatch.setattr(providers.routing, "record", lambda *a, **k: None)
    monkeypatch.setattr(providers, "resolve", lambda s, pid: SimpleNamespace(id=101, name="first"))
    assert asyncio.run(providers.chat.real([{"role": "user", "content": "hi"}])) == "from the second"
    refused = routing.classify(providers.ProviderError("x returned an error (400). bad schema"))
    too_long = routing.classify(providers.ProviderError("x returned an error (400). maximum context length exceeded"))
    assert (refused, too_long) == ("request", "context")
    assert routing._cooldown_for(refused, False) is None and routing._cooldown_for(too_long, False) is None
