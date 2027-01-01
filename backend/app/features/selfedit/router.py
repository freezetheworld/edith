"""selfedit panel endpoints: list staged proposals and approve/reject them.

These back the frontend diff panel. Applying a proposal here goes through the
same write path as self_edit_apply (snapshot + atomic write), so the approval
gate and undo semantics are identical whether the owner says yes in the chat or
in the panel.
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.features.selfedit.store import SelfEditError, store
from app.features.selfedit.tools import apply_proposal_to_disk

router = APIRouter(prefix="/selfedit", tags=["selfedit"])


@router.get("/proposals")
def list_proposals(session_id: int) -> dict:
    return {"data": [_out(p) for p in store.list_pending(session_id)]}


def _out(p) -> dict:
    return {
        "id": p.id,
        "path": p.path,
        "summary": p.summary,
        "diff": p.diff,
        "status": p.status,
    }


class ProposeAction(BaseModel):
    session_id: int


class ApplyBody(BaseModel):
    session_id: int


@router.post("/{proposal_id}/apply")
def apply_proposal(proposal_id: str, body: ApplyBody) -> dict:
    prop = store.get(proposal_id)
    if not prop:
        raise HTTPException(404, "No such proposal.")
    if prop.session_id != body.session_id:
        raise HTTPException(403, "Proposal belongs to another session.")
    try:
        store.apply(proposal_id)
    except SelfEditError as exc:
        raise HTTPException(409, str(exc)) from exc
    result = apply_proposal_to_disk(prop, body.session_id)
    return {"data": {"ok": result.ok, "text": result.text, "diff": prop.diff}}  # the envelope the dashboard's api() reads


@router.post("/{proposal_id}/reject")
def reject_proposal(proposal_id: str, body: ProposeAction) -> dict:
    prop = store.get(proposal_id)
    if not prop:
        raise HTTPException(404, "No such proposal.")
    if prop.session_id != body.session_id:
        raise HTTPException(403, "Proposal belongs to another session.")
    store.reject(proposal_id)
    return {"data": {"ok": True, "text": "Rejected."}}
