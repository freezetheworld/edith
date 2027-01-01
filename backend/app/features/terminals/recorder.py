"""What the Terminals panel shows: every command the agent runs, its output as it arrives, and how it ended.

Output reaches the dashboard live and is only stored once, when the command ends (the last MAX_KEPT characters, as a
`terminal.end` event). These events never reach the model and are not read back with the chat's log. Obvious secrets are masked
first. With the `terminals` plugin unloaded nothing is recorded. Commands run exactly the same whether they are recorded or not.
"""

import asyncio
import codecs
import contextlib
import getpass
import os
import socket
import time
import uuid
from collections.abc import Sequence
from contextvars import ContextVar
from pathlib import Path
from typing import IO

from sqlmodel import Session, col, select

from app.agent import live_bus
from app.agent.adapters.store_sql import SqlStore
from app.core import Event
from app.features.panels.registry import PANELS
from app.features.terminals.redact import redact
from app.foundation.db import engine
from app.foundation.models import AgentEvent

START, END = "terminal.start", "terminal.end"
THIS_COMPUTER = "This computer"
MAX_KEPT = 64_000
TICK = 0.2
JUMP_AT = 256_000  # further behind than this (a command flooding output): skip ahead, the panel only keeps the tail anyway

chat: ContextVar[int | None] = ContextVar("terminal_chat", default=None)  # set for the length of a chat's run
_live: dict[str, "Run"] = {}


def _local_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # a stripped container can have no passwd entry
        return os.environ.get("USER") or "user"


def _local_host() -> str:
    try:
        return socket.gethostname() or "localhost"
    except Exception:
        return "localhost"


LOCAL_USER, LOCAL_HOST = _local_user(), _local_host()


def _display_cwd(cwd: str, shell: str) -> str:
    """The real working directory, with this machine's home shortened to ~ (as a shell does)."""
    if not cwd:
        return "~" if shell == THIS_COMPUTER or shell.startswith("Process #") else ""
    if shell == THIS_COMPUTER or shell.startswith("Process #"):
        home = str(Path.home())
        if cwd == home:
            return "~"
        if cwd.startswith(home + os.sep):
            return "~" + cwd[len(home) :]
    return cwd


class Run:
    def __init__(self, session: int, shell: str, command: str, user: str = "", host: str = "", cwd: str = "") -> None:
        self.id = uuid.uuid4().hex[:12]
        self.session = session
        self.shell = shell
        self.command = redact(command)
        self.user = user or LOCAL_USER
        self.host = host or LOCAL_HOST
        self.cwd = _display_cwd(cwd, shell)
        self.started = time.time()
        self.output = ""
        self.skipped = False
        self.exit: int | None = None
        self.note = ""
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._partial = ""
        self._ended = False
        self.read_to: dict[int, int] = {}  # how far each output file has been read

    def _publish(self, phase: str, **data) -> None:
        live_bus.publish({"type": "terminal", "session_id": self.session, "run": self.id, "phase": phase, **data})

    def _emit(self, text: str) -> None:
        text = redact(text)
        self.output = (self.output + text)[-MAX_KEPT:]
        self._publish("output", text=text)

    def feed(self, data: bytes) -> None:
        """More output. Whole lines go out first, so that a secret is not split across two pieces and missed by the mask."""
        self._partial += self._decoder.decode(data)
        cut = self._partial.rfind("\n") + 1
        if cut:
            self._emit(self._partial[:cut])
            self._partial = self._partial[cut:]

    def flush(self) -> None:
        """A prompt or progress bar with no newline yet."""
        if self._partial:
            self._emit(self._partial)
            self._partial = ""

    def finish(self, exit_code: int | None = None, note: str = "") -> None:
        if self._ended:
            return
        self._ended = True
        self.flush()
        ms = int((time.time() - self.started) * 1000)
        data = {
            "run": self.id,
            "exit": exit_code if exit_code is not None else self.exit,
            "note": note or self.note,
            "ms": ms,
            "skipped": self.skipped,
            "output": self.output,
        }
        SqlStore().append(Event(END, self.session, data))
        _live.pop(self.id, None)
        self._publish("end", **{k: v for k, v in data.items() if k not in ("run", "output")})


