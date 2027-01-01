"""The browser model is used even when the provider defaulting to it is resting (docs/37: chat 127 stayed on flash)."""

import time

from sqlmodel import Session, select

from app.agent import runner
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession, Provider
from app.providers import client as providers


def test_a_browser_chat_finds_the_browser_model_on_another_provider(monkeypatch):
    with Session(engine) as s:
        resting = Provider(name="lead-resting", base_url="https://a.example/v1", default_model=settings.browser_model)
        other = Provider(name="lead-other", base_url="https://b.example/v1", default_model="some-flash")
        chat = AgentSession(title="browser chat", profile="assistant")
        s.add_all([resting, other, chat])
        s.commit()
        for row in (resting, other, chat):
            s.refresh(row)
        s.add(AgentMessage(session_id=chat.id, kind="tool", content="", data={"name": "browser_open"}))
        s.commit()
        s.refresh(chat)
        other_id = other.id
        s.expunge(chat)
    monkeypatch.setattr(providers, "_usable", lambda p: p.name == "lead-other")  # every other provider is resting
    monkeypatch.setitem(
        providers._models_cache,
        (other_id, "https://b.example/v1"),
        (time.monotonic(), {"models": [settings.browser_model]}),
    )
    try:
        assert runner._browser_lead(chat) == (other_id, settings.browser_model)
    finally:  # leave no chat, tool row or provider behind: other tests count them
        with Session(engine) as s:
            for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == chat.id)).all():
                s.delete(m)
            s.delete(s.get(AgentSession, chat.id))
            for p in s.exec(select(Provider).where(Provider.name.in_(("lead-resting", "lead-other")))).all():
                s.delete(p)
            s.commit()
