"""The activity journal: everything EDITH changes about herself on her own, in one place, with a way back.

A feature calls record() at the point it writes (a memory saved, a skill written, a pack grown, a lesson retired) and
registers how to reverse its own kind with @undoer. The journal never knows how a memory or a vault file works, and a
failure to record never breaks the action itself: the action is what the owner asked for, the journal is the receipt.
"""

import hashlib
import json
import logging
from collections.abc import Callable
from datetime import UTC

from sqlalchemy import text
from sqlmodel import Session, select

from app.foundation.db import engine
from app.foundation.models import ActivityEntry, now

log = logging.getLogger(__name__)
UNDOERS: dict[str, Callable[[ActivityEntry], str]] = {}
_CHAIN_LOCK = 5353  # one writer at a time extends the chain, or two entries would claim the same predecessor


def digest(row: ActivityEntry, prev: str) -> str:
    """The entry's hash: its own content plus the previous entry's hash. `undone_at` is left out: undoing is allowed."""
    body = {
        "id": row.id, "at": row.at.astimezone(UTC).isoformat() if row.at else "", "kind": row.kind, "action": row.action,
        "subject": row.subject, "title": row.title, "before": row.before, "after": row.after, "reason": row.reason,
        "session_id": row.session_id, "mode_id": row.mode_id, "origin": row.origin, "undo": row.undo,
    }  # fmt: skip
    return hashlib.sha256((prev + json.dumps(body, sort_keys=True, default=str)).encode()).hexdigest()


def verify() -> dict:
    """Walk the chain. {"ok": True, "entries": n} or {"ok": False, "broken_at": id, "why": ...}. Entries written before
    the chain existed (no hash) are skipped until the first chained one."""
    prev, n, started = "", 0, False
    with Session(engine) as s:
        for row in s.exec(select(ActivityEntry).order_by(ActivityEntry.id)).all():
            if not row.hash and not started:
                continue
            started = True
            if row.prev_hash != prev:
                return {"ok": False, "broken_at": row.id, "why": "an entry before it was deleted or changed"}
            if digest(row, prev) != row.hash:
                return {"ok": False, "broken_at": row.id, "why": "this entry was changed after it was written"}
            prev, n = row.hash, n + 1
    return {"ok": True, "entries": n}


def record(kind: str, action: str, title: str, *, subject: str = "", before: str | None = None, after: str | None = None,
           reason: str = "", session=None, origin: str = "agent", undo: dict | None = None) -> int | None:  # fmt: skip
    """`session` is the AgentSession the change came from, when there is one."""
    try:
        with Session(engine) as s:
            row = ActivityEntry(
                kind=kind, action=action, title=title[:300], subject=subject, before=before, after=after, reason=reason[:500],
                session_id=getattr(session, "id", None), mode_id=getattr(session, "mode_id", None), origin=origin, undo=undo or {},
            )  # fmt: skip
            s.exec(text(f"SELECT pg_advisory_xact_lock({_CHAIN_LOCK})"))
            last = s.exec(select(ActivityEntry.hash).order_by(ActivityEntry.id.desc()).limit(1)).first() or ""
            s.add(row)
            s.flush()  # the id is part of what is hashed
            row.prev_hash, row.hash = last, digest(row, last)
            s.add(row)
            s.commit()
            return row.id
    except Exception:
        log.exception("could not record activity: %s %s", kind, action)
        return None


def undoer(kind: str):
    def wrap(fn: Callable[[ActivityEntry], str]) -> Callable[[ActivityEntry], str]:
        UNDOERS[kind] = fn
        return fn

    return wrap


def undo(entry_id: int) -> str:
    """Reverse one entry through the feature that owns its kind. ValueError when it can't be undone."""
    with Session(engine) as s:
        row = s.get(ActivityEntry, entry_id)
        if row is None:
            raise ValueError("No such activity.")
        if row.undone_at:
            raise ValueError("Already undone.")
        fn = UNDOERS.get(row.kind)
        if fn is None or not row.undo:
            raise ValueError("This one can't be undone from here.")
        message = fn(row)
        row.undone_at = now()
        s.add(row)
        s.commit()
    return message


def entries(
    *, kind: str = "", session_id: int | None = None, before_id: int | None = None, limit: int = 50
) -> list[ActivityEntry]:
    q = select(ActivityEntry)
    if kind:
        q = q.where(ActivityEntry.kind == kind)
    if session_id:
        q = q.where(ActivityEntry.session_id == session_id)
    if before_id:
        q = q.where(ActivityEntry.id < before_id)
    with Session(engine) as s:
        return list(s.exec(q.order_by(ActivityEntry.id.desc()).limit(min(limit, 200))).all())
