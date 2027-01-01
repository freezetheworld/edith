"""session_search, delegate and schedule."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import Session, col, select

from app.agent import scheduler
from app.features.crew import delegate as delegate_tool
from app.features.memory import recall
from app.features.schedule import tools as schedule_tools
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession, ScheduledJob
from app.providers import client as providers


def ctx(sid):
    return SimpleNamespace(session=SimpleNamespace(id=sid))


@pytest.fixture
def chats():
    made: list[int] = []

    def make(title="chat", autonomy="ask", **kw):
        with Session(engine) as s:
            a = AgentSession(title=title, autonomy=autonomy, **kw)
            s.add(a)
            s.commit()
            s.refresh(a)
            made.append(a.id)
            return a.id

    yield make
    with Session(engine) as s:
        extra = s.exec(
            select(AgentSession).where(
                (AgentSession.profile == "worker")
                | col(AgentSession.profile).startswith("agent-")
                | col(AgentSession.title).startswith("Scheduled:")
            )
        ).all()
        ids = made + [a.id for a in extra]
        for i in ids:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == i)).all():
                s.delete(m)
            for e in s.exec(select(AgentEvent).where(AgentEvent.session_id == i)).all():
                s.delete(e)
        s.flush()
        for i in ids:
            if a := s.get(AgentSession, i):
                s.delete(a)
        for j in s.exec(select(ScheduledJob)).all():
            s.delete(j)
        s.commit()


def say(sid, kind, text):
    with Session(engine) as s:
        s.add(AgentMessage(session_id=sid, kind=kind, content=text))
        s.commit()


def test_session_search_finds_earlier_chats_but_not_the_current_one(chats):
    old, now = chats("Pasta night"), chats("Today")
    say(old, "user", "What is a good carbonara recipe with guanciale?")
    say(old, "assistant", "Use guanciale, pecorino and egg yolks.")
    say(now, "user", "carbonara again")
    r = asyncio.run(recall.session_search({"query": "carbonara guanciale"}, ctx(now)))
    assert (
        "Pasta night" in r.text
        and "guanciale" in r.text
        and "Today" not in r.text
        and r.summary == "1 past message(s) match"
    )
    assert "Nothing found" in asyncio.run(recall.session_search({"query": "carbonara zebra"}, ctx(now))).text
    assert not asyncio.run(recall.session_search({"query": "  "}, ctx(now))).ok


def test_snippets_center_on_the_match():
    text = "x" * 300 + " needle " + "y" * 300
    s = recall.snippet(text, ["needle"])
    assert "needle" in s and s.startswith("…") and s.endswith("…") and len(s) < 200


def test_delegate_runs_workers_in_parallel_chats_and_returns_their_answers(chats, monkeypatch):
    parent = chats("Boss", autonomy="ask")
    seen = []

    async def fake(messages, provider_id=None, model="", tools=None, temperature=0.2, session_id=None):
        task = [m for m in messages if m["role"] == "user"][-1]["content"]
        seen.append((session_id, {t["function"]["name"] for t in tools or []}))
        yield "delta", f"answer to {task}"
        yield "done", {"content": f"answer to {task}"}

    monkeypatch.setattr(providers, "stream", fake)
    r = asyncio.run(delegate_tool.delegate({"tasks": ["research cats", {"task": "research dogs"}, "  "]}, ctx(parent)))
    assert r.summary == "2 agent(s) finished"
    assert "answer to research cats" in r.text and "answer to research dogs" in r.text
    with Session(engine) as s:
        kids = s.exec(select(AgentSession).where(AgentSession.profile == "worker")).all()
    assert {k.profile for k in kids} == {"worker"} and {k.autonomy for k in kids} == {
        "read_only"
    }  # parent was in ask mode
    assert all(
        "delegate" not in tools and "web_search" in tools for _, tools in seen
    )  # workers cannot delegate further
    assert all(k.status == "idle" for k in kids)


def test_workers_may_act_only_when_the_owner_chose_yolo(chats, monkeypatch):
    parent = chats("Boss", autonomy="yolo")

    async def fake(messages, **_):
        yield "done", {"content": "ok"}

    monkeypatch.setattr(providers, "stream", fake)
    asyncio.run(delegate_tool.delegate({"tasks": ["x"]}, ctx(parent)))
    with Session(engine) as s:
        kid = s.exec(select(AgentSession).where(AgentSession.profile == "worker")).one()
    assert kid.autonomy == "yolo"
    assert not asyncio.run(delegate_tool.delegate({"tasks": []}, ctx(parent))).ok


def test_time_spans_and_moments():
    assert scheduler.parse_span("30m") == 1800 and scheduler.parse_span("1d12h") == 129600
    for bad in ("soon", "5 parsecs", ""):
        with pytest.raises(ValueError):
            scheduler.parse_span(bad)
    now = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
    assert scheduler.parse_when("in 2h", now) == now + timedelta(hours=2)
    assert scheduler.parse_when("90m", now) == now + timedelta(minutes=90)
    assert scheduler.parse_when("2026-11-04T09:00:00+00:00", now) == datetime(2026, 11, 4, 9, tzinfo=UTC)
    assert scheduler.parse_when("2026-11-04T09:00").tzinfo is not None
    with pytest.raises(ValueError):
        scheduler.parse_when("tomorrow-ish", now)


def test_schedule_tools_add_list_and_remove(chats):
    sid = chats("Planner", autonomy="ask")
    r = asyncio.run(schedule_tools.schedule_add({"prompt": "Check the news", "when": "in 1h", "every": "1d"}, ctx(sid)))
    assert r.ok and "every 1d" in r.text and "(yolo)" in r.text  # the owner's rule: scheduled runs are always YOLO
    assert not asyncio.run(schedule_tools.schedule_add({"prompt": "x", "when": "in 1h", "every": "10s"}, ctx(sid))).ok
    assert not asyncio.run(schedule_tools.schedule_add({"prompt": "x", "when": "whenever"}, ctx(sid))).ok
    listed = asyncio.run(schedule_tools.schedule_list({}, ctx(sid))).text
    assert "Check the news" in listed and "every 86400s" in listed
    with Session(engine) as s:
        jid = s.exec(select(ScheduledJob).where(ScheduledJob.prompt == "Check the news")).one().id
    assert asyncio.run(schedule_tools.schedule_remove({"id": jid}, ctx(sid))).ok
    assert not asyncio.run(schedule_tools.schedule_remove({"id": jid}, ctx(sid))).ok


def test_tick_starts_due_jobs_once_and_repeats_move_forward(chats):
    now = datetime.now(UTC)
    with Session(engine) as s:
        s.add(ScheduledJob(prompt="one-shot", next_run=now - timedelta(minutes=1)))
        s.add(ScheduledJob(prompt="daily", next_run=now - timedelta(days=3), every_s=86400))
        s.add(ScheduledJob(prompt="later", next_run=now + timedelta(hours=1)))
        s.commit()
    started: list[int] = []
    assert asyncio.run(scheduler.tick(started.append, now)) == 2 and len(started) == 2
    assert asyncio.run(scheduler.tick(started.append, now)) == 0  # nothing runs twice
    with Session(engine) as s:
        jobs = {j.prompt: j for j in s.exec(select(ScheduledJob)).all()}
        assert jobs["one-shot"].enabled is False and jobs["daily"].enabled and jobs["daily"].next_run > now
        assert jobs["daily"].next_run <= now + timedelta(days=1)  # missed days are skipped, not replayed
        assert jobs["later"].enabled and jobs["later"].last_run is None
        chat = s.get(AgentSession, started[0])
        assert chat.title.startswith("Scheduled:") and chat.autonomy == "yolo" and chat.job_id is not None
        msgs = s.exec(select(AgentMessage).where(AgentMessage.session_id == chat.id, AgentMessage.kind == "user")).all()
        assert len(msgs) == 1 and msgs[0].data["auto"]


def test_a_repeating_job_from_another_chat_is_paused_not_cancelled(chats):
    """A chat cancelled another chat's repeating job to have the browser to itself."""
    owner_chat, other = chats("Planner"), chats("Later chat")
    asyncio.run(schedule_tools.schedule_add({"prompt": "cleanup", "when": "in 1h", "every": "90m"}, ctx(owner_chat)))
    with Session(engine) as s:
        jid = s.exec(select(ScheduledJob).where(ScheduledJob.prompt == "cleanup")).one().id
    assert not asyncio.run(schedule_tools.schedule_remove({"id": jid}, ctx(other))).ok
    assert asyncio.run(schedule_tools.schedule_pause({"id": jid}, ctx(other))).ok
    assert asyncio.run(schedule_tools.schedule_resume({"id": jid}, ctx(other))).ok
    assert asyncio.run(schedule_tools.schedule_remove({"id": jid, "owner_asked": True}, ctx(other))).ok


def test_outside_its_hours_a_repeating_job_starts_no_chat(chats, monkeypatch):
    """The cleanup job woke seven times a night only to log "outside window, skipped"."""
    monkeypatch.setattr(scheduler.settings, "owner_timezone", "UTC")
    night = datetime(2026, 11, 17, 2, 5, tzinfo=UTC)
    with Session(engine) as s:
        s.add(ScheduledJob(prompt="day only", next_run=night - timedelta(minutes=1), every_s=5400, hours="08:55-21:45"))
        s.commit()
    started: list[int] = []
    assert asyncio.run(scheduler.tick(started.append, night)) == 0 and not started
    with Session(engine) as s:
        job = s.exec(select(ScheduledJob).where(ScheduledJob.prompt == "day only")).one()
        assert job.next_run.astimezone(UTC).time() >= datetime(2026, 1, 1, 8, 55).time()  # moved on to the morning
