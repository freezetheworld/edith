"""The dashboard's side of shared panels: read the arrangement, open, close or move a panel as the person, and read
back a panel the agent published (its content lives in the vault, so it can change)."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from app.features.panels import publish, state
from app.features.vault import store as vault
from app.foundation.db import get_session
from app.foundation.models import AgentSession

router = APIRouter(tags=["panels"])  # mounted from the manifest: one router, both halves

per_chat = APIRouter(prefix="/agent/sessions/{session_id}/panels")

custom = APIRouter(prefix="/agent/panels/custom")


class PanelRequest(BaseModel):
    panel: str = "*"
    action: str
    position: int | None = None
    columns: list[list[str]] | None = None  # for arrange: left to right, each column a stack of panel ids


def _chat(session: Session, session_id: int) -> None:
    if session.get(AgentSession, session_id) is None:
        raise HTTPException(404, "No such chat.")


@per_chat.get("")
def get_panels(session_id: int, session: Session = Depends(get_session)) -> dict:
    _chat(session, session_id)
    return {"data": state.read(session_id)}


@per_chat.post("")
def change_panel(session_id: int, body: PanelRequest, session: Session = Depends(get_session)) -> dict:
    _chat(session, session_id)
    if body.action in state.LAYOUT_ACTIONS:
        columns = None if body.action == "reset" else (body.columns or [])
        view, why = state.arrange(session_id, columns, state.PERSON)
    elif body.action in state.ACTIONS:
        view, why = state.request(session_id, body.panel, body.action, state.PERSON, position=body.position, asked=True)
    else:
        raise HTTPException(422, "action must be open, close, move, arrange or reset.")
    if why:
        raise HTTPException(422, why)
    return {"data": view}


@custom.get("/{panel_id}")
def get_custom_panel(panel_id: str) -> dict:
    """What a published panel shows: {kind, title, content}. A vault reference is read live, so the panel follows the note."""
    spec = publish.stored(publish.panel_id(panel_id))
    if spec is None:
        raise HTTPException(404, "No such panel.")
    content = spec["content"]
    if spec["kind"] == "markdown" and content.startswith("vault:"):
        try:
            content = vault.read(content.removeprefix("vault:"))
        except ValueError as exc:
            content = f"(the note is unreadable: {exc})"
    return {"data": {"kind": spec["kind"], "title": spec["title"], "content": content}}


router.include_router(per_chat)
router.include_router(custom)
