"""The folder the code tools work in, changeable at runtime from Settings → Agent workspace.

`settings.code_root` is the startup default (the owner's Desktop). A value saved in the `meta` table wins, so changing
the workspace does not need a restart and survives one. Paths are still checked by `codekit.guard`: nothing outside the
chosen folder, no secrets folders, no `.env` files.

A background task may work in its own folder: `with scoped(path):` makes that folder the root for every code tool in
the task, including tasks it starts with `asyncio.create_task`. The orchestra's agents use this to work in their own
git worktree, so a child can never read or write the main checkout.
"""

import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from sqlmodel import Session

from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import Meta

KEY = "code_root"
HOME = Path.home()
DESKTOP = HOME / "Desktop"
# Never use a folder that is made of credentials or version-control internals as the workspace root.
DENY = {".ssh", ".gnupg", ".password-store", ".aws", ".kube", ".git"}

_scoped: ContextVar[Path | None] = ContextVar("workspace_scoped", default=None)
# Session id → the folder that session works in, for callers without a context (an HTTP route, a bus event).
TASK_ROOTS: dict[int, Path] = {}


@contextmanager
def scoped(path: Path):
    """Run this task with `path` as the workspace root. The context flows into tasks this one creates."""
    token = _scoped.set(path.resolve())
    try:
        yield
    finally:
        _scoped.reset(token)


def _stored() -> str | None:
    try:
        with Session(engine) as s:
            row = s.get(Meta, KEY)
            return row.value if row else None
    except Exception:  # a database that is not ready yet must not take the code tools down
        return None


def root(session_id: int | None = None) -> Path:
    if (p := _scoped.get()) is not None:
        return p
    if session_id is not None and (task := TASK_ROOTS.get(session_id)) is not None:
        return task
    # A turn started later (a message, a resume) runs on the runner's queue worker, outside the task's scoped() block.
    from app.agent.types import RUNNING_CHAT

    if (chat := RUNNING_CHAT.get()) is not None and (task := TASK_ROOTS.get(chat)) is not None:
        return task
    raw = _stored() or settings.code_root
    try:
        path = Path(raw).expanduser().resolve()
        if raw == settings.code_root:  # a server or CI runner has no ~/Desktop, and nothing can start in a missing folder
            path.mkdir(parents=True, exist_ok=True)
        return path
    except (OSError, RuntimeError):
        return DESKTOP.resolve()


def status() -> dict:
    p = root()
    return {
        "root": str(p),
        "exists": p.is_dir(),
        "writable": p.is_dir() and os.access(p, os.W_OK),
        "default": str(DESKTOP),
        "home": str(HOME),
        "can_reset": _stored() is not None,
    }


def save(value: str) -> Path:
    """Set the workspace root. Raises ValueError with a sentence the person can act on."""
    raw = (value or "").strip()
    if not raw:
        raise ValueError("Enter a folder, for example ~/Desktop.")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ValueError("Use an absolute path, for example ~/Desktop or /home/you/work.")
    p = p.resolve()
    if p == Path(p.anchor):
        raise ValueError("The workspace cannot be the filesystem root.")
    if not p.is_dir():
        raise ValueError(f"{p} is not a folder that exists.")
    if any(part in DENY for part in p.parts):
        raise ValueError("That folder holds credentials or version-control internals; choose another one.")
    with Session(engine) as s:
        s.merge(Meta(key=KEY, value=str(p)))
        s.commit()
    return p


def reset() -> Path:
    """Go back to the startup default (the owner's Desktop)."""
    with Session(engine) as s:
        row = s.get(Meta, KEY)
        if row:
            s.delete(row)
            s.commit()
    return root()
