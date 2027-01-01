"""The Claude panel's API: the session and its turns, the owner talking to the same session EDITH uses, and (docs/50)
the chat's own Claude settings, a queue for messages sent while Claude works, interrupt/kill, past sessions with resume
and fork, and the folders the panel may offer."""

import base64
import binascii
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from app.agent import modes
from app.features.claude import accounts, accounts_api, engine, live, policy
from app.features.code import workspace
from app.foundation.db import get_session
from app.foundation.models import AgentSession

# The plugin mounts one router: the chat's Claude session here, plus the Claude accounts (docs/49).
router = APIRouter()
chat_router = APIRouter(prefix="/agent/sessions/{session_id}/claude", tags=["claude"])

IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_FOLDERS = 300


class Image(BaseModel):
    media_type: str
    data: str  # base64, no data: prefix


class SayBody(BaseModel):
    prompt: str
    images: list[Image] = []
    now: bool = False  # interrupt the running turn and send this next


class PrefsBody(BaseModel):
    model: str | None = None
    effort: str | None = None
    account: str | None = None
    tier: str | None = None
    plan: bool | None = None
    cwd: str | None = None
    add_dirs: list[str] | None = None


class ResumeBody(BaseModel):
    fork: bool = False


def _chat(session: Session, session_id: int) -> AgentSession:
    chat = session.get(AgentSession, session_id)
    if chat is None:
        raise HTTPException(404, "No such chat.")
    return chat


def _info(session_id: int, chat: AgentSession) -> dict:
    root = engine.root_chat(session_id)
    autonomy = modes.autonomy_for(chat)
    tier = engine.chat_tier(root, autonomy)
    info = engine.status(root, autonomy, tier)
    running = engine.running(root)
    chosen = engine.prefs(root)
    return {
        "root": root,
        "session": info["session"],
        "turns": engine.turns(root),
        "running": running,
        "can_say": autonomy != "read_only",
        "tier": tier,
        "model": info["model"],
        "cwd": info["cwd"],
        "total_cost_usd": info["total_cost_usd"],
        "prefs": chosen,
        "allowed_tiers": engine.allowed_tiers(autonomy),
        "efforts": list(policy.EFFORTS),
        "accounts": accounts.names(),
        "account": (info["session"] or {}).get("account") or engine.chat_account(root),
        "next_account": engine.chat_account(root),
        "workspace": str(workspace.root()),
        "queue": live.queued(root),
        "sessions": engine.sessions(root),
        "slash_commands": live.slash_commands.get(root) or live.DEFAULT_COMMANDS,
        "live_process": live.get(root) is not None,
    }


def _images(body: SayBody) -> list[dict]:
    if len(body.images) > MAX_IMAGES:
        raise HTTPException(422, f"At most {MAX_IMAGES} images per message.")
    out = []
    for image in body.images:
        if image.media_type not in IMAGE_TYPES:
            raise HTTPException(422, "Images must be PNG, JPEG, GIF or WebP.")
        try:
            size = len(base64.b64decode(image.data, validate=True))
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(422, "An image is not valid base64.") from exc
        if size > MAX_IMAGE_BYTES:
            raise HTTPException(422, "Each image must be 5 MB or less.")
        out.append({"media_type": image.media_type, "data": image.data})
    return out


@chat_router.get("")
def get_claude(session_id: int, session: Session = Depends(get_session)) -> dict:
    return {"data": _info(session_id, _chat(session, session_id))}


@chat_router.post("/say", status_code=202)
async def say(session_id: int, body: SayBody, session: Session = Depends(get_session)) -> dict:
    """Send the owner's message. While Claude is busy it waits in the queue (or, with `now`, interrupts the turn and
    goes first)."""
    chat = _chat(session, session_id)
    root = engine.root_chat(session_id)
    autonomy = modes.autonomy_for(chat)
    if autonomy == "read_only":
        raise HTTPException(403, "This chat is read-only, so Claude Code may not run.")
    prompt = (body.prompt or "").strip()
    images = _images(body)
    if not prompt and not images:
        raise HTTPException(422, "Give Claude a task.")

    async def run(item: live.Item) -> None:
        await engine.run(root, item.prompt, by="person", autonomy=autonomy, images=item.images or None)

    def busy() -> bool:
        return engine.is_running(root) or engine.lock(root).locked()

    was_busy = busy()
    item = live.enqueue(root, prompt, images, run, busy, first=body.now)
    if body.now and was_busy:
        await engine.stop(root)
    return {"data": {"started": not was_busy, "queued": was_busy, "id": item.id, "root": root}}


