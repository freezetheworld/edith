"""`/api/v1/mobile/*`: the whole contract an iPhone has with Sanctuary, and nothing else.

The phone never calls the dashboard's routes. That is what keeps this small enough to audit: the routes below, one of them
open (pairing), each backed by the same function the dashboard uses rather than a copy of its logic. Nothing here reaches
providers, settings, plugins, the vault, the shell or the filesystem.

Reads return `{"data": ...}` and errors `{"error": {"code", "message"}}`, exactly like the rest of the API (main.py's
HTTPException handler does the envelope, so raising HTTPException is enough).
"""

import logging
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import update
from sqlmodel import Session, select

from app.agent.serialize import session_out
from app.api import agent as agent_api
from app.features.mobile import browser as mobile_browser
from app.features.mobile import devices as mobile_devices
from app.features.mobile import events as mobile_events
from app.features.mobile import push as mobile_push
from app.features.mobile import tokens
from app.features.mobile.auth import clear_failures, client_ip, locked, record_failure, require_device
from app.features.mobile.models import MobileDevice, MobilePairingCode
from app.features.panels import router as panels_router
from app.features.panels import state as panels_state
from app.features.schedule import router as schedule_router
from app.features.terminals import router as terminals_router
from app.features.web import router as web_router
from app.foundation.db import get_session as db_session
from app.foundation.models import AgentMessage, AgentSession, MessageCreate, Provider, SessionCreate, SessionUpdate
from app.providers import client as providers_client
from app.providers import data_policy, keys, opencode_auth

log = logging.getLogger("sanctuary.mobile")

router = APIRouter(prefix="/mobile", tags=["mobile"])


class PairBody(BaseModel):
    code: str
    device_name: str = ""


class PanelBody(BaseModel):
    panel: str
    action: str


class Decision(BaseModel):
    approve: bool


class ModelBody(BaseModel):
    provider_id: int | None = None  # null = Auto: the router picks
    model: str = ""  # empty = the provider's default model


class PushBody(BaseModel):
    token: str
    environment: str = "production"


def clean_name(raw: str) -> str:
    """One line, no control characters, at most 100 characters; a phone that sends nothing gets a plain name."""
    text = " ".join(str(raw or "").split())
    text = "".join(ch for ch in text if ch.isprintable())
    return (text or "iPhone")[:100]


def _chat(session: Session, session_id: int) -> AgentSession:
    agent = session.get(AgentSession, session_id)
    if agent is None:
        raise HTTPException(404, "not_found")
    return agent


@router.post("/pair", status_code=201)
def pair(body: PairBody, request: Request, session: Session = Depends(db_session)) -> dict:
    """Redeem a pairing code for a device token. Single-use even under a race: the claim is one conditional UPDATE."""
    ip = client_ip(request)
    if locked(ip):
        log.warning("mobile pairing refused ip=%s reason=locked_out", ip)
        raise HTTPException(429, "Too many failed attempts. Try again later.")

    try:
        digest = tokens.code_hash(body.code)
    except tokens.PepperMissing:
        log.warning("mobile pairing refused: no pepper configured (set SANCTUARY_MOBILE_TOKEN_PEPPER)")
        raise HTTPException(503, "Pairing is not set up on this server yet.") from None
    now = datetime.now(UTC)
    # One statement claims the code: two phones racing cannot both find `used_at IS NULL`.
    claimed = session.execute(
        update(MobilePairingCode)
        .where(
            MobilePairingCode.code_hash == digest,
            MobilePairingCode.used_at.is_(None),
            MobilePairingCode.expires_at > now,
        )
        .values(used_at=now)
    )
    if claimed.rowcount != 1:
        record_failure(ip)
        log.info("mobile pairing failed ip=%s reason=bad_used_or_expired_code", ip)
        raise HTTPException(401, "That pairing code is not valid, has been used, or has expired.")

    device_id = uuid4().hex
    token = tokens.new_token()
    device = MobileDevice(id=device_id, name=clean_name(body.device_name), token_hash=tokens.token_hash(token))
    session.add(device)
    session.commit()
    clear_failures(ip)
    log.info("mobile paired device=%s ip=%s", device_id, ip)
    return {"data": {"device_id": device_id, "token": token, "name": device.name}}


