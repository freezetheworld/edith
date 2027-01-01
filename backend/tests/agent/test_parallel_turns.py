"""Chats run side by side; the ones that need the browser take turns."""

import asyncio
import time
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from app.agent import runner
from app.agent.adapters.tools_registry import LEASE, RegistryTools
from app.agent.registry import PROFILES, tool
from app.agent.types import ToolResult
from app.core.memory_store import MemoryStore
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession
from app.providers import client as providers


@pytest.fixture
def chats():
    made: list[int] = []

    def make(n=1):
        ids = []
        with Session(engine) as s:
            for i in range(n):
                a = AgentSession(title=f"par {i}", autonomy="yolo")
                s.add(a)
                s.commit()
                s.refresh(a)
                s.add(AgentMessage(session_id=a.id, kind="user", content=f"task {i}"))
                s.commit()
                ids.append(a.id)
        made.extend(ids)
        return ids

    yield make
    LEASE.owner = None
    with Session(engine) as s:
        for i in made:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == i)).all():
                s.delete(m)
            for e in s.exec(select(AgentEvent).where(AgentEvent.session_id == i)).all():
                s.delete(e)
        s.flush()
        for i in made:
            if a := s.get(AgentSession, i):
                s.delete(a)
        s.commit()


def test_slow_chats_run_at_the_same_time_not_one_after_another(chats, monkeypatch):
    ids = chats(3)

    async def slow(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None):
        await asyncio.sleep(0.6)  # a dead-slow provider
        yield "done", {"content": f"done {session_id}"}

    monkeypatch.setattr(providers, "stream", slow)
    monkeypatch.setattr(settings, "max_parallel_turns", 3)

    async def scenario():
        runner._queue = asyncio.Queue()
        runner._workers[:] = [asyncio.create_task(runner._work(runner._queue)) for _ in range(3)]
        t0 = time.monotonic()
        for i in ids:
            runner.submit(i)
        for _ in range(100):
            await asyncio.sleep(0.05)
            if not runner._queued:
                break
        took = time.monotonic() - t0
        for w in runner._workers:
            w.cancel()
        return took

    took = asyncio.run(scenario())
    assert took < 1.4, f"three 0.6 s chats took {took:.1f}s: they ran one after another"
    with Session(engine) as s:
        for i in ids:
            last = s.exec(
                select(AgentMessage).where(AgentMessage.session_id == i, AgentMessage.kind == "assistant")
            ).first()
            assert last and last.content == f"done {i}"


def test_one_chat_never_runs_twice_at_once(chats, monkeypatch):
    (cid,) = chats(1)
    running, peak = 0, 0

    async def probe(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.3)
        running -= 1
        yield "done", {"content": "ok"}

    monkeypatch.setattr(providers, "stream", probe)

    async def scenario():
        runner._queue = asyncio.Queue()
        runner._workers[:] = [asyncio.create_task(runner._work(runner._queue)) for _ in range(3)]
        runner.submit(cid)
        await asyncio.sleep(0.05)
        runner.submit(cid)  # a second message lands while the first turn runs: it must wait its turn, not run alongside
        for _ in range(100):
            await asyncio.sleep(0.05)
            if not runner._queued:
                break
        for w in runner._workers:
            w.cancel()

    asyncio.run(scenario())
    assert peak == 1


def test_the_browser_lease_is_held_by_one_chat_until_its_turn_ends():
    async def scenario():
        LEASE.owner = None
        assert await LEASE.acquire(1, 1) and await LEASE.acquire(1, 1)  # the owner may keep using it
        assert not await LEASE.acquire(2, 0.3)  # another chat waits, then gives up
        waiter = asyncio.create_task(LEASE.acquire(2, 3))
        await asyncio.sleep(0.1)
        LEASE.release(2)  # not the owner: no effect
        assert LEASE.owner == 1
        LEASE.release(1)
        assert await waiter and LEASE.owner == 2
        LEASE.release(2)

    asyncio.run(scenario())
    assert LEASE.owner is None


def test_a_browser_tool_in_a_busy_browser_says_so_instead_of_touching_it(monkeypatch):
    touched = []

    @tool("browser_leasetest", "x")
    async def leased(args, ctx):
        touched.append(ctx.session.id)
        return ToolResult(text="clicked")

    monkeypatch.setattr(settings, "browser_wait_s", 0.3)
    agent = SimpleNamespace(id=1, profile="assistant", autonomy="yolo")
    PROFILES["assistant"].tools.append("browser_leasetest")
    try:
        tools = RegistryTools(agent, MemoryStore())

        async def scenario():
            LEASE.owner = 777  # another chat has the browser
            busy = await tools.call("browser_leasetest", {}, SimpleNamespace(session=1))
            LEASE.owner = None
            free = await tools.call("browser_leasetest", {}, SimpleNamespace(session=1))
            return busy, free

        busy, free = asyncio.run(scenario())
    finally:
        PROFILES["assistant"].tools.remove("browser_leasetest")
        LEASE.owner = None
    assert not busy.ok and busy.summary == "Browser busy" and "another chat" in busy.text
    assert free.ok and touched == [1]  # only the free call reached the browser


def test_a_finished_turn_hands_the_browser_back(chats, monkeypatch):
    (cid,) = chats(1)

    async def quick(messages, **_):
        yield "done", {"content": "ok"}

    monkeypatch.setattr(providers, "stream", quick)

    async def scenario():
        LEASE.owner = cid  # this chat used the browser during its turn
        await runner._run_one(cid)
        return LEASE.owner

    assert asyncio.run(scenario()) is None


def test_a_crew_member_shares_its_parents_browser_lease(monkeypatch):
    """A member runs inside its parent's turn: it must not wait behind its own parent, nor keep the browser after."""

    @tool("browser_crewlease", "x")
    async def leased(args, ctx):
        return ToolResult(text="clicked")

    monkeypatch.setattr(settings, "browser_wait_s", 0.3)
    child = SimpleNamespace(id=2, profile="assistant", autonomy="yolo", parent_id=1)
    PROFILES["assistant"].tools.append("browser_crewlease")
    try:
        LEASE.owner = 1  # the parent's turn already holds the browser
        res = asyncio.run(RegistryTools(child, MemoryStore()).call("browser_crewlease", {}, SimpleNamespace(session=2)))
        owner = LEASE.owner
    finally:
        PROFILES["assistant"].tools.remove("browser_crewlease")
        LEASE.owner = None
    assert res.ok and owner == 1  # it used the parent's lease, never took one of its own
