"""The dashboard's rows: write an AgentMessage, change one, set a chat's status, and tell the live stream about it."""

from datetime import UTC, datetime

from sqlmodel import Session

from app.agent.serialize import announce_message, announce_session
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession


def add(session_id: int, kind: str, content: str = "", data: dict | None = None) -> AgentMessage:
    with Session(engine) as s:
        row = AgentMessage(session_id=session_id, kind=kind, content=content, data=data or {})
        s.add(row)
        agent = s.get(AgentSession, session_id)
        agent.updated_at = datetime.now(UTC)
        s.add(agent)
        s.commit()
        s.refresh(row)
        announce_message(row)
        return row


def update_message(message_id: int, content: str, data: dict) -> None:
    with Session(engine) as s:
        row = s.get(AgentMessage, message_id)
        row.content, row.data = content, data
        s.add(row)
        s.commit()
        s.refresh(row)
        announce_message(row)


def set_status(session_id: int, status: str) -> None:
    with Session(engine) as s:
        agent = s.get(AgentSession, session_id)
        agent.status = status
        s.add(agent)
        s.commit()
        s.refresh(agent)
        announce_session(agent)
