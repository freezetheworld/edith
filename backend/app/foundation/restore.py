"""Bring a backup back: the zip `GET /vault/export` writes, into this install's database and vault (docs/53 Phases 1, 9).

The export is open formats (Markdown vault, JSON memories and conversations), so this is the only code a restore needs.
It refuses a database that already holds chats or memories unless `into_non_empty=True`: a restore that merged two
lives into one would be worse than none.

    uv run python -m app.foundation.restore backup.zip [--vault DIR] [--force]
"""

import io
import json
import sys
import zipfile
from pathlib import Path

from sqlalchemy import text
from sqlmodel import Session, func, select

from app.foundation.db import engine, init_db
from app.foundation.models import AgentMessage, AgentSession, Memory

# Columns that point at rows the export does not carry (projects, custom modes): cleared rather than left dangling.
_DANGLING = ("project_id", "mode_id")


class NotEmpty(RuntimeError):
    pass


def _fields(model, data: dict) -> dict:
    known = set(model.model_fields)
    return {k: v for k, v in data.items() if k in known}


def restore(backup: bytes | str | Path, vault_dir: str | Path, *, into_non_empty: bool = False) -> dict:
    """Load a backup; returns what was restored, by kind."""
    raw = backup if isinstance(backup, bytes) else Path(backup).read_bytes()
    init_db()
    with Session(engine) as s:
        held = s.exec(select(func.count()).select_from(AgentSession)).one() + s.exec(
            select(func.count()).select_from(Memory)
        ).one()
    if held and not into_non_empty:
        raise NotEmpty(f"This database already holds {held} chats and memories; restore into an empty one.")
    counts = {"memories": 0, "chats": 0, "messages": 0, "vault_files": 0}
    vault = Path(vault_dir)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for name in z.namelist():
            if name.startswith("vault/") and not name.endswith("/"):
                rel = Path(name[len("vault/") :])
                if rel.is_absolute() or ".." in rel.parts:
                    continue  # a crafted zip must not write outside the vault
                out = vault / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(z.read(name))
                counts["vault_files"] += 1
        memories = json.loads(z.read("memories.json"))
        chats = json.loads(z.read("conversations.json"))
    with Session(engine) as s:
        for m in memories:
            s.add(Memory.model_validate(_fields(Memory, m)))
            counts["memories"] += 1
        s.flush()
        for chat in chats:
            messages = chat.pop("messages", [])
            data = _fields(AgentSession, chat)
            for key in _DANGLING:
                data.pop(key, None)
            s.add(AgentSession.model_validate(data))
            s.flush()
            for msg in messages:
                s.add(AgentMessage.model_validate({**_fields(AgentMessage, msg), "session_id": chat["id"]}))
                counts["messages"] += 1
            counts["chats"] += 1
        s.commit()
    with engine.begin() as conn:  # rows came with their ids: move each sequence past them
        for table in ("memory", "agentsession", "agentmessage"):
            conn.execute(
                text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE((SELECT MAX(id) FROM {table}), 0) + 1, false)")
            )
    return counts


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    from app.foundation.config import settings

    vault_arg = args[args.index("--vault") + 1] if "--vault" in args else settings.vault_dir
    print(json.dumps(restore(args[0], vault_arg, into_non_empty="--force" in args)))