@chat_router.delete("/queue/{item_id}")
def unqueue(session_id: int, item_id: str, session: Session = Depends(get_session)) -> dict:
    _chat(session, session_id)
    if not live.remove(engine.root_chat(session_id), item_id):
        raise HTTPException(404, "That message already went to Claude.")
    return {"data": {"removed": item_id}}


@chat_router.post("/stop")
async def stop(session_id: int, session: Session = Depends(get_session)) -> dict:
    """Interrupt the running turn (the session and its process stay)."""
    _chat(session, session_id)
    return {"data": {"stopped": await engine.stop(engine.root_chat(session_id))}}


@chat_router.post("/kill")
async def kill(session_id: int, session: Session = Depends(get_session)) -> dict:
    """End the chat's Claude process outright; the next message resumes the session in a new one."""
    _chat(session, session_id)
    return {"data": {"killed": await engine.kill(engine.root_chat(session_id))}}


@chat_router.post("/new")
async def new_session(session_id: int, session: Session = Depends(get_session)) -> dict:
    _chat(session, session_id)
    root = engine.root_chat(session_id)
    if engine.is_running(root) or engine.lock(root).locked():
        raise HTTPException(409, "Claude is working; stop it before starting a new session.")
    await live.close(root)
    current = engine.prefs(root)
    return {
        "data": {"session": engine.new_session(root, current.get("model") or "", account=engine.chat_account(root))}
    }


@chat_router.put("/prefs")
async def put_prefs(session_id: int, body: PrefsBody, session: Session = Depends(get_session)) -> dict:
    """Change the chat's Claude settings. They apply from the next turn; a running turn is not touched."""
    chat = _chat(session, session_id)
    root = engine.root_chat(session_id)
    try:
        engine.save_prefs(root, body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"data": _info(session_id, chat)}


@chat_router.get("/sessions")
def list_sessions(session_id: int, session: Session = Depends(get_session)) -> dict:
    _chat(session, session_id)
    return {"data": engine.sessions(engine.root_chat(session_id))}


@chat_router.post("/sessions/{claude_session}/resume")
async def resume(
    session_id: int, claude_session: str, body: ResumeBody, session: Session = Depends(get_session)
) -> dict:
    """Continue an earlier session of this chat, or fork it (a new session starting from its history)."""
    chat = _chat(session, session_id)
    root = engine.root_chat(session_id)
    if engine.is_running(root) or engine.lock(root).locked():
        raise HTTPException(409, "Claude is working; stop it before switching sessions.")
    try:
        engine.resume_session(root, claude_session, fork=body.fork)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await live.close(root)
    return {"data": _info(session_id, chat)}


@chat_router.get("/folders")
def folders(session_id: int, path: str = "", session: Session = Depends(get_session)) -> dict:
    """The sub-folders of a folder inside the Agent workspace, for the folder picker."""
    _chat(session, session_id)
    try:
        here = engine.check_folder(path) or str(workspace.root().resolve())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    base = workspace.root().resolve()
    entries = []
    try:
        for child in sorted(Path(here).iterdir(), key=lambda p: p.name.lower()):
            if child.is_dir() and not child.name.startswith(".") and child.name not in workspace.DENY:
                entries.append({"name": child.name, "path": str(child)})
            if len(entries) >= MAX_FOLDERS:
                break
    except OSError as exc:
        raise HTTPException(422, f"Cannot read {here}: {exc.strerror}") from exc
    parent = str(Path(here).parent) if Path(here) != base else None
    return {"data": {"path": here, "parent": parent, "workspace": str(base), "folders": entries}}


router.include_router(chat_router)
router.include_router(accounts_api.router)
