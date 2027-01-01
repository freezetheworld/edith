"""The /channels window routes (dashboard token) and the public WhatsApp webhook (own auth: the secret in the URL).

The whole plugin is mounted with `auth = "own"` (FEATURE.toml), so the dashboard routes below carry their own
`require_token` dependency, exactly as mobile's /phones owner routes do. The webhook is the one route that is genuinely
public: its secret, in the URL, is the auth, and it is compared in constant time.
"""

import contextlib
import logging
import secrets
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.features.channels import gateway as channels_gateway
from app.features.channels import inbound
from app.features.channels.models import Channel, ChannelSender
from app.foundation.config import settings
from app.foundation.db import get_session as db_session
from app.foundation.security import require_token
from app.providers import client as providers_client  # encrypt/decrypt (Fernet) for the webhook secret

log = logging.getLogger("sanctuary.channels")

router = APIRouter(prefix="/channels", tags=["channels"], dependencies=[Depends(require_token)])
hook = APIRouter(prefix="/channels/whatsapp", tags=["channels"])

routes = APIRouter()
routes.include_router(router)
routes.include_router(hook)

# Future kinds the window shows as "Soon" (docs/53 §4.3). Phase 1 implements WhatsApp only.
FUTURE_KINDS = ("telegram", "sms", "mail")


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.isoformat()


def _whatsapp(session: Session) -> Channel:
    row = session.exec(select(Channel).where(Channel.kind == "whatsapp")).first()
    if row is None:
        row = Channel(kind="whatsapp", instance="edith")
        session.add(row)
        session.commit()
        session.refresh(row)
    return row


def listing(session: Session) -> dict:
    """What the Channels window shows: the WhatsApp channel and the future kinds, marked unavailable."""
    channel = session.exec(select(Channel).where(Channel.kind == "whatsapp")).first()
    senders: list[dict] = []
    channels = []
    if channel is not None:
        for sender in session.exec(select(ChannelSender).where(ChannelSender.channel_id == channel.id)).all():
            senders.append(
                {"address": sender.address or f"{sender.lid}@lid", "label": sender.label, "role": sender.role}
            )
        channels.append(
            {
                "kind": "whatsapp",
                "status": channel.status,
                "number": channel.number,
                "linked_at": _iso(channel.linked_at),
                "enabled": channel.enabled,
                "senders": senders,
                "ignored": channel.ignored,
                "last_ignored": channel.last_ignored,
                "last_ignored_name": channel.last_ignored_name,
                "last_in": _iso(channel.last_in),
                "last_out": _iso(channel.last_out),
            }
        )
    else:
        channels.append(
            {"kind": "whatsapp", "status": "unlinked", "number": "", "enabled": True, "senders": [], "ignored": 0}
        )
    return {"channels": channels, "kinds": [{"kind": k, "available": False} for k in FUTURE_KINDS]}


def _secret(session: Session, channel: Channel) -> str:
    """The webhook secret: kept encrypted at rest, returned only so the URL can be handed to Evolution."""
    if channel.hook_secret_enc:
        with contextlib.suppress(providers_client.ProviderError):
            return providers_client.decrypt(channel.hook_secret_enc)
    secret = secrets.token_urlsafe(24)
    channel.hook_secret_enc = providers_client.encrypt(secret)
    session.add(channel)
    session.commit()
    return secret


# --- the window -------------------------------------------------------------------------------------------------------


@router.get("")
def list_channels(session: Session = Depends(db_session)) -> dict:
    return {"data": listing(session)}


@router.post("/whatsapp/link", status_code=201)
async def link(session: Session = Depends(db_session)) -> dict:
    """Create the Evolution instance if missing, point its webhook here, and return the QR to scan."""
    channel = _whatsapp(session)
    gw = channels_gateway.gateway()
    try:
        await gw.connect(channel.instance)  # a no-op if the instance already exists
    except channels_gateway.GatewayError:
        pass
    secret = _secret(session, channel)
    base = settings.evolution_webhook_base.rstrip("/")
    try:
        await gw.set_webhook(channel.instance, f"{base}/api/v1/channels/whatsapp/hook/{secret}")
    except channels_gateway.GatewayError as error:
        raise HTTPException(502, f"Evolution is not reachable: {error}") from None
    channel.status = "qr"
    session.add(channel)
    session.commit()
    try:
        qr = await gw.qr(channel.instance)
    except channels_gateway.GatewayError:
        qr = {"qr": None}
    return {"data": {"qr_base64": qr.get("qr"), "expires_at": None}}


@router.get("/whatsapp/qr")
async def current_qr(session: Session = Depends(db_session)) -> dict:
    """The current QR (Evolution rotates it about every 20 s); the window polls this every 3 s while it shows a QR."""
    channel = _whatsapp(session)
    try:
        qr = await channels_gateway.gateway().qr(channel.instance)
    except channels_gateway.GatewayError as error:
        raise HTTPException(502, f"Evolution is not reachable: {error}") from None
    return {"data": {"qr_base64": qr.get("qr"), "expires_at": None}}


