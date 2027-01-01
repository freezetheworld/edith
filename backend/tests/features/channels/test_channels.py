"""The WhatsApp channel's safety rules and its formatter (docs/53 §6).

Two safety rules get tests — an unknown sender never creates a chat or reaches `send_message`, and a webhook with a
wrong secret is refused — plus one formatter test for the table/split path. Nothing else, per the doc.
"""

import asyncio
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlmodel import Session, select

from app.features.channels import format as wa_format
from app.features.channels import inbound
from app.features.channels import router as channels_router
from app.features.channels.models import Channel, ChannelSender, ChannelThread
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession
from app.providers import client as providers_client


def _channel(number: str | None = None, label: str = "Ada", secret: str | None = None) -> int:
    with Session(engine) as session:
        channel = Channel(
            kind="whatsapp",
            instance="edith",
            status="open",
            linked_at=datetime.now(UTC),
            hook_secret_enc=providers_client.encrypt(secret) if secret else "",
        )
        session.add(channel)
        session.commit()
        session.refresh(channel)
        channel_id = int(channel.id)
        if number:
            session.add(ChannelSender(channel_id=channel_id, address=inbound.normalize_number(number), label=label))
            session.commit()
        return channel_id


def _wipe(channel_id: int | None) -> None:
    with Session(engine) as session:
        if channel_id is not None:
            for thread in session.exec(select(ChannelThread).where(ChannelThread.channel_id == channel_id)).all():
                for row in session.exec(select(AgentMessage).where(AgentMessage.session_id == thread.session_id)).all():
                    session.delete(row)
                if thread.session_id is not None:
                    session.delete(session.get(AgentSession, thread.session_id))
                session.delete(thread)
            for row in session.exec(select(ChannelSender).where(ChannelSender.channel_id == channel_id)).all():
                session.delete(row)
            session.delete(session.get(Channel, channel_id))
        session.commit()


def _event(remote_jid: str, text: str | None = "hello") -> dict:
    return {
        "event": "messages.upsert",
        "instance": "edith",
        "remote_jid": remote_jid,
        "from_me": False,
        "message_id": "id-1",
        "text": text,
        "timestamp": int(datetime.now(UTC).timestamp()),
    }


# --- the allow-list ---------------------------------------------------------------------------------------------------


def test_an_unknown_sender_never_creates_a_chat_or_reaches_send_message(monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        "app.api.agent.send_message",
        lambda session_id, body, session: calls.append((session_id, body)),
    )
    channel_id = _channel()
    try:
        with Session(engine) as session:
            row = session.get(Channel, channel_id)
            assert inbound.handle_message(session, row, None, _event("21299999999@s.whatsapp.net")) is False
        with Session(engine) as session:
            row = session.get(Channel, channel_id)
            assert row.ignored == 1
            assert session.exec(select(ChannelThread).where(ChannelThread.channel_id == channel_id)).first() is None
            assert session.exec(select(AgentSession).where(AgentSession.title.like("WhatsApp %"))).first() is None
        assert calls == []
    finally:
        _wipe(channel_id)


def test_a_known_sender_gets_their_own_chat_and_a_steered_message(monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        "app.api.agent.send_message",
        lambda session_id, body, session: calls.append((session_id, body)),
    )
    channel_id = _channel(number="+31 6 12 34 56 78", label="Ada")
    try:
        with Session(engine) as session:
            row = session.get(Channel, channel_id)
            sender = inbound.find_sender(session, row.id, "31612345678@s.whatsapp.net")
            assert sender is not None
            assert inbound.handle_message(session, row, sender, _event("31612345678@s.whatsapp.net", "hi")) is True
        with Session(engine) as session:
            thread = session.exec(select(ChannelThread).where(ChannelThread.channel_id == channel_id)).first()
            assert thread is not None
            assert session.get(AgentSession, thread.session_id).title == "WhatsApp · Ada"
        assert len(calls) == 1
        _, body = calls[0]
        assert body.lane == "steer"
        assert body.via == {"channel": "whatsapp", "from": "Ada"}
    finally:
        _wipe(channel_id)


# --- the webhook secret ------------------------------------------------------------------------------------------------


def test_the_webhook_refuses_a_wrong_secret_and_accepts_the_right_one():
    channel_id = _channel(secret="correct")
    try:
        with Session(engine) as session:
            with pytest.raises(HTTPException) as refused:
                asyncio.run(channels_router.webhook(secret="wrong", body={}, session=session))
            assert refused.value.status_code == 401
        with Session(engine) as session:
            result = asyncio.run(
                channels_router.webhook(secret="correct", body={"event": "not-for-us"}, session=session)
            )
            assert result == {"data": {"ok": True}}
    finally:
        _wipe(channel_id)


# --- the formatter -----------------------------------------------------------------------------------------------------


def test_the_formatter_renders_inline_links_tables_and_splits_long_replies():
    assert wa_format.for_whatsapp("**hi** [x](https://y)") == ["*hi* x (https://y)"]
    narrow = "| Name | Age |\n|---|---|\n| Ada | 30 |\n| Sara | 28 |"
    assert "Ada" in wa_format.for_whatsapp(narrow)[0]
    wide = "| " + " | ".join(f"c{i}" for i in range(8)) + " |"
    assert "table: open in Sanctuary" in wa_format.for_whatsapp(wide)[0]
    long = ("para " * 2000) + "\n\n" + ("para " * 2000)
    parts = wa_format.split(long)
    assert len(parts) == 3
    assert "rest in Sanctuary" in parts[-1]
