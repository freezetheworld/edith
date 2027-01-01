"""Push notifications to the paired iPhones, through Apple's push service (APNs).

The phone shows everything live while it is open; a push is for when it is not. So the listener watches the same live bus
the phone's event stream reads, and sends a notification only to paired devices with **no open stream**:

  * a top-level chat **finished** (its status went from running/waiting back to idle): the chat's title and the start of
    EDITH's last reply;
  * a top-level chat **stopped on an error**: what went wrong;
  * EDITH **needs your OK** (a pending approval card): the question.

Each push carries `session_id`, so tapping it opens that chat. Nothing else about a chat leaves the machine: no tool output,
no reasoning, no files.

APNs speaks HTTP/2 with a short-lived ES256 token signed by the account's auth key (`settings.apns_key_file`, a `.p8`
outside the repo). A token Apple calls dead (410, or 400 BadDeviceToken) is deleted. Without a key file nothing is sent
and nothing else changes.
"""

import asyncio
import base64
import contextlib
import json
import logging
import re
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from sqlmodel import Field, Session, SQLModel, select

from app.agent import live_bus as bus
from app.features.mobile import events as mobile_events
from app.features.mobile.models import MobileDevice, now
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession

log = logging.getLogger("sanctuary.mobile")

HOSTS = {"production": "https://api.push.apple.com", "sandbox": "https://api.sandbox.push.apple.com"}
TOKEN_RE = re.compile(r"^[0-9a-f]{64,200}$")
BODY_CHARS = 180
JWT_MAX_AGE_S = 50 * 60  # Apple refuses a token older than an hour and throttles one renewed too often
WATCH_GRACE_S = 120  # a phone whose stream closed this recently was in hand: a push would be a second later
FRESH_S = 5 * 60  # a "finished" push needs a row this new: an idle event with nothing recent behind it is not a finish


class MobilePushToken(SQLModel, table=True):
    """The APNs token of one paired phone. One row per device: a phone that registers again replaces its token."""

    device_id: str = Field(primary_key=True, foreign_key="mobiledevice.id", ondelete="CASCADE")
    token: str
    environment: str = (
        "production"  # "sandbox" for a development build (Xcode), "production" for TestFlight / App Store
    )
    updated_at: datetime = Field(default_factory=now)


# --- tokens -----------------------------------------------------------------------------------------------------------


def save_token(device_id: str, token: str, environment: str) -> None:
    token = token.strip().lower()
    if not TOKEN_RE.match(token):
        raise ValueError("not an APNs device token")
    env = "sandbox" if environment == "sandbox" else "production"
    with Session(engine) as session:
        row = session.get(MobilePushToken, device_id) or MobilePushToken(device_id=device_id, token=token)
        row.token, row.environment, row.updated_at = token, env, now()
        session.add(row)
        session.commit()


def forget_token(device_id: str) -> None:
    with Session(engine) as session:
        if row := session.get(MobilePushToken, device_id):
            session.delete(row)
            session.commit()


def recipients(grace_s: float | None = None) -> list[MobilePushToken]:
    """Phones that should hear about it: paired, not revoked, and not watching — neither right now (no open stream)
    nor moments ago (a stream that just closed: the person put the phone down seconds past)."""
    grace = WATCH_GRACE_S if grace_s is None else grace_s
    with Session(engine) as session:
        rows = session.exec(
            select(MobilePushToken).join(MobileDevice).where(MobileDevice.revoked_at.is_(None))  # type: ignore[union-attr]
        ).all()
    return [
        row
        for row in rows
        if not mobile_events._queues.get(row.device_id) and not mobile_events.recent(row.device_id, grace)
    ]


