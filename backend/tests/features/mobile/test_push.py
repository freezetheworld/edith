"""False "done" pushes (docs/47): an idle event with no fresh work behind it is not a finish."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlmodel import Session

from app.features.mobile.push import Watcher
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession


def _chat(reply_age_s: float) -> int:
    with Session(engine) as s:
        chat = AgentSession(title="push chat", profile="assistant", status="idle")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        at = datetime.now(UTC) - timedelta(seconds=reply_age_s)
        s.add(AgentMessage(session_id=chat.id, kind="assistant", content="All done.", created_at=at))
        s.commit()
        return int(chat.id)


def _event(chat_id: int, status: str) -> dict:
    return {"type": "session", "session": {"id": chat_id, "status": status, "title": "push chat"}}


def test_only_a_fresh_finish_pushes_and_only_once():
    async def run():
        watcher = Watcher()
        # A stale memory: "running" was seen hours ago and the real idle event was missed. A rename now is not a finish.
        old = _chat(reply_age_s=3 * 3600)
        await watcher.notification(_event(old, "running"))
        assert await watcher.notification(_event(old, "idle")) is None
        # A chat that asked a question long ago and is dismissed now: waiting -> idle with nothing new.
        asked = _chat(reply_age_s=2 * 3600)
        await watcher.notification(_event(asked, "waiting"))
        assert await watcher.notification(_event(asked, "idle")) is None
        # A real finish pushes once; a second idle event for the same reply does not push it again.
        fresh = _chat(reply_age_s=5)
        await watcher.notification(_event(fresh, "running"))
        note = await watcher.notification(_event(fresh, "idle"))
        assert note is not None and note[1] == "All done."
        await watcher.notification(_event(fresh, "running"))
        assert await watcher.notification(_event(fresh, "idle")) is None

    asyncio.run(run())
