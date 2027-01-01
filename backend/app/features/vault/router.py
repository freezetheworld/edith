import io
import json
import zipfile
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from sqlmodel import Session, select

from app.features.vault import store as vault
from app.foundation.db import get_session
from app.foundation.models import AgentMessage, AgentSession, Memory, MemoryCreate, MemoryUpdate, Meta, Provider

router = APIRouter(tags=["vault"])


class Text(BaseModel):
    text: str


class FileBody(BaseModel):
    path: str
    content: str


def _bad(exc: ValueError) -> HTTPException:
    return HTTPException(422, str(exc))


@router.get("/vault/charter")
def get_charter() -> dict:
    return {"data": {"text": vault.charter()}}


@router.put("/vault/charter")
def put_charter(body: Text) -> dict:
    if not body.text.strip():
        raise HTTPException(422, "The charter can't be empty.")
    vault.write(vault.CHARTER, body.text)
    return {"data": {"text": body.text}}


@router.get("/vault/files")
def files() -> dict:
    return {"data": vault.listing()}


@router.get("/vault/file")
def get_file(path: str) -> dict:
    try:
        return {"data": {"path": path, "content": vault.read(path)}}
    except ValueError as exc:
        raise _bad(exc) from exc


@router.put("/vault/file")
def put_file(body: FileBody) -> dict:
    try:
        vault.write(body.path, body.content)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"data": {"path": body.path}}


@router.delete("/vault/file", status_code=204)
def delete_file(path: str) -> None:
    try:
        vault.delete(path)
    except ValueError as exc:
        raise _bad(exc) from exc


@router.get("/vault/history")
def file_history(path: str) -> dict:
    try:
        return {"data": vault.history(path)}
    except ValueError as exc:
        raise _bad(exc) from exc


@router.get("/vault/version")
def file_version(path: str, rev: str) -> dict:
    try:
        return {"data": {"content": vault.version(path, rev)}}
    except ValueError as exc:
        raise _bad(exc) from exc


@router.get("/search")
def search(q: str, session: Session = Depends(get_session)) -> dict:
    """One search over chats, memories and vault files, for the command palette."""
    term = q.strip().lower()
    if len(term) < 2:
        return {"data": {"chats": [], "memories": [], "files": []}}
    like = f"%{term}%"
    chats: dict[int, dict] = {}
    for a in session.exec(select(AgentSession).where(AgentSession.title.ilike(like)).limit(6)).all():
        chats[a.id] = {"id": a.id, "title": a.title, "snippet": ""}
    hits = session.exec(
        select(AgentMessage)
        .where(AgentMessage.kind.in_(["user", "assistant"]), AgentMessage.content.ilike(like))
        .order_by(AgentMessage.id.desc())
        .limit(20)
    ).all()
    for m in hits:
        if m.session_id not in chats and len(chats) < 8:
            owner = session.get(AgentSession, m.session_id)
            at = m.content.lower().find(term)
            chats[m.session_id] = {
                "id": m.session_id,
                "title": owner.title if owner else "Chat",
                "snippet": m.content[max(0, at - 30) : at + 70].replace("\n", " "),
            }
    memories = session.exec(select(Memory).where(Memory.text.ilike(like)).limit(6)).all()
    files = []
    for f in vault.listing():
        try:
            body = vault.read(f)
        except ValueError:
            continue
        if term in f.lower() or term in body.lower():
            at = body.lower().find(term)
            files.append({"path": f, "snippet": body[max(0, at - 30) : at + 70].replace("\n", " ") if at >= 0 else ""})
        if len(files) >= 6:
            break
    return {
        "data": {
            "chats": list(chats.values()),
            "memories": [m.model_dump(mode="json") for m in memories],
            "files": files,
        }
    }