# --- APNs ------------------------------------------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class Apns:
    """One HTTP/2 client per environment, and a provider token renewed every fifty minutes."""

    def __init__(self, key_pem: bytes, key_id: str, team_id: str, topic: str) -> None:
        self.key = serialization.load_pem_private_key(key_pem, password=None)
        if not isinstance(self.key, ec.EllipticCurvePrivateKey):
            raise ValueError("an APNs auth key is an EC (P-256) key")
        self.key_id, self.team_id, self.topic = key_id, team_id, topic
        self._jwt: tuple[str, float] | None = None
        self._clients: dict[str, httpx.AsyncClient] = {}

    def token(self) -> str:
        if self._jwt and time.time() - self._jwt[1] < JWT_MAX_AGE_S:
            return self._jwt[0]
        header = _b64(json.dumps({"alg": "ES256", "kid": self.key_id}).encode())
        claims = _b64(json.dumps({"iss": self.team_id, "iat": int(time.time())}).encode())
        signed = f"{header}.{claims}".encode()
        r, s = decode_dss_signature(self.key.sign(signed, ec.ECDSA(hashes.SHA256())))
        value = f"{header}.{claims}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
        self._jwt = (value, time.time())
        return value

    async def send(self, token: str, environment: str, payload: dict, collapse: str | None = None) -> tuple[int, str]:
        client = self._clients.get(environment)
        if client is None:
            client = self._clients[environment] = httpx.AsyncClient(http2=True, base_url=HOSTS[environment], timeout=15)
        headers = {
            "authorization": f"bearer {self.token()}",
            "apns-topic": self.topic,
            "apns-push-type": "alert",
            "apns-priority": "10",
        }
        if collapse:
            headers["apns-collapse-id"] = collapse[:64]
        response = await client.post(f"/3/device/{token}", headers=headers, content=json.dumps(payload))
        reason = ""
        if response.status_code != 200:
            with contextlib.suppress(ValueError):
                reason = response.json().get("reason", "")
        return response.status_code, reason

    async def close(self) -> None:
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()


def client() -> Apns | None:
    """The configured client, or None (no key file, or the key does not load: pushes are off, the rest is unchanged)."""
    if not (settings.apns_key_file and settings.apns_key_id and settings.apns_team_id):
        return None
    try:
        pem = Path(settings.apns_key_file).expanduser().read_bytes()
        return Apns(pem, settings.apns_key_id, settings.apns_team_id, settings.apns_topic)
    except (OSError, ValueError):
        log.warning("APNs key %s could not be loaded: pushes are off", settings.apns_key_file)
        return None


async def deliver(apns: Apns, title: str, body: str, data: dict, collapse: str | None = None) -> int:
    """Send one notification to every phone that should hear it. Returns how many accepted it."""
    targets = await asyncio.to_thread(recipients)
    log.info(
        "mobile push kind=%s session=%s title=%r phones=%d",
        data.get("kind"),
        data.get("session_id"),
        title,
        len(targets),
    )
    payload = {
        "aps": {
            "alert": {"title": title, "body": body},
            "sound": "default",
            "thread-id": f"chat-{data.get('session_id')}",
        },
        **data,
    }
    sent = 0
    for target in targets:
        try:
            status, reason = await apns.send(target.token, target.environment, payload, collapse)
        except httpx.HTTPError:
            log.warning("APNs unreachable for device=%s", target.device_id)
            continue
        if status == 200:
            sent += 1
        elif status == 410 or reason in ("BadDeviceToken", "Unregistered", "DeviceTokenNotForTopic"):
            log.info("APNs dropped a dead token device=%s reason=%s", target.device_id, reason or status)
            await asyncio.to_thread(forget_token, target.device_id)
        else:
            log.warning("APNs refused a push device=%s status=%s reason=%s", target.device_id, status, reason)
    return sent


# --- what is worth a push -------------------------------------------------------------------------------------------


