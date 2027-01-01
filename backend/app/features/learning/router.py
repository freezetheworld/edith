"""The Learning page's data and the owner's controls: keep, edit, reject, delete, and a review on demand."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, col, select

from app.features.learning import review, store
from app.foundation.db import get_session
from app.foundation.models import Incident, Lesson

router = APIRouter(prefix="/learning", tags=["learning"])


class LessonEdit(BaseModel):
    text: str
    why: str | None = None


def _out(lesson: Lesson) -> dict:
    return {
        **lesson.model_dump(mode="json"),
        "text": store.text_of(lesson),
    }


@router.get("/lessons")
def lessons(session: Session = Depends(get_session)) -> dict:
    rows = list(session.exec(select(Lesson).order_by(col(Lesson.id).desc())).all())
    return {"data": [_out(row) for row in rows]}


@router.get("/incidents")
def incidents(limit: int = 100, session: Session = Depends(get_session)) -> dict:
    rows = list(session.exec(select(Incident).order_by(col(Incident.id).desc()).limit(min(limit, 500))).all())
    return {"data": [row.model_dump(mode="json") for row in rows]}


@router.patch("/lessons/{lesson_id}")
def edit(lesson_id: int, body: LessonEdit) -> dict:
    try:
        return {"data": _out(store.edit(lesson_id, body.text, body.why))}
    except KeyError as exc:
        raise HTTPException(404, "lesson_not_found") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/lessons/{lesson_id}/keep")
def keep(lesson_id: int) -> dict:
    try:
        return {"data": _out(store.set_state(lesson_id, "active"))}
    except KeyError as exc:
        raise HTTPException(404, "lesson_not_found") from exc


@router.post("/lessons/{lesson_id}/reject")
def reject(lesson_id: int) -> dict:
    try:
        return {"data": _out(store.set_state(lesson_id, "rejected", reject=True))}
    except KeyError as exc:
        raise HTTPException(404, "lesson_not_found") from exc
    except PermissionError as exc:
        raise HTTPException(409, "An owner-written lesson stays until you delete it.") from exc


@router.delete("/lessons/{lesson_id}", status_code=204)
def remove(lesson_id: int) -> None:
    try:
        store.remove(lesson_id)
    except KeyError as exc:
        raise HTTPException(404, "lesson_not_found") from exc


@router.post("/review")
async def review_now() -> dict:
    """Run one review immediately, so the owner does not have to wait for the idle tick."""
    result = await review.review_once()
    if result is None:
        return {"data": {"ok": True, "result": "nothing due"}}
    if isinstance(result, str):
        return {"data": {"ok": True, "result": result}}
    return {"data": {"ok": True, "result": "learned", "lesson": _out(result)}}
