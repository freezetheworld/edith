"""Which running backend process owns a live turn.

Two backend processes on one database (a restart overlap, or a second copy started by hand) keep approvals and the event bus in
their own memory. Without this, whichever one (re)started marked every running chat "interrupted" and declined every
pending approval, including ones the *other* process was still waiting on. Each process now records the sessions it
is running; a starting process leaves alone anything a live sibling claims.
"""

import contextlib
import os
from pathlib import Path

DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / f"sanctuary-owners-{os.getuid()}"
_mine: set[int] = set()


def _file() -> Path:
    return DIR / str(os.getpid())


def _write() -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    _file().write_text("\n".join(map(str, sorted(_mine))))


def claim(session_id: int) -> None:
    _mine.add(session_id)
    _write()


def release(session_id: int) -> None:
    _mine.discard(session_id)
    _write()


def forget() -> None:
    _mine.clear()
    with contextlib.suppress(OSError):
        _file().unlink()


def claimed_by_others() -> set[int]:
    """Sessions a different, still-alive backend process is running right now. Dead processes' files are removed."""
    out: set[int] = set()
    if not DIR.exists():
        return out
    for f in DIR.iterdir():
        try:
            pid = int(f.name)
        except ValueError:
            continue
        if pid == os.getpid():
            continue
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            with contextlib.suppress(OSError):
                f.unlink()
            continue
        except PermissionError:
            pass
        with contextlib.suppress(OSError, ValueError):
            out |= {int(x) for x in f.read_text().split()}
    return out