def start(shell: str, command: str, user: str = "", host: str = "", cwd: str = "") -> Run | None:
    """Begin a record for the chat this code is running in. None outside a chat, with the panel's plugin unloaded, or with no shell named.

    `user`, `host` and `cwd` are the real ones for the command (local OS identity, an SSH target, or an Android serial), so the
    terminal prompt shows where the command actually ran instead of a decorative "edith@local".
    """
    session = chat.get()
    if not shell or session is None or "terminals" not in PANELS:
        return None
    run = Run(session, shell, command, user, host, cwd)
    _live[run.id] = run
    SqlStore().append(
        Event(
            START,
            session,
            {"run": run.id, "shell": shell, "command": run.command, "user": run.user, "host": run.host, "cwd": run.cwd},
        )
    )
    run._publish("start", shell=shell, command=run.command, user=run.user, host=run.host, cwd=run.cwd, at=run.started * 1000)
    return run


def _read_new(run: Run, file: IO[bytes]) -> bool:
    """Pass on what the file has gained since the last look. True if there was anything."""
    key = file.fileno()
    pos = run.read_to.get(key, 0)
    size = os.fstat(key).st_size
    if size - pos > JUMP_AT:
        run.skipped = True
        pos = size - MAX_KEPT
    grew = False
    while data := os.pread(key, 65536, pos):
        pos += len(data)
        run.feed(data)
        grew = True
    run.read_to[key] = pos
    return grew


async def follow(run: Run, files: Sequence[IO[bytes]]) -> None:
    """Pass on what the command writes to its output files, until cancelled."""
    quiet = 0
    while True:
        quiet = 0 if any([_read_new(run, f) for f in files]) else quiet + 1
        if quiet == 5:  # a second without a newline: show the partial line
            run.flush()
        await asyncio.sleep(TICK)


async def _stop_following(task: asyncio.Task, run: Run, files: Sequence[IO[bytes]]) -> None:
    """A fast command can end before the follower has looked even once, so always read what is left."""
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    for f in files:
        with contextlib.suppress(OSError, ValueError):
            _read_new(run, f)


class recording:
    """`async with recording(shell, command, [out]) as rec:` around a command writing to files. `rec.done(code)` when it ends."""

    def __init__(
        self, shell: str, command: str, files: Sequence[IO[bytes]], user: str = "", host: str = "", cwd: str = ""
    ) -> None:
        self.run = start(shell, command, user, host, cwd)
        self.files = files
        self.task: asyncio.Task | None = None

    def done(self, code: int | None, note: str = "") -> None:
        if self.run:
            self.run.exit, self.run.note = code, note

    async def __aenter__(self) -> "recording":
        if self.run:
            self.task = asyncio.create_task(follow(self.run, self.files))
        return self

    async def __aexit__(self, exc_type, exc, _tb) -> None:
        if not self.run:
            return
        if self.task:
            await _stop_following(self.task, self.run, self.files)
        # A failure here must never change what the command itself did. Stop keeps its meaning: it is reported on the way out.
        self.run.finish(note="Stopped" if exc_type is asyncio.CancelledError else "" if exc_type is None else "Failed")


async def follow_background(run: Run, proc: asyncio.subprocess.Process, file: IO[bytes]) -> None:
    """A background process outlives the tool call that started it: follow it until it exits."""
    task = asyncio.create_task(follow(run, [file]))
    try:
        code = await proc.wait()
    finally:
        await _stop_following(task, run, [file])
    run.finish(code)


def read(session_ids: list[int]) -> list[dict]:
    """Every command of these chats, oldest first. One whose ending was never recorded was cut off by a restart."""
    with Session(engine) as s:
        rows = s.exec(
            select(AgentEvent)
            .where(col(AgentEvent.session_id).in_(session_ids), col(AgentEvent.type).in_([START, END]))
            .order_by(col(AgentEvent.id))
        ).all()
    runs: dict[str, dict] = {}
    for r in rows:
        d = r.data or {}
        if r.type == START:
            shell = d.get("shell", THIS_COMPUTER)
            local = shell == THIS_COMPUTER or shell.startswith("Process #")
            runs[d["run"]] = {
                "id": d["run"],
                "session_id": r.session_id,
                "shell": shell,
                "command": d.get("command", ""),
                "user": d.get("user") or (LOCAL_USER if local else ""),
                "host": d.get("host") or (LOCAL_HOST if local else ""),
                "cwd": d.get("cwd", ""),
                "at": r.ts * 1000,
                "output": "",
                "running": False,
                "exit": None,
                "note": "Cut off by a restart",
                "ms": None,
                "skipped": False,
            }
        elif d.get("run") in runs:
            runs[d["run"]].update(
                output=d.get("output", ""),
                exit=d.get("exit"),
                note=d.get("note", ""),
                ms=d.get("ms"),
                skipped=d.get("skipped", False),
            )
    for run_id, live in _live.items():
        if run_id in runs:
            runs[run_id].update(output=live.output, running=True, note="", skipped=live.skipped)
    return list(runs.values())


