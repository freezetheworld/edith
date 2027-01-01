"""Scheduled prompts: the agent (or the owner) sets a time, and a new chat starts then. The runner calls tick() every few seconds."""

import asyncio
import logging
import re
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlmodel import Session, select

from app.agent.adapters import rows
from app.agent.serialize import announce_session
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession, ScheduledJob

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
TICK_S = 20

log = logging.getLogger("scheduler")


def parse_span(text: str) -> int:
    """'30m', '2h', '1d12h' to seconds."""
    parts = re.findall(r"(\d+)\s*([smhdw])", text.lower())
    if not parts or re.sub(r"(\d+)\s*([smhdw])|\s|in", "", text.lower()):
        raise ValueError(f"Cannot read {text!r} as a time span. Use forms like 30m, 2h, 1d.")
    return sum(int(n) * UNITS[u] for n, u in parts)


def parse_when(text: str, now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    text = text.strip()
    if text.lower().startswith("in ") or re.fullmatch(r"(\d+\s*[smhdw]\s*)+", text.lower()):
        return now + timedelta(seconds=parse_span(text))
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"Cannot read {text!r}. Use 'in 2h' or an ISO time like 2026-11-04T09:00.") from None
    return when if when.tzinfo else when.astimezone()  # naive times are the owner's local time


_HOURS = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")


def parse_hours(text: str) -> tuple[time, time]:
    """'08:55-21:45' (owner's time zone). A window may wrap past midnight: '22:00-06:00'."""
    m = _HOURS.match(text or "")
    if not m or int(m[1]) > 23 or int(m[3]) > 23 or int(m[2]) > 59 or int(m[4]) > 59 or m.group(1, 2) == m.group(3, 4):
        raise ValueError(f"Cannot read {text!r} as active hours. Use HH:MM-HH:MM, e.g. 08:55-21:45.")
    return time(int(m[1]), int(m[2])), time(int(m[3]), int(m[4]))


def in_hours(hours: str, at: datetime) -> bool:
    """Whether `at` falls in the window. No window, or one that cannot be read, means always."""
    if not hours:
        return True
    try:
        start, end = parse_hours(hours)
    except ValueError:
        return True
    local = at.astimezone(ZoneInfo(settings.owner_timezone)).time()
    return start <= local < end if start < end else (local >= start or local < end)


def next_in_hours(job: ScheduledJob, after: datetime) -> datetime:
    """The first repeat of `job` later than `after` that falls inside its hours (or simply the next repeat)."""
    nxt = _aware(job.next_run)
    while nxt <= after:
        nxt += timedelta(seconds=job.every_s)
    for _ in range(5000):  # a 1-minute job across a full day is 1,440 steps; past that the window is unreachable
        if in_hours(job.hours, nxt):
            return nxt
        nxt += timedelta(seconds=job.every_s)
    return nxt


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


async def tick(submit, now: datetime | None = None) -> int:
    """Start every due job. `submit(session_id)` queues the chat's turn. Returns how many started."""
    now = now or datetime.now(UTC)
    started = 0
    with Session(engine) as s:
        for job in s.exec(select(ScheduledJob).where(ScheduledJob.enabled, ScheduledJob.paused)).all():
            if job.paused_until and _aware(job.paused_until) <= now:  # a chat's pause ran out (docs/46)
                job.paused, job.paused_until = False, None
                if job.every_s:
                    job.next_run = next_in_hours(job, now)
                s.add(job)
                s.commit()
                log.info("scheduled job %s resumed: its pause ran out", job.id)
        due = s.exec(
            select(ScheduledJob).where(ScheduledJob.enabled, ~ScheduledJob.paused, ScheduledJob.next_run <= now)
        ).all()
        for job in due:
            if job.every_s and not in_hours(job.hours, now):
                # Outside its hours: move on to the next repeat inside them, without starting a chat. The cleanup job used to
                # wake seven times a night just to say "outside window, skipped" (docs/36).
                job.next_run = next_in_hours(job, now)
                s.add(job)
                s.commit()
                continue
            chat = AgentSession(
                title=f"Scheduled: {job.prompt[:50]}", autonomy=job.autonomy, status="idle", job_id=job.id
            )
            s.add(chat)
            s.commit()
            s.refresh(chat)
            announce_session(chat)
            s.add(
                AgentMessage(
                    session_id=chat.id,
                    kind="notice",
                    content=f"Scheduled run of job {job.id}.",
                    data={"job_id": job.id, "scheduled_for": job.next_run.isoformat(), "fired_at": now.isoformat()},
                )
            )
            s.commit()
            rows.add(chat.id, "user", job.prompt, {"auto": True, "display": job.prompt})
            job.last_run = now
            if job.every_s:
                job.next_run = next_in_hours(job, now)
            else:
                job.enabled = False
            s.add(job)
            s.commit()
            submit(chat.id)
            started += 1
    return started


async def run_forever(submit) -> None:
    while True:
        try:
            await tick(submit)
        except Exception:  # the scheduler must outlive any single bad job, but say what broke
            log.exception("scheduler tick failed")
        await asyncio.sleep(TICK_S)
