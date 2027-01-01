"""The Activity page's endpoints: the timeline, a daily digest, and undo."""

from datetime import timedelta

from fastapi import APIRouter, HTTPException
from sqlmodel import Session, func, select

from app.foundation import journal
from app.foundation.db import engine
from app.foundation.models import ActivityEntry, AgentSession, now

router = APIRouter(prefix="/activity", tags=["activity"])


@router.get("")
def timeline(kind: str = "", session_id: int | None = None, before_id: int | None = None, limit: int = 50) -> dict:
    rows = journal.entries(kind=kind, session_id=session_id, before_id=before_id, limit=limit)
    ids = {r.session_id for r in rows if r.session_id}
    with Session(engine) as s:
        titles = {c.id: c.title for c in s.exec(select(AgentSession).where(AgentSession.id.in_(ids))).all()} if ids else {}
    return {"data": [{**r.model_dump(mode="json"), "chat_title": titles.get(r.session_id), "can_undo": bool(r.undo) and not r.undone_at and r.kind in journal.UNDOERS} for r in rows]}  # fmt: skip


@router.get("/digest")
def digest(hours: int = 24) -> dict:
    """Counts per kind and action over the last `hours`: the one line the chat list shows."""
    since = now() - timedelta(hours=hours)
    with Session(engine) as s:
        rows = s.exec(
            select(ActivityEntry.kind, ActivityEntry.action, func.count())
            .where(ActivityEntry.at >= since)
            .group_by(ActivityEntry.kind, ActivityEntry.action)
        ).all()
    return {"data": [{"kind": k, "action": a, "count": n} for k, a, n in rows]}


@router.post("/{entry_id}/undo")
def undo(entry_id: int) -> dict:
    try:
        return {"data": {"message": journal.undo(entry_id)}}
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/verify")
def verify_chain() -> dict:
    """Is the journal intact? Walks the hash chain (docs/53 Phase 4)."""
    return {"data": journal.verify()}
