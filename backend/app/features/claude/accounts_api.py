"""`/api/v1/claude/accounts`: the Settings page for Claude Code accounts (docs/49). The same operations as EDITH's
claude_* account tools. A login code arrives only in a POST body and is never logged or stored."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.features.claude import accounts

router = APIRouter(prefix="/claude/accounts", tags=["claude"])


class LoginBody(BaseModel):
    email: str = ""


class CodeBody(BaseModel):
    code: str


class OptionsBody(BaseModel):
    failover: bool


def _fail(exc: Exception) -> HTTPException:
    return HTTPException(422, str(exc))


@router.get("")
async def list_accounts() -> dict:
    return {"data": {"accounts": await accounts.all_status(), "active": accounts.active(), **accounts.options()}}


@router.post("/{name}/login")
async def login(name: str, body: LoginBody) -> dict:
    try:
        return {"data": await accounts.start_login(name, body.email)}
    except (accounts.AccountError, OSError) as exc:
        raise _fail(exc) from exc


@router.post("/{name}/code")
async def code(name: str, body: CodeBody) -> dict:
    try:
        return {"data": await accounts.finish_login(name, body.code)}
    except (accounts.AccountError, OSError) as exc:
        raise _fail(exc) from exc


@router.post("/{name}/cancel")
async def cancel(name: str) -> dict:
    try:
        return {"data": {"cancelled": await accounts.cancel_login(name)}}
    except accounts.AccountError as exc:
        raise _fail(exc) from exc


@router.post("/{name}/use")
async def use(name: str) -> dict:
    try:
        accounts.set_active(name)
        return {"data": await accounts.status(name)}
    except accounts.AccountError as exc:
        raise _fail(exc) from exc


@router.post("/{name}/logout")
async def logout(name: str) -> dict:
    try:
        return {"data": await accounts.logout(name)}
    except accounts.AccountError as exc:
        raise _fail(exc) from exc


@router.delete("/{name}")
async def remove(name: str) -> dict:
    try:
        await accounts.remove(name)
        return {"data": {"removed": name}}
    except accounts.AccountError as exc:
        raise _fail(exc) from exc


@router.put("/settings")
def put_settings(body: OptionsBody) -> dict:
    return {"data": accounts.set_options(body.failover)}