@router.get("/about")
def about(session: Session = Depends(get_session)) -> dict:
    last = session.get(Meta, "last_backup")
    providers = session.exec(select(Provider)).all()
    first = session.exec(select(AgentSession).order_by(AgentSession.id)).first()
    return {
        "data": {
            "has_provider": any(p.api_key_enc or "localhost" in p.base_url for p in providers),
            "charter_customized": vault.charter().strip() != vault.DEFAULT_CHARTER.strip(),
            "memories": len(session.exec(select(Memory)).all()),
            "vault_files": len(vault.listing()),
            "chats": len(session.exec(select(AgentSession)).all()),
            "last_backup": last.value if last else None,
            "backup_age_days": (datetime.now().astimezone() - datetime.fromisoformat(last.value)).days
            if last
            else None,
            "since": first.created_at.isoformat() if first else None,
        }
    }


@router.patch("/memories/{memory_id}")
def update_memory(memory_id: int, body: MemoryUpdate, session: Session = Depends(get_session)) -> dict:
    row = session.get(Memory, memory_id)
    if not row:
        raise HTTPException(404, "not_found")
    if body.text is not None and body.text.strip():
        row.text = body.text.strip()
    if body.kind in ("fact", "preference", "person", "lesson"):
        row.kind = body.kind
    if body.scope in ("owner", "environment"):
        row.scope = body.scope
    session.add(row)
    session.commit()
    session.refresh(row)
    return {"data": row}


@router.get("/memories/summary")
def memory_summary(session: Session = Depends(get_session)) -> dict:
    """How full each memory store is: what the owner sees as the budget bars on the Memory page."""
    from app.features.memory.remember import BUDGET, SCOPES, used

    return {"data": {s: {"used": used(session, s), "budget": BUDGET[s](), "count": len(session.exec(select(Memory).where(Memory.scope == s)).all())} for s in SCOPES}}


@router.get("/memories")
def list_memories(session: Session = Depends(get_session)) -> dict:
    return {"data": session.exec(select(Memory).order_by(Memory.id.desc())).all()}


@router.post("/memories", status_code=201)
def add_memory(body: MemoryCreate, session: Session = Depends(get_session)) -> dict:
    if not body.text.strip():
        raise HTTPException(422, "Write what to remember.")
    row = Memory(
        text=body.text.strip(),
        kind=body.kind if body.kind in ("fact", "preference", "person", "lesson") else "fact",
        scope=body.scope if body.scope in ("owner", "environment") else "owner",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return {"data": row}


@router.delete("/memories/{memory_id}", status_code=204)
def delete_memory(memory_id: int, session: Session = Depends(get_session)) -> None:
    row = session.get(Memory, memory_id)
    if not row:
        raise HTTPException(404, "not_found")
    session.delete(row)
    session.commit()


@router.get("/vault/export")
def export(session: Session = Depends(get_session)) -> Response:
    """Everything that makes this agent itself, in open formats: the vault, memories and conversations."""
    buffer = io.BytesIO()
    base = vault.root()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for path in base.rglob("*"):
            if path.is_file():
                z.write(path, f"vault/{path.relative_to(base)}")
        z.writestr(
            "memories.json",
            json.dumps([m.model_dump(mode="json") for m in session.exec(select(Memory)).all()], indent=2),
        )
        chats = []
        for a in session.exec(select(AgentSession)).all():
            rows = session.exec(
                select(AgentMessage).where(AgentMessage.session_id == a.id).order_by(AgentMessage.id)
            ).all()
            chats.append(
                {
                    **a.model_dump(mode="json"),
                    "messages": [
                        {k: v for k, v in m.model_dump(mode="json").items() if k != "session_id"} for m in rows
                    ],
                }
            )
        z.writestr("conversations.json", json.dumps(chats, indent=2))
        z.writestr(
            "README.txt",
            "Sanctuary backup. vault/ is plain markdown (open it in any editor). memories.json and conversations.json are JSON.\n",
        )
    session.merge(Meta(key="last_backup", value=datetime.now().astimezone().isoformat()))
    session.commit()
    name = f"sanctuary-backup-{datetime.now():%Y-%m-%d}.zip"
    return Response(
        buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
