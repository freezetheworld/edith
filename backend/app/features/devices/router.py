"""Settings → Devices: the machines EDITH may SSH into, EDITH's own public key, and the Android devices adb can see.

Passwords are write-only: stored encrypted, never returned.
"""

import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app.features.devices.adb import kit as adbkit
from app.features.devices.ssh import kit as sshkit
from app.foundation.db import get_session
from app.foundation.models import SshHost
from app.providers import client as providers

router = APIRouter(prefix="/devices", tags=["devices"])


class HostIn(BaseModel):
    alias: str
    host: str
    port: int = 22
    username: str
    auth: str = "key"
    password: str = ""
    identity_file: str = ""
    jump: str = ""
    auto_approve: bool = False
    note: str = ""


class HostPatch(BaseModel):
    alias: str | None = None
    host: str | None = None
    port: int | None = None
    username: str | None = None
    auth: str | None = None
    password: str | None = None  # "" keeps the saved one
    identity_file: str | None = None
    jump: str | None = None
    auto_approve: bool | None = None
    note: str | None = None


def _out(h: SshHost) -> dict:
    data = h.model_dump(exclude={"password_enc"})
    data["has_password"] = bool(h.password_enc)
    return data


def _check(alias: str, host: str, port: int, username: str, auth: str) -> None:
    try:
        sshkit.validate_host(alias, host, port, username, auth)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _get(session: Session, host_id: int) -> SshHost:
    row = session.get(SshHost, host_id)
    if not row:
        raise HTTPException(404, "not_found")
    return row


@router.get("/ssh")
async def list_hosts(session: Session = Depends(get_session)) -> dict:
    public = await sshkit.ensure_identity()
    rows = session.exec(select(SshHost).order_by(SshHost.alias)).all()
    return {
        "data": {
            "hosts": [_out(r) for r in rows],
            "public_key": public,
            "key_path": str(sshkit.key_path()),
            "keys": sshkit.list_keys(),
        }
    }


class NewKey(BaseModel):
    name: str


@router.post("/ssh/keys", status_code=201)
async def create_key(body: NewKey) -> dict:
    """Make a named key pair; only the public half is returned."""
    try:
        public = await sshkit.new_key(body.name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"data": {"name": body.name.strip().lower(), "public_key": public}}


@router.post("/ssh", status_code=201)
def create_host(body: HostIn, session: Session = Depends(get_session)) -> dict:
    _check(body.alias, body.host, body.port, body.username, body.auth)
    if session.exec(select(SshHost).where(SshHost.alias == body.alias)).first():
        raise HTTPException(409, "A host with this name already exists.")
    if body.auth == "password" and not body.password:
        raise HTTPException(422, "Enter the password, or use key authentication.")
    row = SshHost(
        alias=body.alias,
        host=body.host,
        port=body.port,
        username=body.username,
        auth=body.auth,
        password_enc=providers.encrypt(body.password) if body.password else "",
        identity_file=body.identity_file.strip(),
        jump=body.jump.strip(),
        auto_approve=body.auto_approve,
        note=body.note.strip(),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return {"data": _out(row)}


@router.patch("/ssh/{host_id}")
def update_host(host_id: int, body: HostPatch, session: Session = Depends(get_session)) -> dict:
    row = _get(session, host_id)
    patch = body.model_dump(exclude_unset=True)
    password = patch.pop("password", None)
    merged = {
        "alias": row.alias,
        "host": row.host,
        "port": row.port,
        "username": row.username,
        "auth": row.auth,
        **{k: v for k, v in patch.items() if k in ("alias", "host", "port", "username", "auth")},
    }
    _check(**merged)
    if merged["alias"] != row.alias and session.exec(select(SshHost).where(SshHost.alias == merged["alias"])).first():
        raise HTTPException(409, "A host with this name already exists.")
    for key, value in patch.items():
        setattr(row, key, value.strip() if isinstance(value, str) else value)
    if password:
        row.password_enc = providers.encrypt(password)
    if row.auth == "password" and not row.password_enc:
        raise HTTPException(422, "Enter the password, or use key authentication.")
    session.add(row)
    session.commit()
    session.refresh(row)
    return {"data": _out(row)}


@router.delete("/ssh/{host_id}", status_code=204)
def delete_host(host_id: int, session: Session = Depends(get_session)) -> None:
    session.delete(_get(session, host_id))
    session.commit()


@router.post("/ssh/{host_id}/test")
async def test_host(host_id: int, session: Session = Depends(get_session)) -> dict:
    """Log in and run `echo`. If the host's key is not trusted yet, say so and offer its fingerprints."""
    alias = _get(session, host_id).alias
    target = sshkit.resolve(alias)
    res = await sshkit.run(target, "echo sanctuary-ok", 15)
    out = {
        "ok": res.code == 0 and not res.kind and "sanctuary-ok" in res.out,
        "kind": res.kind,
        "hint": res.hint,
        "secs": round(res.secs, 2),
        "detail": res.err.strip()[:300],
        "fingerprints": [],
    }
    if res.kind == "hostkey":
        out["fingerprints"] = [
            {"type": k["type"], "fingerprint": k["fingerprint"]} for k in await sshkit.scan_keys(target)
        ]
    return {"data": out}


class Trust(BaseModel):
    fingerprint: str


@router.post("/ssh/{host_id}/trust")
async def trust_host(host_id: int, body: Trust, session: Session = Depends(get_session)) -> dict:
    target = sshkit.resolve(_get(session, host_id).alias)
    try:
        trusted = await sshkit.trust(target, body.fingerprint)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"data": {"trusted": trusted}}


@router.get("/adb")
async def adb_list() -> dict:
    return {"data": await adbkit.devices()}


class Address(BaseModel):
    address: str


@router.post("/adb/connect")
async def adb_connect(body: Address) -> dict:
    address = body.address.strip()
    if not re.match(r"^[A-Za-z0-9_.\-\[\]:]+:\d{1,5}$", address):
        raise HTTPException(422, "Use host:port, for example 192.168.0.214:5555.")
    res = await adbkit.connect(address)
    text = (res.text or res.err).strip()
    return {
        "data": {
            "ok": res.code == 0
            and "connected" in text.lower()
            and "cannot" not in text.lower()
            and "failed" not in text.lower(),
            "message": text[:300],
        }
    }


@router.post("/adb/disconnect")
async def adb_disconnect(body: Address) -> dict:
    res = await adbkit.disconnect(body.address.strip())
    return {"data": {"ok": res.code == 0, "message": (res.text or res.err).strip()[:300]}}
