"""The scheduler's behaviour: dependencies, failure, the concurrency cap and recovery, with a fake run_child."""

import asyncio

import pytest
from sqlmodel import Session, select

from app.features.crew import agents, children
from app.features.orchestra import router, scheduler, spawn
from app.features.orchestra import tickets as ticketlib
from app.features.orchestra.models import AgentTask, Mission, Ticket
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentSession


@pytest.fixture
def mission():
    spawn.ensure_lead()
    agents.sync()
    with Session(engine) as s:
        chat = AgentSession(title="scheduler lead", profile="claude-lead", autonomy="ask")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        row = Mission(session_id=chat.id, title="scheduler")
        s.add(row)
        s.commit()
        s.refresh(row)
        s.expunge(row)
    return row


def _task_for(cid: int) -> AgentTask | None:
    with Session(engine) as s:
        return s.exec(select(AgentTask).where(AgentTask.session_id == cid)).first()


async def _both(ids: list[int]) -> dict[int, AgentTask]:
    for _ in range(60):
        await scheduler.wait_for(ids, max_s=5)
        found = {t.id: t for t in (scheduler._load_task(i) for i in ids) if t}
        if all(t.status in scheduler.FINAL for t in found.values()):
            return found
    raise AssertionError(f"tasks did not finish: {[(i, scheduler._load_task(i).status) for i in ids]}")


def test_a_dependency_runs_first_and_a_failure_fails_the_dependent(mission, monkeypatch):
    order: list[int] = []

    async def fake(cid, who, profile):
        task = _task_for(cid)
        order.append(task.id)
        await asyncio.sleep(0.02)
        if task.title == "breaks":
            raise RuntimeError("the agent crashed")
        return f"answer for t{task.id}"

    monkeypatch.setattr(children, "run_child", fake)

    async def scenario():
        try:
            a = await scheduler.spawn(mission.id, {"goal": "first", "title": "first", "agent": "argonaut", "isolation": "shared"})
            b = await scheduler.spawn(
                mission.id,
                {"goal": "second", "title": "second", "agent": "argonaut", "isolation": "shared", "depends_on": [a.id]},
            )
            found = await _both([a.id, b.id])
            assert [found[a.id].status, found[b.id].status] == ["done", "done"]
            assert order[:2] == [a.id, b.id]
            assert "answer for t" in found[a.id].result["answer"]

            bad = await scheduler.spawn(mission.id, {"goal": "bad", "title": "breaks", "agent": "argonaut", "isolation": "shared"})
            after = await scheduler.spawn(
                mission.id,
                {"goal": "after", "title": "after", "agent": "argonaut", "isolation": "shared", "depends_on": [bad.id]},
            )
            found = await _both([bad.id, after.id])
            assert found[bad.id].status == "failed" and found[after.id].status == "failed"
            assert f"Dependency t{bad.id} failed." in found[after.id].result["notes"]
            assert after.id not in order
        finally:
            scheduler.shutdown()

    asyncio.run(scenario())


def test_the_semaphore_caps_how_many_agents_run_at_once(mission, monkeypatch):
    monkeypatch.setattr(settings, "orchestra_max_running", 1)
    active = 0
    peak = 0

    async def fake(cid, who, profile):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.05)
        active -= 1
        return "done"

    monkeypatch.setattr(children, "run_child", fake)

    async def scenario():
        try:
            first = await scheduler.spawn(mission.id, {"goal": "one", "agent": "argonaut", "isolation": "shared"})
            second = await scheduler.spawn(mission.id, {"goal": "two", "agent": "argonaut", "isolation": "shared"})
            await _both([first.id, second.id])
            assert peak == 1
        finally:
            scheduler.shutdown()

    asyncio.run(scenario())


def test_startup_recovery_marks_active_tasks_interrupted(mission):
    with Session(engine) as s:
        task = AgentTask(mission_id=mission.id, agent="argonaut", title="was running", status="running")
        s.add(task)
        s.commit()
        s.refresh(task)
        task_id = task.id

    asyncio.run(scheduler.recover())
    recovered = scheduler._load_task(task_id)
    assert recovered.status == "interrupted" and recovered.finished_at is not None


def test_startup_recovery_leaves_a_task_whose_drive_is_alive(mission, monkeypatch):
    release = asyncio.Event()

    async def fake(cid, who, profile):
        await release.wait()
        return "done after the check"

    monkeypatch.setattr(children, "run_child", fake)
    monkeypatch.setattr(scheduler, "WAIT_DRIVES_S", 0.05)  # do not wait the whole 10 s for this test's live drive

    async def scenario():
        try:
            task = await scheduler.spawn(
                mission.id, {"goal": "keep running", "agent": "argonaut", "isolation": "shared"}
            )
            for _ in range(100):
                if scheduler._load_task(task.id).status == "running":
                    break
                await asyncio.sleep(0.01)
            assert scheduler._load_task(task.id).status == "running"

            await scheduler.recover()  # the drive is alive in this process: its task must not be touched
            assert scheduler._load_task(task.id).status == "running"

            release.set()
            found = await _both([task.id])
            assert found[task.id].status == "done"
        finally:
            scheduler.shutdown()

    asyncio.run(scenario())


