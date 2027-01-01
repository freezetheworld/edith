from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from app.agent import live_bus as bus
from app.agent.serialize import announce_project, announce_session
from app.foundation.db import get_session
from app.foundation.models import AgentSession, Project, ProjectCreate, ProjectUpdate

router = APIRouter(prefix="/projects", tags=["projects"])


def _get(session: Session, project_id: int) -> Project:
    project = session.get(Project, project_id)
    if not project:
        raise HTTPException(404, "not_found")
    return project


@router.get("")
def list_projects(session: Session = Depends(get_session)) -> dict:
    return {"data": session.exec(select(Project).order_by(Project.name)).all()}


@router.post("", status_code=201)
def create_project(body: ProjectCreate, session: Session = Depends(get_session)) -> dict:
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Give the project a name.")
    project = Project(name=name[:60], instructions=body.instructions.strip())
    session.add(project)
    session.commit()
    session.refresh(project)
    announce_project(project)
    return {"data": project}


@router.patch("/{project_id}")
def update_project(project_id: int, body: ProjectUpdate, session: Session = Depends(get_session)) -> dict:
    project = _get(session, project_id)
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(422, "Give the project a name.")
        project.name = body.name.strip()[:60]
    if body.instructions is not None:
        project.instructions = body.instructions.strip()
    session.add(project)
    session.commit()
    session.refresh(project)
    announce_project(project)
    return {"data": project}


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: int, session: Session = Depends(get_session)) -> None:
    """Deleting a project never deletes its chats: they go back to the ungrouped list."""
    project = _get(session, project_id)
    freed = session.exec(select(AgentSession).where(AgentSession.project_id == project_id)).all()
    for chat in freed:
        chat.project_id = None
        session.add(chat)
    session.flush()
    session.delete(project)
    session.commit()
    bus.publish({"type": "project_deleted", "id": project_id})
    for chat in freed:
        session.refresh(chat)
        announce_session(chat)
