"""Pairing from the desktop: make a code, see the devices, revoke one.

    cd backend
    uv run python -m app.features.mobile.cli pair --name "iPhone"
    uv run python -m app.features.mobile.cli devices
    uv run python -m app.features.mobile.cli revoke <device_id>

`pair` prints the code as XXXXX-XXXXX-XXXXX-XXXXX and, when `segno` is installed, the same thing as a QR the iPhone can scan. The QR
payload is `{"v":1,"u":"<public url>","c":"<code>"}`: the URL is `settings.mobile_public_url` (or `--url`), and it is the
tailnet-only dashboard, not a new port. The dashboard's Phones window (rail → phone) does the same without a terminal;
both go through devices.py, so a new code cancels any earlier unused one whichever made it.
"""

import argparse
import sys

from sqlmodel import Session, select

from app.features.mobile import tokens
from app.features.mobile.devices import create_pairing_code, payload
from app.features.mobile.devices import revoke as revoke_device
from app.features.mobile.models import MobileDevice
from app.foundation.db import engine, init_db


def _qr(text: str) -> str | None:
    """A scannable QR in the terminal, if segno is available. No QR is a lesser failure: the code can be typed."""
    try:
        import segno
    except ImportError:
        return None
    return segno.make(text, error="m").terminal(compact=True)


def pair(args: argparse.Namespace) -> int:
    init_db()
    with Session(engine) as session:
        try:
            code, _ = create_pairing_code(session)
        except tokens.PepperMissing as error:
            print(error, file=sys.stderr)
            return 1
    shown = tokens.display_code(code)
    who = f" for {args.name.strip()}" if args.name.strip() else ""
    print(f"Pairing code{who}: {shown}   (valid for {tokens.CODE_TTL_S // 60} minutes, single use)")
    print("The phone names itself when it pairs; this note is only for the terminal.")
    print(f"Payload:      {payload(code, args.url)}")
    qr = _qr(payload(code, args.url))
    if qr:
        print(qr)
    else:
        print("(no QR: install segno with `uv add segno`, or type the code in the app)")
    return 0


def devices(_: argparse.Namespace) -> int:
    init_db()
    with Session(engine) as session:
        rows = session.exec(select(MobileDevice).order_by(MobileDevice.created_at.desc())).all()
    if not rows:
        print("No paired devices.")
        return 0
    for row in rows:
        seen = row.last_seen_at.isoformat(timespec="minutes") if row.last_seen_at else "never"
        state = "revoked" if row.revoked_at else "active"
        print(f"{row.id}  {row.name:<24}  created {row.created_at.date()}  last seen {seen}  {state}")
    return 0


def revoke(args: argparse.Namespace) -> int:
    init_db()
    with Session(engine) as session:
        device = session.get(MobileDevice, args.device_id)
        if device is None:
            print(f"No device {args.device_id}.", file=sys.stderr)
            return 1
        revoke_device(session, device, reason="cli")  # also ends this process's streams and drops its push token
    print(f"Revoked {device.id} ({device.name}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.features.mobile.cli", description="Pair and revoke iPhones.")
    sub = parser.add_subparsers(dest="command", required=True)

    pairing = sub.add_parser("pair", help="print a one-time pairing code and QR")
    pairing.add_argument("--name", default="", help="a note for the device list (the phone sends its own name too)")
    pairing.add_argument("--url", default="", help="public URL the QR points at (default: settings.mobile_public_url)")
    pairing.set_defaults(handler=pair)

    listing = sub.add_parser("devices", help="list paired devices")
    listing.set_defaults(handler=devices)

    revoking = sub.add_parser("revoke", help="revoke a device by id")
    revoking.add_argument("device_id")
    revoking.set_defaults(handler=revoke)

    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
