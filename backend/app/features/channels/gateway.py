"""The WhatsAppGateway: what the rest of the feature needs from a WhatsApp engine, and the Evolution implementation.

Everything above this file talks to a `WhatsAppGateway`, never to Evolution directly. That is the whole point of the
interface (docs/53 §2.2): if Evolution ever locks itself (2.4.x needs online licence activation), a ~200-line Baileys
sidecar can sit behind the same protocol and nothing above it changes.
"""

import logging
from typing import Protocol

import httpx

from app.foundation.config import settings

log = logging.getLogger("sanctuary.channels")


class GatewayError(Exception):
    """Evolution refused or could not do it. Raised where a route can turn it into a 502 / 409."""


class WhatsAppGateway(Protocol):
    """The minimal surface the feature needs. One implementation (Evolution) exists today."""

    async def connect(self, instance: str) -> dict: ...  # create the instance, return {"qr": base64 | None}
    async def qr(self, instance: str) -> dict: ...  # {"qr": base64, "expires_at": iso | None}
    async def state(self, instance: str) -> dict: ...  # {"status": str, "number": str}
    async def send_text(self, instance: str, to: str, text: str) -> None: ...
    async def presence(self, instance: str, to: str, presence: str) -> None: ...  # "composing" while she works
    async def read(self, instance: str, to: str, message_id: str) -> None: ...  # a read receipt
    async def set_webhook(self, instance: str, url: str) -> None: ...
    async def logout(self, instance: str) -> None: ...


def parse_webhook(body: dict) -> dict | None:
    """Normalise one Evolution webhook payload into the small shape inbound.py reads, or None if it is not for us.

    Events we subscribe to: MESSAGES_UPSERT (`messages.upsert`), CONNECTION_UPDATE (`connection.update`) and
    QRCODE_UPDATED (`qrcode.updated`).
    """
    event = str(body.get("event", "")).lower()
    instance = str(body.get("instance", ""))
    data = body.get("data") or {}
    if event == "messages.upsert":
        key = data.get("key") or {}
        message = data.get("message") or {}
        remote_jid = str(key.get("remoteJid", ""))
        text = message.get("conversation") or ""
        if not text:  # extendedTextMessage and others carry their text nested
            for holder in ("extendedTextMessage", "imageMessage", "videoMessage", "documentMessage"):
                inner = message.get(holder) or {}
                if inner.get("text"):
                    text = str(inner["text"])
                    break
        return {
            "event": "messages.upsert",
            "instance": instance,
            "remote_jid": remote_jid,
            "from_me": bool(key.get("fromMe")),
            "message_id": str(key.get("id", "")),
            # Other forms of the same sender: WhatsApp may address a chat by LID (`…@lid`) and only sometimes adds the
            # phone JID beside it. Evolution swaps in remoteJidAlt when it has one; these are matched too.
            "alts": [str(key[f]) for f in ("remoteJidAlt", "senderPn", "participantAlt", "participant") if key.get(f)],
            "push_name": str(data.get("pushName") or ""),
            "text": text or None,
            "timestamp": int(data.get("messageTimestamp") or 0),
        }
    if event == "connection.update":
        state = str(data.get("state", "")).lower()
        # On "open" Evolution adds `wuid`, the linked number's JID.
        return {"event": "connection.update", "instance": instance, "state": state, "wuid": str(data.get("wuid") or "")}
    if event == "qrcode.updated":
        qr = data.get("qrcode") or {}
        return {"event": "qrcode.updated", "instance": instance, "qr": str(qr.get("base64", ""))}
    return None


# Evolution's connection states (CONNECTION_UPDATE `data.state`) and the channel status they mean.
CONNECTION_STATES = {
    "open": "open",
    "connecting": "connecting",
    "close": "unlinked",
    "logged_out": "logged_out",
}


class EvolutionGateway:
    """A thin httpx client for Evolution API v2.3.8 (pinned). The key travels in the `apikey` header, never in a log."""

    def __init__(self, base_url: str | None = None, api_key: str | None = None) -> None:
        self.base_url = (base_url or settings.evolution_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.evolution_api_key
        self._client: httpx.AsyncClient | None = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self.base_url, timeout=30)
        return self._client

    def _headers(self) -> dict:
        return {"apikey": self.api_key, "Content-Type": "application/json"}

    async def _post(self, path: str, body: dict) -> dict:
        response = await self.client.post(path, json=body, headers=self._headers())
        if response.status_code >= 400:
            raise GatewayError(f"Evolution {path} -> {response.status_code}")
        return response.json() if response.content else {}

    async def _get(self, path: str) -> dict:
        response = await self.client.get(path, headers=self._headers())
        if response.status_code >= 400:
            raise GatewayError(f"Evolution {path} -> {response.status_code}")
        return response.json() if response.content else {}

    async def _delete(self, path: str) -> None:
        response = await self.client.delete(path, headers=self._headers())
        if response.status_code >= 400:
            raise GatewayError(f"Evolution {path} -> {response.status_code}")

    async def connect(self, instance: str) -> dict:
        body = await self._post(
            "/instance/create",
            {"instanceName": instance, "qrcode": True, "integration": "WHATSAPP-BAILEYS"},
        )
        qr = (body.get("qrcode") or {}).get("base64") or ""
        return {"qr": qr or None}

    async def qr(self, instance: str) -> dict:
        body = await self._get(f"/instance/connect/{instance}")
        return {"qr": str(body.get("base64", "") or ""), "expires_at": None}

    async def state(self, instance: str) -> dict:
        body = await self._get(f"/instance/connectionState/{instance}")
        state = str((body.get("instance") or {}).get("state", "")).lower()
        status = CONNECTION_STATES.get(state, "unlinked")
        number = str((body.get("instance") or {}).get("ownerJid", "") or "")
        return {"status": status, "number": number}

    async def send_text(self, instance: str, to: str, text: str) -> None:
        await self._post(f"/message/sendText/{instance}", {"number": to, "text": text})

    async def presence(self, instance: str, to: str, presence: str) -> None:
        # Flat in 2.3.8 (presenceSchema: number, delay, presence), not nested under "options".
        await self._post(f"/chat/sendPresence/{instance}", {"number": to, "delay": 1000, "presence": presence})

    async def read(self, instance: str, to: str, message_id: str) -> None:
        await self._post(
            f"/chat/markMessageAsRead/{instance}",
            {"readMessages": [{"id": message_id, "fromMe": False, "remoteJid": to}]},
        )

    async def set_webhook(self, instance: str, url: str) -> None:
        await self._post(
            f"/webhook/set/{instance}",
            # 2.3.8 schema (webhook.schema.ts): everything under "webhook". byEvents must stay false: true appends the
            # event name to the URL (…/hook/{secret}/messages-upsert), which is not a route here.
            {
                "webhook": {
                    "url": url,
                    "enabled": True,
                    "byEvents": False,
                    "base64": False,
                    "events": ["MESSAGES_UPSERT", "CONNECTION_UPDATE", "QRCODE_UPDATED"],
                }
            },
        )

    async def logout(self, instance: str) -> None:
        await self._delete(f"/instance/logout/{instance}")

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def gateway() -> EvolutionGateway:
    """The configured gateway. Tests build their own; a server builds this once per request cycle."""
    return EvolutionGateway()