@router.post("/whatsapp/unlink")
async def unlink(session: Session = Depends(db_session)) -> dict:
    """Evolution logout + mark unlinked. Chats are kept (the sender's thread stays mapped)."""
    channel = _whatsapp(session)
    try:
        await channels_gateway.gateway().logout(channel.instance)
    except channels_gateway.GatewayError:
        pass  # the phone may already have unlinked it; the local state still has to reflect that
    channel.status = "unlinked"
    channel.number = ""
    channel.linked_at = None
    session.add(channel)
    session.commit()
    return {"data": listing(session)}


class SenderIn(BaseModel):
    number: str
    label: str = ""


@router.put("/whatsapp/senders")
def replace_senders(body: list[SenderIn], session: Session = Depends(db_session)) -> dict:
    """Replace the allow-list. Empty means nobody reaches EDITH."""
    channel = _whatsapp(session)
    for row in session.exec(select(ChannelSender).where(ChannelSender.channel_id == channel.id)).all():
        session.delete(row)
    session.flush()
    for entry in body:
        # The window sends back what listing() showed: a number, or `…@lid` for a sender WhatsApp only gave as a LID.
        raw = entry.number.strip()
        lid = inbound.normalize_number(raw.partition("@")[0]) if raw.endswith("@lid") else ""
        number = "" if lid else inbound.normalize_number(raw)
        if number or lid:
            session.add(
                ChannelSender(channel_id=channel.id, address=number, lid=lid, label=entry.label.strip(), role="owner")
            )
    session.commit()
    return {"data": listing(session)}


@router.post("/whatsapp/senders/allow-last")
def allow_last(session: Session = Depends(db_session)) -> dict:
    """Allow the newest ignored sender, as WhatsApp addressed them (a phone number, or a LID that hides the number)."""
    channel = _whatsapp(session)
    jid = channel.last_ignored
    if not jid:
        raise HTTPException(422, "Nobody has been ignored yet.")
    local, _, domain = jid.partition("@")
    lid = inbound.normalize_number(local) if domain == "lid" else ""
    number = "" if lid else inbound.normalize_number(local)
    if inbound.find_sender(session, channel.id, jid) is None:
        label = channel.last_ignored_name or "Owner"
        session.add(ChannelSender(channel_id=channel.id, address=number, lid=lid, label=label, role="owner"))
    channel.last_ignored = ""
    channel.last_ignored_name = ""
    session.add(channel)
    session.commit()
    return {"data": listing(session)}


@router.post("/whatsapp/test")
async def send_test(session: Session = Depends(db_session)) -> dict:
    """Send "EDITH is connected ✓" to the first owner sender, so the owner can confirm the link works."""
    channel = _whatsapp(session)
    first = session.exec(
        select(ChannelSender).where(ChannelSender.channel_id == channel.id).order_by(ChannelSender.id)
    ).first()
    if first is None:
        raise HTTPException(422, "Add an allowed sender before sending a test.")
    try:
        await channels_gateway.gateway().send_text(
            channel.instance, inbound.reply_address(first), "EDITH is connected ✓"
        )
    except channels_gateway.GatewayError as error:
        raise HTTPException(502, f"Evolution is not reachable: {error}") from None
    return {"data": {"ok": True}}


class ChannelPatch(BaseModel):
    enabled: bool


@router.patch("/whatsapp")
def patch_channel(body: ChannelPatch, session: Session = Depends(db_session)) -> dict:
    """Pause/resume: off = the webhook is ignored and nothing is sent, the link stays."""
    channel = _whatsapp(session)
    channel.enabled = body.enabled
    session.add(channel)
    session.commit()
    return {"data": listing(session)}


# --- the webhook (own auth) --------------------------------------------------------------------------------------------


@hook.post("/hook/{secret}")
async def webhook(secret: str, body: dict, session: Session = Depends(db_session)) -> dict:
    channel = _whatsapp(session)
    expected = ""
    if channel.hook_secret_enc:
        with contextlib.suppress(providers_client.ProviderError):
            expected = providers_client.decrypt(channel.hook_secret_enc)
    if not secrets.compare_digest(secret, expected):
        raise HTTPException(401, "bad_secret")
    if not channel.enabled:
        return {"data": {"ok": True}}
    event = channels_gateway.parse_webhook(body)
    if event is None:
        return {"data": {"ok": True}}
    gw = channels_gateway.gateway()
    if event["event"] == "messages.upsert":
        sender = inbound.find_sender(session, channel.id, event["remote_jid"], event.get("alts") or ())
        reached = inbound.handle_message(session, channel, sender, event)
        if reached and sender is not None:
            if event.get("text") is None:
                try:
                    await gw.send_text(channel.instance, event["remote_jid"], inbound.NON_TEXT_REPLY)
                except channels_gateway.GatewayError:
                    pass
            else:
                # A read receipt and a "typing…" presence are cheap and show the message arrived (docs/53 §4.2).
                try:
                    await gw.read(channel.instance, event["remote_jid"], event["message_id"])
                    await gw.presence(channel.instance, event["remote_jid"], "composing")
                except channels_gateway.GatewayError:
                    pass
    elif event["event"] == "connection.update":
        inbound.handle_connection(session, channel, event)
    return {"data": {"ok": True}}
