"""One live Claude Code process per chat (docs/50 A), and the owner's message queue.

`claude -p --input-format stream-json` stays up between turns: each user message written to its stdin is one turn,
ended by one `result` line. The process is started with the chat's settings (`key`); when they change, or after
IDLE_S without a turn, it is closed and the next message starts a new one with `--resume`. An interrupt is the CLI's
own control request, so the session survives it; `kill` ends the whole process group (the old Stop).

The engine still runs one turn at a time per chat under its lock; this module only owns the process and the pipes.
The queue holds the owner's messages sent while Claude is busy, so they can be removed or sent now.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
import signal
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace

from app.agent import live_bus

IDLE_S = 600
INTERRUPT_GRACE_S = 15
STDERR_TAIL = 8 * 1024


@dataclass
class Live:
    root: int
    key: tuple
    session_id: str
    proc: asyncio.subprocess.Process
    lines: asyncio.Queue | None = None  # the running turn's stdout lines; None between turns
    reader: asyncio.Task | None = None
    errreader: asyncio.Task | None = None
    idle: asyncio.Task | None = None
    stderr_tail: bytes = b""
    interrupted: bool = False
    cost: float = 0.0  # the process's running total_cost_usd: a result reports the total since the process started


_live: dict[int, Live] = {}
slash_commands: dict[int, list[str]] = {}  # from the last `system/init` a chat's process sent
DEFAULT_COMMANDS = ["compact", "context", "init", "review"]


def get(root: int) -> Live | None:
    live = _live.get(int(root))
    return live if live and live.proc.returncode is None else None


async def _read(live: Live) -> None:
    assert live.proc.stdout is not None
    try:
        while True:
            line = await live.proc.stdout.readline()
            if not line:
                break
            text = line.decode(errors="replace")
            if '"init"' in text:
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    data = json.loads(text)
                    if data.get("type") == "system" and data.get("subtype") == "init":
                        slash_commands[live.root] = [str(c) for c in data.get("slash_commands") or []][:200]
            if live.lines is not None:
                live.lines.put_nowait(text)
    except (OSError, ValueError):
        pass
    finally:
        if live.lines is not None:
            live.lines.put_nowait(None)


async def _read_err(live: Live) -> None:
    assert live.proc.stderr is not None
    with contextlib.suppress(OSError, ValueError):
        while chunk := await live.proc.stderr.read(4096):
            live.stderr_tail = (live.stderr_tail + chunk)[-STDERR_TAIL:]


async def close(root: int, *, kill: bool = False) -> None:
    """End a chat's process: close stdin and let it exit, or kill the group. Safe when there is none."""
    live = _live.pop(int(root), None)
    if live is None:
        return
    if live.idle:
        live.idle.cancel()
    proc = live.proc
    if proc.returncode is None and not kill and proc.stdin is not None:
        with contextlib.suppress(OSError, RuntimeError):
            proc.stdin.close()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), 5)
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(ProcessLookupError):
                await proc.wait()
    for task in (live.reader, live.errreader):
        if task:
            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(task, 2)


def kill_all() -> None:
    """Plugin unload / shutdown: no Claude process outlives the backend's control. Sync for the kernel cleanup."""
    for live in list(_live.values()):
        if live.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(live.proc.pid, signal.SIGKILL)
    _live.clear()


async def _idle_close(root: int, live: Live) -> None:
    await asyncio.sleep(IDLE_S)
    if _live.get(root) is live and live.lines is None:
        await close(root)


async def interrupt(root: int) -> bool:
    """Stop the running turn the CLI's way; the process and the session stay."""
    live = get(root)
    if live is None or live.lines is None or live.proc.stdin is None:
        return False
    live.interrupted = True
    request = {"type": "control_request", "request_id": f"i{uuid.uuid4().hex[:8]}", "request": {"subtype": "interrupt"}}
    try:
        live.proc.stdin.write(json.dumps(request).encode() + b"\n")
        await live.proc.stdin.drain()
    except (OSError, RuntimeError):
        return False
    return True


def _result(line: str) -> dict | None:
    if '"result"' not in line:
        return None
    try:
        data = json.loads(line)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) and data.get("type") == "result" else None


def message(prompt: str, images: list[dict] | None = None) -> dict:
    """One stream-json user message: text plus optional base64 images ({media_type, data})."""
    if not images:
        content: str | list = prompt
    else:
        content = [{"type": "text", "text": prompt}] + [
            {"type": "image", "source": {"type": "base64", "media_type": i["media_type"], "data": i["data"]}}
            for i in images
        ]
    return {"type": "user", "message": {"role": "user", "content": content}}