@router.get("/me")
def me(device: MobileDevice = Depends(require_device)) -> dict:
    return {"data": {"device_id": device.id, "name": device.name, "created_at": device.created_at.isoformat()}}


@router.delete("/me", status_code=204)
def unpair(device: MobileDevice = Depends(require_device), session: Session = Depends(db_session)) -> None:
    """Self-unpair. Ends this device's event streams in this process as well as revoking the row."""
    row = session.get(MobileDevice, device.id)
    if row is not None:
        mobile_devices.revoke(session, row, reason="self_unpair")


@router.put("/push", status_code=204)
def register_push(body: PushBody, device: MobileDevice = Depends(require_device)) -> None:
    """This phone's APNs token (hex). Registering again replaces it. Pushes go only to a phone with no open stream."""
    try:
        mobile_push.save_token(device.id, body.token, body.environment)
    except ValueError:
        raise HTTPException(422, "not_a_push_token") from None


@router.delete("/push", status_code=204)
def unregister_push(device: MobileDevice = Depends(require_device)) -> None:
    mobile_push.forget_token(device.id)


@router.get("/sessions")
def list_sessions(session: Session = Depends(db_session), device: MobileDevice = Depends(require_device)) -> dict:
    """Top-level chats the owner had: a crew member's chat (`parent_id`) belongs to its parent, and a scheduled run's
    chat lives under Schedule (`GET /mobile/schedules`), not among the conversations."""
    rows = agent_api.list_sessions(session=session)["data"]
    runs = scheduled_run_ids(session)
    return {"data": [row for row in rows if not row.get("parent_id") and row.get("id") not in runs]}


def scheduled_run_ids(session: Session) -> set[int]:
    """Every chat the scheduler started: the ones whose notice names a job (agent/scheduler.py)."""
    return {
        row.session_id
        for row in session.exec(
            select(AgentMessage).where(
                AgentMessage.kind == "notice", AgentMessage.content.like("Scheduled run of job %")
            )
        ).all()
    }


@router.post("/sessions", status_code=201)
def create_session(
    body: SessionCreate | None = None,
    session: Session = Depends(db_session),
    device: MobileDevice = Depends(require_device),
) -> dict:
    """A new chat with the same defaults the dashboard's New chat uses (the mode, autonomy and crew the owner last chose)."""
    return agent_api.create_session(body=body or SessionCreate(), session=session)


@router.get("/sessions/{session_id}")
def chat_detail(
    session_id: int,
    limit: int = 60,
    before: int | None = None,
    session: Session = Depends(db_session),
    device: MobileDevice = Depends(require_device),
) -> dict:
    """The newest page of messages (or the page before message id `before`), oldest first."""
    return agent_api.get_session_detail(
        session_id=session_id, limit=max(1, min(limit, 200)), before=before, session=session
    )


@router.post("/sessions/{session_id}/messages", status_code=201)
def send_message(
    session_id: int,
    body: MessageCreate,
    session: Session = Depends(db_session),
    device: MobileDevice = Depends(require_device),
) -> dict:
    """Send, or steer/redirect/queue while EDITH works. Commands are plain text; the server parses them."""
    return agent_api.send_message(session_id=session_id, body=body, session=session)


@router.post("/sessions/{session_id}/stop")
def stop_session(
    session_id: int, session: Session = Depends(db_session), device: MobileDevice = Depends(require_device)
) -> dict:
    result = agent_api.stop_session(session_id=session_id, session=session)
    agent = result["data"]
    return {"data": agent if isinstance(agent, dict) else session_out(agent)}


@router.post("/sessions/{session_id}/approvals/{message_id}")
def decide_approval(
    session_id: int,
    message_id: int,
    body: Decision,
    session: Session = Depends(db_session),
    device: MobileDevice = Depends(require_device),
) -> dict:
    return agent_api.decide_approval(
        session_id=session_id, message_id=message_id, body=Decision(approve=body.approve), session=session
    )


@router.get("/sessions/{session_id}/activity")
def activity(
    session_id: int, session: Session = Depends(db_session), device: MobileDevice = Depends(require_device)
) -> dict:
    return agent_api.session_activity(session_id=session_id, crew=False, session=session)


