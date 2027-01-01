"""The Terminals panel's history: every command a chat ran, with what is known of each so far (live ones come over the event stream)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from app.features.terminals import recorder
from app.foundation.db import get_session
from app.foundation.models import AgentSession

router = APIRouter(prefix="/agent/sessions/{session_id}/terminals", tags=["terminals"])


@router.get("")
def get_terminals(session_id: int, session: Session = Depends(get_session)) -> dict:
    if session.get(AgentSession, session_id) is None:
        raise HTTPException(404, "No such chat.")
    return {"data": {"runs": recorder.read([session_id])}}
