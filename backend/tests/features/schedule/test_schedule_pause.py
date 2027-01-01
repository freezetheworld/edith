"""A chat's pause of a scheduled job ends by itself; the owner's does not (docs/46: job 4 sat paused for two days)."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlmodel import Session

from app.agent import scheduler
from app.features.schedule import router as schedule_router
from app.features.schedule import tools as schedule_tools
from app.foundation.db import engine
from app.foundation.models import ScheduledJob


def _job() -> int:
    with Session(engine) as s:
        job = ScheduledJob(prompt="cleanup", next_run=datetime.now(UTC) + timedelta(days=1), every_s=5400)
        s.add(job)
        s.commit()
        return int(job.id)


def _paused(job_id: int) -> bool:
    with Session(engine) as s:
        return s.get(ScheduledJob, job_id).paused


def test_a_chats_pause_runs_out_and_the_owners_does_not():
    by_chat, by_owner = _job(), _job()
    ctx = SimpleNamespace(session=None)
    assert asyncio.run(schedule_tools.schedule_pause({"id": by_chat, "hours": 2}, ctx)).ok
    schedule_router.pause(by_owner)
    started = []
    asyncio.run(scheduler.tick(started.append, now=datetime.now(UTC) + timedelta(hours=1)))
    assert _paused(by_chat) and _paused(by_owner)  # an hour in: both still paused
    asyncio.run(scheduler.tick(started.append, now=datetime.now(UTC) + timedelta(hours=3)))
    assert not _paused(by_chat) and _paused(by_owner)  # the chat's pause ran out; the owner's holds
    assert started == []  # resuming skips the missed runs; nothing fires at once
