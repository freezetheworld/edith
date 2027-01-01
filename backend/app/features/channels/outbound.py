"""Outbound: when a WhatsApp chat finishes, send EDITH's reply back over WhatsApp.

The same rules as `mobile/push.py`'s Watcher (docs/47), but instead of an APNs notification it sends a text through the
gateway, and only for chats that are in `ChannelThread` — so a reply never leaves the machine for any other chat.

  * a top-level chat settled running/waiting → idle: the last `assistant` row, formatted for WhatsApp;
  * → error: "Stopped: …";
  * a pending approval: the question plus "Reply yes or no." (a plain yes/no in WhatsApp decides it, see inbound).

Sends are fire-and-forget with three retries. A failure is written into the chat as an `error` row, never swallowed.
"""

import asyncio
import logging
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.agent import live_bus as bus
from app.features.channels import format as wa_format
from app.features.channels.gateway import WhatsAppGateway
from app.features.channels.models import Channel, ChannelThread
from app.foundation.db import engine
from app.foundation.models import AgentMessage

log = logging.getLogger("sanctuary.channels")

FRESH_S = 5 * 60  # a "finished" send needs a row this new (docs/47)
RETRIES = 3


def _thread(session: Session, session_id: int) -> tuple[Channel, ChannelThread] | None:
    thread = session.exec(select(ChannelThread).where(ChannelThread.session_id == session_id)).first()
    if thread is None:
        return None
    channel = session.get(Channel, thread.channel_id)
    if channel is None:
        return None
    return channel, thread


def _last(session: Session, session_id: int, kind: str) -> str:
    row = session.exec(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_id, AgentMessage.kind == kind, AgentMessage.content != "")
        .order_by(AgentMessage.id.desc())
        .limit(1)
    ).first()
    return row.content if row else ""


def _pending_question(session: Session, session_id: int) -> str:
    row = session.exec(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_id, AgentMessage.kind == "approval")
        .order_by(AgentMessage.id.desc())
        .limit(5)
    ).all()
    for m in row:
        if (m.data or {}).get("state") == "pending":
            return m.content or "An action is waiting for you."
    return ""


def _newest(session: Session, session_id: int) -> tuple[int, datetime] | None:
    row = session.exec(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_id, AgentMessage.kind != "user")
        .order_by(AgentMessage.id.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    at = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
    return int(row.id or 0), at


class Watcher:
    """Turns live-bus events into WhatsApp replies. Pure apart from the database reads, so a test can feed it events."""

    BUSY = ("running", "waiting")
    DONE = ("idle", "error")

    def __init__(self, gateway: WhatsAppGateway) -> None:
        self.gateway = gateway
        self.status: dict[int, str] = {}
        self.sent: dict[int, int] = {}  # chat id -> newest row already sent

    def forget(self) -> None:
        self.status.clear()

    async def _fresh(self, session: Session, chat_id: int) -> bool:
        newest = _newest(session, chat_id)
        if newest is None:
            return False
        row_id, at = newest
        if row_id <= self.sent.get(chat_id, 0):
            return False
        if (datetime.now(UTC) - at).total_seconds() > FRESH_S:
            return False
        self.sent[chat_id] = row_id
        return True

    async def notification(self, event: dict) -> tuple[Channel, ChannelThread, str] | None:
        """(channel, thread, text) worth sending, else None."""
        kind = event.get("type")
        if kind == "session":
            chat = event.get("session") or {}
            chat_id, status = chat.get("id"), chat.get("status")
            before = self.status.get(chat_id)
            self.status[chat_id] = status
            if chat.get("parent_id") or before not in self.BUSY or status not in self.DONE:
                return None
            with Session(engine) as session:
                pair = _thread(session, chat_id)
                if pair is None or not pair[0].enabled:
                    return None
                if not await self._fresh(session, chat_id):
                    return None
                if status == "error":
                    text = _last(session, chat_id, "error") or "She stopped on an error."
                    return pair[0], pair[1], f"Stopped: {wa_format.plain(text)}"
                text = _last(session, chat_id, "assistant") or "Done."
                return pair[0], pair[1], text
        if kind == "message":
            message = event.get("message") or {}
            if message.get("kind") != "approval" or (message.get("data") or {}).get("state") != "pending":
                return None
            chat_id = event.get("session_id") or message.get("session_id")
            with Session(engine) as session:
                pair = _thread(session, chat_id)
                if pair is None or not pair[0].enabled:
                    return None
                question = _pending_question(session, chat_id)
                return pair[0], pair[1], f"{question}\n\nReply yes or no."
        return None


async def send_with_retries(gateway: WhatsAppGateway, channel: Channel, thread: ChannelThread, text: str) -> None:
    """Fire-and-forget send, three tries. On failure the chat keeps an error row, never a silent drop."""
    parts = wa_format.for_whatsapp(text)
    for part in parts:
        for attempt in range(RETRIES):
            try:
                await gateway.send_text(channel.instance, thread.address, part)
                break
            except Exception:  # a flaky link must not end the watcher
                if attempt == RETRIES - 1:
                    log.warning("channels reply not delivered channel=%s session=%s", channel.id, thread.session_id)
                    with Session(engine) as session:
                        session.add(
                            AgentMessage(
                                session_id=thread.session_id, kind="error", content="WhatsApp reply not delivered."
                            )
                        )
                        session.commit()
                else:
                    await asyncio.sleep(1.0 * (attempt + 1))
    with Session(engine) as session:
        channel = session.get(Channel, channel.id)
        if channel is not None:
            channel.last_out = datetime.now(UTC)
            session.add(channel)
            session.commit()


async def watch(gateway: WhatsAppGateway) -> None:
    watcher = Watcher(gateway)
    queue = bus.subscribe()
    try:
        while True:
            event = await queue.get()
            if event is bus.CLOSED:
                bus.unsubscribe(queue)
                queue = bus.subscribe()
                watcher.forget()
                log.warning("channels listener fell behind the live bus; resubscribed")
                continue
            if not isinstance(event, dict):
                continue
            try:
                note = await watcher.notification(event)
                if note:
                    channel, thread, text = note
                    asyncio.create_task(send_with_retries(gateway, channel, thread, text))
            except Exception:
                log.warning("channels send for a %s event failed", event.get("type"), exc_info=True)
    finally:
        bus.unsubscribe(queue)


def install(scope) -> None:
    """Start the watcher with the plugin, stop it with the plugin. Outside a running server it is idle."""

    def start():
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        from app.features.channels.gateway import gateway

        gw = gateway()
        task = loop.create_task(watch(gw))
        return task.cancel

    scope.effect(start)