@router.get("/sessions/{session_id}/panels")
def get_panels(
    session_id: int, session: Session = Depends(db_session), device: MobileDevice = Depends(require_device)
) -> dict:
    _chat(session, session_id)
    return {"data": panels_state.read(session_id)}


@router.post("/sessions/{session_id}/panels")
def change_panel(
    session_id: int,
    body: PanelBody,
    session: Session = Depends(db_session),
    device: MobileDevice = Depends(require_device),
) -> dict:
    """The person's own choice, always: open or close only. Moving and arranging are a desktop concern."""
    _chat(session, session_id)
    if body.action not in ("open", "close"):
        raise HTTPException(422, "action must be open or close.")
    view, why = panels_state.request(session_id, body.panel, body.action, panels_state.PERSON, asked=True)
    if why:
        raise HTTPException(422, why)
    return {"data": view}


@router.get("/panels/custom/{panel_id}")
def get_custom_panel(panel_id: str, device: MobileDevice = Depends(require_device)) -> dict:
    """A panel the agent published: markdown (vault notes already resolved), table rows, an allowlisted page or HTML."""
    return panels_router.get_custom_panel(panel_id)


@router.get("/sessions/{session_id}/terminals")
def get_terminals(
    session_id: int, session: Session = Depends(db_session), device: MobileDevice = Depends(require_device)
) -> dict:
    return terminals_router.get_terminals(session_id=session_id, session=session)


@router.get("/models")
async def models(session: Session = Depends(db_session), device: MobileDevice = Depends(require_device)) -> dict:
    """The model picker: every provider by name with the models it can serve. Never a key, a key hint or a base URL."""
    providers = list(session.exec(select(Provider).order_by(Provider.id)).all())
    listed = await providers_client.models_for_all(providers)
    out = []
    for p in providers:
        found = listed.get(p.id, {})
        out.append(
            {
                "id": p.id,
                "name": p.name,
                "plan": p.plan,
                "is_default": p.is_default,
                "default_model": p.default_model,
                "usable": bool(keys.all_keys(p)) or opencode_auth.uses_login(p.base_url),
                "models": found.get("models", []),
                "error": found.get("error"),
                "trains_on_prompts": bool(data_policy.provider_flag(p.base_url)),
                "flagged": found.get("flagged", {}),
            }
        )
    return {"data": out}


@router.put("/sessions/{session_id}/model")
def set_model(
    session_id: int,
    body: ModelBody,
    session: Session = Depends(db_session),
    device: MobileDevice = Depends(require_device),
) -> dict:
    """Pick who answers this chat, as the dashboard's model popup does: a provider and a model, or Auto (both empty)."""
    _chat(session, session_id)
    if body.provider_id is not None and session.get(Provider, body.provider_id) is None:
        raise HTTPException(422, "That provider does not exist.")
    change = SessionUpdate(provider_id=body.provider_id, model=body.model.strip()[:200])
    return agent_api.update_session(session_id=session_id, body=change, remember_default=False, session=session)


@router.get("/commands")
def list_commands(device: MobileDevice = Depends(require_device)) -> dict:
    """The slash commands, for the phone's palette. Running one is just sending its text as a message."""
    return agent_api.list_commands()


@router.get("/web/favicon")
async def favicon(domain: str, device: MobileDevice = Depends(require_device)):
    """The Sources panel's icons, fetched and cached by the backend so the phone never talks to arbitrary sites itself."""
    return await web_router.favicon(domain)


router.include_router(mobile_events.router)
router.include_router(mobile_browser.router)

# What FEATURE.toml mounts: the phone's facade (device token, /mobile) and the owner's Phones window (dashboard token,
# /phones). They share a plugin, not a credential.
routes = APIRouter()
routes.include_router(router)
routes.include_router(mobile_devices.owner)


@router.get("/schedules")
def schedules(device: MobileDevice = Depends(require_device)) -> dict:
    """Schedule on the phone: every job (what it does, when it fires next) and every run, newest first. Read-only:
    pausing or cancelling a job stays a desktop or chat action."""
    return schedule_router.overview()


@router.get("/schedules/runs/{session_id}")
def schedule_run(session_id: int, device: MobileDevice = Depends(require_device)) -> dict:
    """One run in full: what fired, each step it took, and what EDITH answered."""
    return schedule_router.run_detail(session_id)
