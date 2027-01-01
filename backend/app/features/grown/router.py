"""Grown panel endpoints: list detected growth candidates, render pack drafts, and approve one as a vault pack."""

from fastapi import APIRouter, HTTPException

from app.features.grown.detect import propose as detect_proposals
from app.features.grown.synthesize import pack_draft, render_pack_md
from app.features.learning.store import lessons
from app.foundation.models import Lesson

router = APIRouter(prefix="/grown", tags=["grown"])


def _lesson(id: int) -> Lesson:
    for row in lessons():
        if row.id == id:
            return row
    raise HTTPException(404, "No such lesson.")


@router.get("/proposals")
def proposals(limit: int = 8) -> dict:
    out = []
    for p in detect_proposals(limit):
        lesson = _lesson(p["lesson_id"])
        draft = pack_draft(lesson, p["tools"])
        p["draft"] = draft
        p["pack_md"] = render_pack_md(draft)
        out.append(p)
    return {"data": out}


@router.post("/{lesson_id}/approve")
def approve(lesson_id: int) -> dict:
    """The owner approves a draft: it is written as a vault pack through the same path pack_write uses."""
    from app.features.packs import author
    from app.features.packs import loader as packs

    proposal = next((p for p in detect_proposals() if p["lesson_id"] == lesson_id), None)
    if proposal is None:
        raise HTTPException(404, "No such proposal.")
    draft = pack_draft(_lesson(lesson_id), proposal["tools"])
    slug = draft["slug"]
    if not author.NAME.fullmatch(slug):
        raise HTTPException(422, "The draft's name is not a valid pack name; edit the lesson's slug first.")
    if slug in packs.builtin():
        raise HTTPException(409, f"{slug} is a built-in pack and cannot be replaced.")
    author.write_pack(slug, draft["summary"], draft["body"], draft["tools"])
    return {"data": {"pack": slug, "summary": draft["summary"], "tools": draft["tools"]}}
