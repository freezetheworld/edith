"""The Design node's routes (/api/v1/design). The page uploads, lists, connects and removes; the sanctuary MCP server
reads /claude (the images, for the lead only) and writes /plan. Image bytes are never logged."""

import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import Session

from app.agent import live_bus
from app.features.design import store
from app.features.orchestra.models import Mission
from app.foundation.db import get_session

router = APIRouter(prefix="/design", tags=["design"])


class ConnectBody(BaseModel):
    connected: bool


class PlanBody(BaseModel):
    text: str


def _mission(session: Session, mission_id: int) -> Mission:
    mission = session.get(Mission, mission_id)
    if mission is None:
        raise HTTPException(404, "No such mission.")
    return mission


def _publish(mission_id: int) -> None:
    """The page refetches the node on this (frontend: agent-events dispatches it as a mission change)."""
    live_bus.publish({"type": "orchestra", "kind": "design", "mission_id": mission_id})


def _state(mission_id: int) -> dict:
    data = store.load(mission_id)
    images = [
        {
            **{k: image[k] for k in ("id", "name", "mime", "size", "w", "h", "at")},
            "url": f"/api/v1/design/missions/{mission_id}/images/{image['id']}",
        }
        for image in data["images"]
    ]
    return {
        "connected": data["connected"],
        "images": images,
        "unseen": store.unseen(data),
        "plan": store.plan(mission_id),
        "plan_at": data["plan_at"],
    }


@router.get("/missions/{mission_id}")
def get_design(mission_id: int, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    return {"data": _state(mission_id)}


@router.put("/missions/{mission_id}")
def connect(mission_id: int, body: ConnectBody, session: Session = Depends(get_session)) -> dict:
    mission = _mission(session, mission_id)
    if body.connected and "claude" not in (mission.nodes or []):
        raise HTTPException(409, "Add the Claude node first; the Design node connects to it.")
    store.set_connected(mission_id, body.connected)
    _publish(mission_id)
    return {"data": _state(mission_id)}


@router.post("/missions/{mission_id}/images")
async def upload(mission_id: int, files: list[UploadFile] = File(...), session: Session = Depends(get_session)) -> dict:
    mission = _mission(session, mission_id)
    if "design" not in (mission.nodes or []):
        raise HTTPException(409, "This mission has no Design node; add it from the Nodes panel first.")
    added, refused = [], []
    for item in files:
        raw = await item.read(store.MAX_BYTES + 1)
        try:
            entry = await asyncio.to_thread(store.add, mission_id, item.filename or "", raw)
            added.append({**entry, "url": f"/api/v1/design/missions/{mission_id}/images/{entry['id']}"})
        except store.DesignError as exc:
            refused.append({"name": item.filename or "image", "reason": str(exc)})
    if added:
        _publish(mission_id)
    return {"data": {"added": added, "refused": refused}}


@router.get("/missions/{mission_id}/images/{image_id}")
def image(mission_id: int, image_id: str):
    found = store.file_of(mission_id, image_id)
    if found is None:
        raise HTTPException(404, "No such image.")
    path, mime = found
    # An image id never changes content, so the browser may keep it; nosniff keeps it an image.
    return FileResponse(
        path,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=86400, immutable", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/missions/{mission_id}/images/{image_id}")
def delete_image(mission_id: int, image_id: str, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    if not store.remove(mission_id, image_id):
        raise HTTPException(404, "No such image.")
    _publish(mission_id)
    return {"data": {"removed": image_id}}


@router.get("/missions/{mission_id}/claude")
async def for_claude(mission_id: int, start: int = 0, session: Session = Depends(get_session)) -> dict:
    """The lead's view (MCP design_refs): one page of images scaled for Claude. Nothing while the node is not connected."""
    _mission(session, mission_id)
    out = await asyncio.to_thread(store.for_claude, mission_id, start)
    _publish(mission_id)  # the node's "new for Claude" count changes
    return {"data": out}


@router.put("/missions/{mission_id}/plan")
def put_plan(mission_id: int, body: PlanBody, session: Session = Depends(get_session)) -> dict:
    _mission(session, mission_id)
    try:
        at = store.save_plan(mission_id, body.text)
    except store.DesignError as exc:
        raise HTTPException(422, str(exc)) from exc
    _publish(mission_id)
    return {"data": {"saved": True, "plan_at": at}}