async def turn(
    root: int,
    *,
    key: tuple,
    argv: list[str],
    cwd: str,
    env: dict[str, str],
    session_id: str,
    payload: dict,
    on_line: Callable[[str], Awaitable[None]],
    on_start: Callable[[asyncio.subprocess.Process], None],
    limit_s: float,
) -> SimpleNamespace:
    """Run one turn on the chat's process, starting (or restarting) it when needed.

    Returns returncode (None while the process lives on), stderr_tail, timed_out, interrupted, ended (a result line
    arrived). `argv` is the full command with --session-id/--resume; it is used only when a process must start."""
    root = int(root)
    live = get(root)
    if live and (live.key != key or live.session_id != session_id):
        await close(root)
        live = None
    if live is None:
        await close(root)  # a dead one's bookkeeping
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=8 * 1024 * 1024,
        )
        live = Live(root=root, key=key, session_id=session_id, proc=proc)
        live.reader = asyncio.create_task(_read(live))
        live.errreader = asyncio.create_task(_read_err(live))
        _live[root] = live
        on_start(proc)
    if live.idle:
        live.idle.cancel()
        live.idle = None
    live.interrupted = False
    live.lines = asyncio.Queue()
    if live.reader and live.reader.done():  # the process already closed its stdout
        live.lines.put_nowait(None)
    out = SimpleNamespace(
        returncode=None,
        stderr_tail=b"",
        timed_out=False,
        interrupted=False,
        ended=False,
        pid=live.proc.pid,
        cost=0.0,
        total=0.0,
    )
    try:
        assert live.proc.stdin is not None
        try:
            live.proc.stdin.write(json.dumps(payload).encode() + b"\n")
            await live.proc.stdin.drain()
        except (OSError, RuntimeError):
            live.lines.put_nowait(None)
        deadline = time.monotonic() + limit_s
        grace_until: float | None = None
        while True:
            now = time.monotonic()
            until = grace_until if grace_until is not None else deadline
            try:
                line = await asyncio.wait_for(live.lines.get(), max(until - now, 0.01))
            except TimeoutError:
                if grace_until is None:  # time is up: ask nicely, then kill
                    out.timed_out = True
                    await interrupt(root)
                    grace_until = time.monotonic() + INTERRUPT_GRACE_S
                    continue
                await close(root, kill=True)
                break
            if line is None:  # the process is gone
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(live.proc.wait(), 5)
                break
            await on_line(line)
            if (data := _result(line)) is not None:
                out.ended = True
                with contextlib.suppress(TypeError, ValueError):
                    total = float(data.get("total_cost_usd") or 0)
                    out.cost = max(total - live.cost, 0.0)
                    live.cost = total
                break
    except asyncio.CancelledError:
        await close(root, kill=True)
        raise
    finally:
        live.lines = None
        out.interrupted = live.interrupted
        out.returncode = live.proc.returncode
        out.stderr_tail = live.stderr_tail
        out.total = live.cost
        if live.proc.returncode is not None:
            _live.pop(root, None)
        elif _live.get(root) is live:
            live.idle = asyncio.create_task(_idle_close(root, live))
    return out


# ---- the owner's queue -------------------------------------------------------------------------------------------


@dataclass
class Item:
    id: str
    prompt: str
    images: list[dict] = field(default_factory=list)
    at: int = field(default_factory=lambda: int(time.time() * 1000))

    def public(self) -> dict:
        return {"id": self.id, "prompt": self.prompt[:500], "images": len(self.images), "at": self.at}


_queue: dict[int, list[Item]] = {}
_workers: dict[int, asyncio.Task] = {}
_ids = itertools.count(1)


def queued(root: int) -> list[dict]:
    return [item.public() for item in _queue.get(int(root), [])]


def _publish(root: int) -> None:
    live_bus.publish({"type": "claude", "session_id": root, "phase": "queue", "items": queued(root)})


def enqueue(
    root: int,
    prompt: str,
    images: list[dict] | None,
    run: Callable[[Item], Awaitable],
    busy: Callable[[], bool],
    *,
    first: bool = False,
) -> Item:
    """Hold a message until Claude is free, then run it. One worker per chat drains the queue in order."""
    root = int(root)
    item = Item(id=f"q{next(_ids)}", prompt=prompt, images=list(images or []))
    items = _queue.setdefault(root, [])
    items.insert(0, item) if first else items.append(item)
    _publish(root)
    worker = _workers.get(root)
    if worker is None or worker.done():
        _workers[root] = asyncio.create_task(_drain(root, run, busy))
    return item


def remove(root: int, item_id: str) -> bool:
    items = _queue.get(int(root), [])
    for item in items:
        if item.id == item_id:
            items.remove(item)
            _publish(int(root))
            return True
    return False


async def _drain(root: int, run: Callable[[Item], Awaitable], busy: Callable[[], bool]) -> None:
    try:
        while _queue.get(root):
            if busy():  # the message stays visible and removable until Claude is free
                await asyncio.sleep(0.2)
                continue
            item = _queue[root].pop(0)
            _publish(root)
            with contextlib.suppress(Exception):  # a failed turn is in its own record; the queue goes on
                await run(item)
    finally:
        _workers.pop(root, None)
