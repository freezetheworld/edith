"""Who is calling the phone facade: the device token check, and the lockout that makes guessing a pairing code useless.

`require_device` is the only auth the phone has, so it is deliberately blunt: a bearer token, the device id repeated in a
header, a constant-time compare against the stored HMAC, a revoked device refused, and `last_seen_at` written at most once
a minute (a chat screen would otherwise write a row on every poll).

`client_ip` follows the old gateway's `remoteIP`: forwarded headers are believed only when the peer is the loopback proxy,
because anything on the tailnet can set them otherwise.
"""

import ipaddress
import logging
import time
from datetime import UTC, datetime, timedelta

from fastapi import Header, HTTPException, Request
from sqlmodel import Session

from app.features.mobile import tokens
from app.features.mobile.models import MobileDevice
from app.foundation.db import engine

log = logging.getLogger("sanctuary.mobile")

MAX_FAILURES = 5
WINDOW_S = 600  # failures are counted over ten minutes
LOCK_S = 600  # and a locked address stays locked for ten
LAST_SEEN_EVERY_S = 60

_failures: dict[str, list[float]] = {}
_locked_until: dict[str, float] = {}


def client_ip(request: Request) -> str:
    """The address to rate-limit. A forwarded header is only read when the socket peer is loopback (the Next proxy)."""
    peer = request.client.host if request.client else ""
    try:
        loopback = ipaddress.ip_address(peer).is_loopback
    except ValueError:  # TestClient's "testclient" and anything else that is not an address
        loopback = False
    if loopback:
        real = (request.headers.get("x-real-ip") or "").strip()
        if real:
            return real
        forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return peer or "unknown"


def locked(ip: str, now: float | None = None) -> bool:
    moment = time.monotonic() if now is None else now
    until = _locked_until.get(ip)
    if until is None:
        return False
    if until <= moment:
        _locked_until.pop(ip, None)
        _failures.pop(ip, None)
        return False
    return True


def record_failure(ip: str) -> None:
    moment = time.monotonic()
    recent = [t for t in _failures.get(ip, []) if t > moment - WINDOW_S]
    recent.append(moment)
    _failures[ip] = recent
    if len(recent) >= MAX_FAILURES:
        _locked_until[ip] = moment + LOCK_S
        log.warning("mobile pairing locked out ip=%s after %d failures", ip, len(recent))


def clear_failures(ip: str) -> None:
    _failures.pop(ip, None)
    _locked_until.pop(ip, None)


def reset_limits() -> None:
    """Tests start from a clean slate; nothing in the app calls this."""
    _failures.clear()
    _locked_until.clear()


def _stale(device: MobileDevice, now: datetime) -> bool:
    seen = device.last_seen_at
    if seen is None:
        return True
    if seen.tzinfo is None:  # Postgres hands back naive datetimes for a timezone-naive column
        seen = seen.replace(tzinfo=UTC)
    return now - seen > timedelta(seconds=LAST_SEEN_EVERY_S)


def require_device(
    authorization: str | None = Header(default=None),
    x_edith_device: str | None = Header(default=None),
) -> MobileDevice:
    """FastAPI dependency for every facade route except POST /pair. Any failure is a bare 401: a probe learns nothing."""
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    device_id = (x_edith_device or "").strip()
    if not supplied or not device_id:
        log.info("mobile auth refused device=%s ip=? reason=missing", device_id or "-")
        raise HTTPException(401, "unauthenticated")
    with Session(engine) as session:
        device = session.get(MobileDevice, device_id)
        if device is None or device.revoked_at is not None:
            log.info("mobile auth refused device=%s reason=unknown_or_revoked", device_id)
            raise HTTPException(401, "unauthenticated")
        if not tokens.constant_time_equal(device.token_hash, tokens.token_hash(supplied)):
            log.info("mobile auth refused device=%s reason=bad_token", device_id)
            raise HTTPException(401, "unauthenticated")
        now = datetime.now(UTC)
        if _stale(device, now):
            device.last_seen_at = now
            session.add(device)
            session.commit()
            session.refresh(device)
    return device


def device_active(device_id: str) -> bool:
    """The event stream's between-pings check: a revoked phone's stream ends even if nothing is being published."""
    with Session(engine) as session:
        device = session.get(MobileDevice, device_id)
        return bool(device and device.revoked_at is None)