def plain(text: str, limit: int = BODY_CHARS) -> str:
    """Markdown flattened to one readable line: no code fences, links as their text, no markup characters."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`#>|~]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _chat(session_id: int) -> AgentSession | None:
    with Session(engine) as session:
        return session.get(AgentSession, session_id)


def _last(session_id: int, kind: str) -> str:
    with Session(engine) as session:
        row = session.exec(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id, AgentMessage.kind == kind, AgentMessage.content != "")
            .order_by(AgentMessage.id.desc())  # type: ignore[union-attr]
            .limit(1)
        ).first()
    return row.content if row else ""


def _newest(session_id: int) -> tuple[int, datetime] | None:
    """(id, created_at) of the chat's newest row the turn wrote itself (anything but the owner's own message)."""
    with Session(engine) as session:
        row = session.exec(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id, AgentMessage.kind != "user")
            .order_by(AgentMessage.id.desc())  # type: ignore[union-attr]
            .limit(1)
        ).first()
    if row is None:
        return None
    at = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
    return int(row.id or 0), at


class Watcher:
    """Turns live-bus events into pushes. Pure apart from the database reads, so a test can feed it events."""

    BUSY = ("running", "waiting")
    DONE = ("idle", "error")

    def __init__(self) -> None:
        self.status: dict[int, str] = {}
        self.pushed: dict[int, int] = {}  # chat id -> the newest row a "finished"/"stopped" push was sent for

    def forget(self) -> None:
        """After missed events (the bus dropped us), a remembered running/waiting may be long over: start from now."""
        self.status.clear()

    async def _why_not(self, chat_id: int) -> str:
        """Empty when this idle event follows real work; else why not (docs/47). A remembered "running" can be stale and
        a "waiting" chat dismissed hours later did nothing: the database says whether the turn just wrote anything."""
        newest = await asyncio.to_thread(_newest, chat_id)
        if newest is None:
            return "no rows"
        row_id, at = newest
        if row_id <= self.pushed.get(chat_id, 0):
            return "already pushed"
        age = (datetime.now(UTC) - at).total_seconds()
        if age > FRESH_S:
            return f"nothing new for {int(age)} s"
        self.pushed[chat_id] = row_id
        return ""

    async def notification(self, event: dict) -> tuple[str, str, dict, str] | None:
        """(title, body, data, collapse id) for an event worth a push, else None."""
        kind = event.get("type")
        if kind == "session":
            chat = event.get("session") or {}
            chat_id, status = chat.get("id"), chat.get("status")
            before = self.status.get(chat_id)
            self.status[chat_id] = status
            if chat.get("parent_id") or before not in self.BUSY or status not in self.DONE:
                return None
            if why := await self._why_not(chat_id):
                log.info("mobile push skipped session=%s %s->%s: %s", chat_id, before, status, why)
                return None
            title = chat.get("title") or "EDITH"
            if status == "error":
                body = plain(await asyncio.to_thread(_last, chat_id, "error")) or "She stopped on an error."
                return f"EDITH stopped · {title}", body, {"session_id": chat_id, "kind": "error"}, f"done-{chat_id}"
            body = plain(await asyncio.to_thread(_last, chat_id, "assistant")) or "Done."
            return title, body, {"session_id": chat_id, "kind": "finished"}, f"done-{chat_id}"
        if kind == "message":
            message = event.get("message") or {}
            data = message.get("data") or {}
            if message.get("kind") != "approval" or data.get("state") != "pending":
                return None
            chat_id = event.get("session_id") or message.get("session_id")
            chat = await asyncio.to_thread(_chat, chat_id) if chat_id else None
            if chat is None or chat.parent_id:  # a crew chat's card is mirrored into its parent: push that one only
                return None
            return (
                "EDITH needs your OK",
                plain(message.get("content", "")) or "An action is waiting for you.",
                {"session_id": chat_id, "kind": "approval", "message_id": message.get("id")},
                f"approval-{message.get('id')}",
            )
        return None


async def watch(apns: Apns) -> None:
    watcher = Watcher()
    queue = bus.subscribe()
    try:
        while True:
            event = await queue.get()
            if event is bus.CLOSED:  # fell behind: start again from now, forgetting statuses that may be over
                bus.unsubscribe(queue)
                queue = bus.subscribe()
                watcher.forget()
                log.warning("mobile push listener fell behind the live bus; resubscribed")
                continue
            if not isinstance(event, dict):
                continue
            try:
                note = await watcher.notification(event)
                if note:
                    await deliver(apns, *note)
            except Exception:  # one bad event or a flaky link must not end the listener
                log.warning("push for a %s event failed", event.get("type"), exc_info=True)
    finally:
        bus.unsubscribe(queue)
        await apns.close()


def install(scope) -> None:
    """Start the listener with the plugin, stop it with the plugin. Outside a running server (a test kernel) it is idle."""

    def start():
        apns = client()
        if apns is None:
            return None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        task = loop.create_task(watch(apns))
        return task.cancel

    scope.effect(start)
