"""The owner's side of pairing: which phones are connected, a new device, and revoking one.

The dashboard's Phones window (`/api/v1/phones/*`) and the CLI call the same functions here, so a code made from either
follows the same rules:

  * **One live code at a time.** Making a code cancels every earlier unused one, so a code that was shown and never used
    cannot be redeemed later. Closing the dashboard's pairing view cancels it too.
  * **Stored only as its HMAC** (tokens.py). The plaintext is returned once, to whoever asked for it, and never again.
  * **The QR is drawn here** (segno, SVG), never by a third-party service: the code never leaves this server except to
    the dashboard that asked for it.

These routes sit behind the dashboard's API token (`require_token`). A phone's device token cannot reach them: a phone can
use EDITH but cannot add or remove phones.
"""

import json
import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from app.features.mobile import events, push, tokens
from app.features.mobile.models import MobileDevice, MobilePairingCode
from app.foundation.config import settings
from app.foundation.db import get_session as db_session
from app.foundation.security import require_token

log = logging.getLogger("sanctuary.mobile")

owner = APIRouter(prefix="/phones", tags=["phones"], dependencies=[Depends(require_token)])

REVOKED_SHOWN = 10  # the device list is also an audit trail, but only the recent revocations are worth showing


def _utc(moment: datetime | None) -> datetime | None:
    if moment is not None and moment.tzinfo is None:  # Postgres hands back naive datetimes for a timezone-naive column
        return moment.replace(tzinfo=UTC)
    return moment


def _iso(moment: datetime | None) -> str | None:
    value = _utc(moment)
    return value.isoformat() if value else None


def create_pairing_code(session: Session, ttl_s: int = tokens.CODE_TTL_S) -> tuple[str, datetime]:
    """A fresh single-use code and when it expires. Every earlier unused code is cancelled; old rows are swept."""
    now = datetime.now(UTC)
    code = tokens.new_pairing_code()
    digest = tokens.code_hash(code)  # raises PepperMissing before anything is cancelled
    for row in session.exec(select(MobilePairingCode)).all():
        expires = _utc(row.expires_at)
        if row.used_at is None or (expires and expires < now - timedelta(days=1)):
            session.delete(row)
    session.flush()
    expires_at = now + timedelta(seconds=ttl_s)
    session.add(MobilePairingCode(code_hash=digest, expires_at=expires_at))
    session.commit()
    return code, expires_at


def cancel_pairing(session: Session) -> int:
    """Delete every unused code. Returns how many there were."""
    rows = session.exec(select(MobilePairingCode).where(MobilePairingCode.used_at.is_(None))).all()
    for row in rows:
        session.delete(row)
    session.commit()
    return len(rows)


def payload(code: str, url: str | None = None) -> str:
    """What the QR carries, and what the iPhone app parses: `{"v":1,"u":"<https url>","c":"<code>"}`."""
    return json.dumps(
        {"v": 1, "u": url or settings.mobile_public_url, "c": tokens.normalize_code(code)}, separators=(",", ":")
    )


def qr_svg(text: str) -> str:
    import segno

    return segno.make(text, error="m").svg_inline(scale=8, border=2, dark="#000", light="#fff")


def revoke(session: Session, device: MobileDevice, reason: str) -> None:
    """Revoke a device: its token stops working, its open streams end now, and it gets no more pushes."""
    if device.revoked_at is None:
        device.revoked_at = datetime.now(UTC)
        session.add(device)
        session.commit()
    events.close_device(device.id)
    push.forget_token(device.id)
    log.info("mobile revoked device=%s reason=%s", device.id, reason)


def device_out(device: MobileDevice, with_push: set[str]) -> dict:
    return {
        "id": device.id,
        "name": device.name,
        "created_at": _iso(device.created_at),
        "last_seen_at": _iso(device.last_seen_at),
        "revoked_at": _iso(device.revoked_at),
        "online": device.revoked_at is None and events.online(device.id),
        "push": device.id in with_push,
    }


def listing(session: Session) -> dict:
    rows = session.exec(select(MobileDevice).order_by(MobileDevice.created_at.desc())).all()
    with_push = {row.device_id for row in session.exec(select(push.MobilePushToken)).all()}
    active = [device_out(row, with_push) for row in rows if row.revoked_at is None]
    revoked = [device_out(row, with_push) for row in rows if row.revoked_at is not None][:REVOKED_SHOWN]
    now = datetime.now(UTC)
    waiting = [
        row
        for row in session.exec(select(MobilePairingCode).where(MobilePairingCode.used_at.is_(None))).all()
        if (_utc(row.expires_at) or now) > now
    ]
    return {
        "devices": active,
        "revoked": revoked,
        "url": settings.mobile_public_url,
        "pairing_expires_at": _iso(max((row.expires_at for row in waiting), default=None)),
    }


@owner.get("")
def list_phones(session: Session = Depends(db_session)) -> dict:
    return {"data": listing(session)}


@owner.post("/pairing", status_code=201)
def new_pairing(session: Session = Depends(db_session)) -> dict:
    """A one-time code for a new device, with its QR. Shown once: only its hash is kept."""
    try:
        code, expires_at = create_pairing_code(session)
    except tokens.PepperMissing as error:
        raise HTTPException(503, str(error)) from None
    body = payload(code)
    log.info("mobile pairing code issued from the dashboard")
    return {
        "data": {
            "code": tokens.display_code(code),
            "url": settings.mobile_public_url,
            "expires_at": expires_at.isoformat(),
            "ttl_s": tokens.CODE_TTL_S,
            "qr_svg": qr_svg(body),
        }
    }


@owner.delete("/pairing", status_code=204)
def stop_pairing(session: Session = Depends(db_session)) -> None:
    cancel_pairing(session)


@owner.post("/{device_id}/revoke")
def revoke_phone(device_id: str, session: Session = Depends(db_session)) -> dict:
    device = session.get(MobileDevice, device_id)
    if device is None:
        raise HTTPException(404, "not_found")
    revoke(session, device, reason="dashboard")
    return {"data": listing(session)}
