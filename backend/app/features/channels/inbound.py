"""Inbound: an Evolution webhook event becomes an EDITH message, only for an allow-listed sender.

The one rule that matters is the allow-list (docs/53 §4.2): a sender who is not on it is dropped and counted, and
never reaches the model. Everything else here is routing. The functions are written so a test can feed them a database
session and a fake gateway and watch exactly what reaches `send_message`.
"""

import logging
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.agent import commands, runner
from app.api import agent as agent_api
from app.features.channels.models import Channel, ChannelSender, ChannelThread
from app.foundation.models import AgentMessage, MessageCreate, SessionCreate

log = logging.getLogger("sanctuary.channels")

# Messages older than this (relative to the link time) are a history sync, not a live message.
HISTORY_GRACE_S = 5 * 60
NON_TEXT_REPLY = "I can only read text here for now."
YES = {"yes", "y", "ok", "approve", "accept"}
NO = {"no", "n", "deny", "reject"}


def normalize_number(raw: str) -> str:
    """E.164 digits from whatever form WhatsApp sent: a phone JID, a bare number, or a LID."""
    return "".join(ch for ch in str(raw or "") if ch.isdigit())


def _lid(raw: str) -> str:
    """The LID number when `raw` is a `...@lid` address, else ""."""
    local, _, domain = str(raw or "").partition("@")
    return local if domain == "lid" else ""


def find_sender(
    session: Session, channel_id: int, remote_jid: str, alts: list[str] | tuple = ()
) -> ChannelSender | None:
    """The allow-list check: a sender whose number or LID matches the incoming address or one of its alternates."""
    rows = session.exec(select(ChannelSender).where(ChannelSender.channel_id == channel_id)).all()
    for jid in (remote_jid, *alts):
        lid = _lid(jid)
        number = "" if lid else normalize_number(jid)
        for row in rows:
            if number and row.address and normalize_number(row.address) == number:
                return row
            if lid and row.lid and normalize_number(row.lid) == lid:
                return row
    return None


def reply_address(sender: ChannelSender) -> str:
    """Where replies go: the phone number when known, else the LID address."""
    return sender.address or (f"{sender.lid}@lid" if sender.lid else "")


def _thread_for(session: Session, channel_id: int, address: str) -> ChannelThread | None:
    return session.exec(
        select(ChannelThread).where(ChannelThread.channel_id == channel_id, ChannelThread.address == address)
    ).first()


def _new_thread(session: Session, channel_id: int, address: str, label: str) -> int:
    """A fresh chat for this sender, titled "WhatsApp · {label}"; returns its session id. /new re-runs this.

    Takes plain values, not rows: create_session commits, which expires every loaded row, so callers never hold an ORM
    object across it (the first version did and failed with DetachedInstanceError).
    """
    title = f"WhatsApp · {label}" if label else "WhatsApp"
    created = agent_api.create_session(body=SessionCreate(title=title), session=session)
    session_id = int(created["data"]["id"])
    session.add(ChannelThread(channel_id=channel_id, address=address, session_id=session_id))
    session.commit()
    return session_id


def pending_approval(session: Session, session_id: int) -> AgentMessage | None:
    rows = session.exec(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_id, AgentMessage.kind == "approval")
        .order_by(AgentMessage.id.desc())
        .limit(5)
    ).all()
    return next((m for m in rows if (m.data or {}).get("state") == "pending"), None)


def route_text(session: Session, channel_id: int, address: str, label: str, chat_id: int, text: str) -> None:
    """Route one text from an allow-listed sender: a command, a yes/no for a pending approval, or a steered message."""
    parsed = commands.parse(text.strip())
    if parsed and parsed[0] == "new":
        # WhatsApp has no New chat button: /new really does start a fresh chat for this sender.
        old = _thread_for(session, channel_id, address)
        if old is not None:
            session.delete(old)
            session.commit()
        _new_thread(session, channel_id, address, label)
        return
    pending = pending_approval(session, chat_id)
    lowered = text.strip().lower()
    if pending and lowered in YES | NO:
        runner.decide(int(pending.id), lowered in YES)
        return
    # The server's own command parser (send_message) handles /stop, /goal, …; here we only send, with lane="steer".
    agent_api.send_message(
        session_id=chat_id,
        body=MessageCreate(text=text.strip(), lane="steer", via={"channel": "whatsapp", "from": label or address}),
        session=session,
    )


def is_history(event: dict, linked_at: datetime | None) -> bool:
    """A message sent before the link (offline / history delivery right after a QR scan) is not a live request."""
    stamp = int(event.get("timestamp") or 0)
    if not stamp or linked_at is None:
        return False
    linked = linked_at if linked_at.tzinfo else linked_at.replace(tzinfo=UTC)
    return stamp < linked.timestamp() - HISTORY_GRACE_S


def handle_message(session: Session, channel: Channel, sender: ChannelSender | None, event: dict) -> bool:
    """The inbound gate. Returns True when the message reached EDITH (a chat or a decision), False when it was dropped.

    The caller (the webhook route) has already checked the secret; this is the allow-list and routing only.
    """
    remote_jid = event["remote_jid"]
    if event["from_me"] or remote_jid.endswith("@g.us") or remote_jid.startswith("status@"):
        return False  # our own echoes, group messages and status broadcasts are never routed
    channel_id = int(channel.id)
    if sender is None:
        channel.ignored += 1
        channel.last_ignored = remote_jid
        channel.last_ignored_name = str(event.get("push_name") or "")[:80]
        session.add(channel)
        session.commit()
        log.warning(
            "channels ignored unknown sender channel=%s jid=%s alts=%s", channel_id, remote_jid, event.get("alts")
        )
        return False
    if is_history(event, channel.linked_at):
        return False
    address, label = reply_address(sender), sender.label
    channel.last_in = datetime.now(UTC)
    session.add(channel)
    session.commit()
    thread = _thread_for(session, channel_id, address)
    chat_id = int(thread.session_id) if thread else _new_thread(session, channel_id, address, label)
    text = event.get("text")
    if text is None:
        return True  # Phase 1 reads text only; the caller sends the short "text only" reply, the model is not asked
    route_text(session, channel_id, address, label, chat_id, text)
    return True


def handle_connection(session: Session, channel: Channel, event: dict) -> None:
    """CONNECTION_UPDATE: keep the channel's status (and its number once linked) current."""
    state = event.get("state", "")
    from app.features.channels.gateway import CONNECTION_STATES

    status = CONNECTION_STATES.get(state)
    if status is None:
        return
    channel.status = status
    if status == "open":
        if channel.linked_at is None:
            channel.linked_at = datetime.now(UTC)
        if event.get("wuid"):
            channel.number = event["wuid"].partition("@")[0]
    session.add(channel)
    session.commit()
