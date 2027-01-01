"""A chat past its billable ceiling is sealed: readable with its handoff, but no new messages."""

import pytest
from sqlmodel import Session, select

from app.agent import runner
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession


@pytest.fixture
def sid():
    with Session(engine) as s:
        chat = AgentSession(title="seal test", autonomy="yolo")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        i = chat.id
    yield i
    with Session(engine) as s:
        for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == i)).all():
            s.delete(m)
        s.delete(s.get(AgentSession, i))
        s.commit()


def test_a_chat_past_the_ceiling_is_sealed_and_refuses_new_messages(monkeypatch, sid):
    from app.providers import client as providers

    monkeypatch.setattr(settings, "chat_token_ceiling", 100)
    monkeypatch.setattr(providers, "tokens_used", lambda s: 150)
    assert runner.seal_if_full(sid) is True
    with Session(engine) as s:
        assert s.get(AgentSession, sid).sealed is True
        notes = [m for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == sid)).all()]
        assert any(m.content.startswith("This chat reached its token ceiling") for m in notes)

    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        assert client.post(f"/api/v1/agent/sessions/{sid}/messages", json={"text": "hi"}).status_code == 409