def test_the_memory_gate_keeps_the_owners_floor_and_never_blocks_the_only_agent(monkeypatch):
    monkeypatch.setattr(settings, "orchestra_min_free_mb", 2048)
    monkeypatch.setattr(settings, "orchestra_agent_mb", 768)
    assert scheduler.has_room(100, running=0, recent=0)  # nothing runs: work never waits forever
    assert scheduler.has_room(3000, running=3, recent=0)
    assert not scheduler.has_room(2700, running=3, recent=0)  # would dip into the owner's 2 GB
    assert not scheduler.has_room(3000, running=3, recent=1)  # one just started and is still growing


# --- The lead reconciler (docs/33): a dormant lead with work left is re-woken; the thrash guard stops it looping. ---
def _t(key: str, state: str, tid: int, deps: list[int] | None = None) -> Ticket:
    return Ticket(id=tid, mission_id=1, key=key, state=state, depends_on=deps or [])


def test_actionable_for_lead_tracks_the_linchpin_freeze():
    tickets = [_t("EM-3", "in_review", 3), _t("EM-5", "backlog", 5, [3]), _t("EM-1", "done", 1)]
    assert ticketlib.actionable_for_lead(tickets) == ["EM-3:in_review"]  # only the linchpin needs the lead
    tickets[0].state = "done"
    assert ticketlib.actionable_for_lead(tickets) == ["EM-5:backlog-ready"]  # now the promotion the lead must make
    tickets[1].state = "done"
    assert ticketlib.actionable_for_lead(tickets) == []  # nothing left: leave the lead asleep
    assert ticketlib.actionable_for_lead([_t("EM-9", "approved", 9)]) == ["EM-9:approved"]  # a merge still needs the lead


@pytest.fixture
def frozen_mission(monkeypatch):
    spawn.ensure_lead()
    with Session(engine) as s:
        chat = AgentSession(title="reconcile lead", profile="claude-lead", autonomy="yolo")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        mission = Mission(session_id=chat.id, title="reconcile", status="active", origin="page", nodes=["claude"])
        s.add(mission)
        s.commit()
        s.refresh(mission)
        s.add(Ticket(mission_id=mission.id, key="RC-1", state="in_review"))
        s.commit()
        mid = mission.id
    monkeypatch.setattr(router.claude, "is_running", lambda _root: False)
    monkeypatch.setattr(router.claude, "lock", lambda _root: asyncio.Lock())
    monkeypatch.setattr(router.scheduler, "unread_notes", lambda _mid: [])
    router._reconcile_state.clear()
    return mid


def test_reconciler_wakes_once_then_backs_off_then_wakes_on_change(frozen_mission, monkeypatch):
    mid = frozen_mission
    woke: list[int] = []
    monkeypatch.setattr(router, "_launch_lead", lambda mission, chat, prompt: woke.append(mission.id))
    monkeypatch.setattr(settings, "orchestra_reconcile_cooldown_s", 10_000)
    monkeypatch.setattr(settings, "orchestra_reconcile_max_retries", 3)

    router._reconcile_once()
    assert woke == [mid]  # a dormant lead with work left is re-woken
    router._reconcile_once()
    assert woke == [mid]  # same board, cooldown closed: not woken again (no thrash on the owner's usage)

    with Session(engine) as s:
        t = s.exec(select(Ticket).where(Ticket.key == "RC-1")).one()
        t.state = "approved"
        s.add(t)
        s.commit()
    router._reconcile_once()
    assert woke == [mid, mid]  # the board changed: woken again

    with Session(engine) as s:
        t = s.exec(select(Ticket).where(Ticket.key == "RC-1")).one()
        t.state = "done"
        s.add(t)
        s.commit()
    router._reconcile_once()
    assert woke == [mid, mid]  # nothing actionable: left asleep
    assert mid not in router._reconcile_state


def test_the_owners_stop_holds_across_a_restart_until_the_owner_speaks(monkeypatch):
    """Mission 1 was stopped by the owner on 15 Nov and re-woken after every restart (docs/33, docs/47)."""
    with Session(engine) as s:
        chat = AgentSession(title="held lead", profile="claude-lead", status="idle")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        mission = Mission(session_id=chat.id, title="held", status="active", origin="page", nodes=["claude"])
        s.add(mission)
        s.commit()
        s.refresh(mission)
        s.add(Ticket(mission_id=mission.id, key="HOLD-1", state="changes_requested"))
        s.commit()
        mid = mission.id
    monkeypatch.setattr(router.claude, "is_running", lambda _root: False)
    monkeypatch.setattr(router.claude, "lock", lambda _root: asyncio.Lock())
    monkeypatch.setattr(router.scheduler, "unread_notes", lambda _mid: [])
    monkeypatch.setattr(router.scheduler, "take_notes", lambda _mid: [])
    woke: list[int] = []
    monkeypatch.setattr(router, "_launch_lead", lambda mission, chat, prompt: woke.append(mission.id))

    async def stopped(_root):
        return False

    monkeypatch.setattr(router.claude, "stop", stopped)
    with Session(engine) as s:
        asyncio.run(router.stop_mission(mid, tasks=False, session=s))
    router._reconcile_state.clear()  # a restart: the thrash guard starts fresh
    router._reconcile_once()
    assert woke == []  # held: the owner's Stop is not undone by a restart

    request = type("R", (), {"headers": {}, "client": None})()
    monkeypatch.setattr(router, "message_source", lambda _r: "page")
    with Session(engine) as s:
        asyncio.run(router.say(mid, router.SayBody(prompt="carry on"), request, session=s))
    assert woke == [mid]  # the owner spoke: the lead runs
    with Session(engine) as s:
        assert not s.get(Mission, mid).held
