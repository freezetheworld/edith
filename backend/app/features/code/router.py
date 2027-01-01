"""Settings for the code workspace: the one folder the code tools may read and write."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.features.code import workspace

router = APIRouter(prefix="/code", tags=["code"])


class WorkspaceBody(BaseModel):
    path: str


@router.get("/workspace")
def get_workspace() -> dict:
    return {"data": workspace.status()}


@router.put("/workspace")
def put_workspace(body: WorkspaceBody) -> dict:
    try:
        workspace.save(body.path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"data": workspace.status()}


@router.delete("/workspace")
def reset_workspace() -> dict:
    workspace.reset()
    return {"data": workspace.status()}
