"""docs/53 Phase 4: one call stops everything, and undoing it brings back only what it paused."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.foundation.db import engine
from app.foundation.models import ScheduledJob
from app.main import app


def test_stop_all_pauses_every_job_and_resume_all_leaves_the_owners_own_pause_alone():
    later = datetime.now(UTC) + timedelta(days=1)
    with Session(engine) as s:
        running, owners = ScheduledJob(prompt="a", next_run=later), ScheduledJob(prompt="b", next_run=later, paused=True)
        s.add(running)
        s.add(owners)
        s.commit()
        ids = running.id, owners.id
    with TestClient(app) as client:
        stopped = client.post("/api/v1/agent/stop-all").json()["data"]
        assert ids[0] in stopped["paused_jobs"] and ids[1] not in stopped["paused_jobs"]
        with Session(engine) as s:
            assert s.get(ScheduledJob, ids[0]).paused
        resumed = client.post("/api/v1/agent/resume-all").json()["data"]
        assert ids[0] in resumed["resumed_jobs"]
    with Session(engine) as s:
        assert not s.get(ScheduledJob, ids[0]).paused and s.get(ScheduledJob, ids[1]).paused
        for job_id in ids:
            s.get(ScheduledJob, job_id).enabled = False
        s.commit()
