"""py_run and proc_*: run Python snippets, and keep long-running commands alive in the background."""

import asyncio
import contextlib
import os
import shlex
import signal
import tempfile
import time
from pathlib import Path

from app.agent.registry import tool
from app.agent.types import ACT, DANGER, ToolContext, ToolResult
from app.features.shell.shell_run import local_refusal, run_shell
from app.features.terminals import recorder
from app.features.vault import store as vault

MAX_PROCS = 8
TAIL = 4000
_procs: dict[int, dict] = {}
_next = 1


async def _describe_py(args: dict, ctx: ToolContext) -> str:
    return "Run Python:\n" + str(args.get("code", ""))[:600]


@tool(
    "py_run",
    "Run a Python 3 snippet in a scratch folder and return what it prints (stdout and stderr, trimmed). Use it for calculations, "
    "parsing, data wrangling and quick experiments where a few lines of Python beat many tool calls. print() what you need.",
    {
        "type": "object",
        "properties": {"code": {"type": "string"}, "timeout": {"type": "integer"}},
        "required": ["code"],
    },
    risk=DANGER,
    describe=_describe_py,
)
async def py_run(args: dict, ctx: ToolContext) -> ToolResult:
    # The refusals match command text, so the snippet itself is checked too: a subprocess call inside Python is a
    # command like any other (the web benchmark's watch task started a detached daemon this way).
    if why := local_refusal(str(args["code"])):
        return ToolResult(text=why, ok=False, summary="Blocked")
    with tempfile.TemporaryDirectory(prefix="edith-py-") as d:
        script = Path(d) / "snippet.py"
        script.write_text(str(args["code"]))
        res = await run_shell(f"python3 -I {shlex.quote(str(script))}", d, int(args.get("timeout", 30)), show=f"python3 <<EOF\n{args['code']}\nEOF")
    res.summary = "Ran Python" + (" (failed)" if not res.ok else "")
    return res


async def _describe_start(args: dict, ctx: ToolContext) -> str:
    return f"Start in the background: {str(args.get('command', ''))[:300]}"


@tool(
    "proc_start",
    "Start a long-running command in the background (a dev server, a watcher, a download) and get its number. Check on it with "
    "proc_read, list with proc_list, end it with proc_stop.",
    {
        "type": "object",
        "properties": {"command": {"type": "string"}, "cwd": {"type": "string"}},
        "required": ["command"],
    },
    risk=DANGER,
    describe=_describe_start,
)
async def proc_start(args: dict, ctx: ToolContext) -> ToolResult:
    global _next
    if why := local_refusal(str(args["command"])):
        return ToolResult(text=why, ok=False, summary="Blocked")
    running = [p for p in _procs.values() if p["proc"].returncode is None]
    if len(running) >= MAX_PROCS:
        return ToolResult(text=f"{MAX_PROCS} background processes are already running; stop one first.", ok=False)
    log = tempfile.NamedTemporaryFile(prefix="edith-proc-", suffix=".log", delete=False)
    cwd = str(args.get("cwd") or vault.root())
    proc = await asyncio.create_subprocess_shell(
        str(args["command"]),
        cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=log,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    pid = _next
    _next += 1
    _procs[pid] = {"proc": proc, "log": log.name, "command": str(args["command"]), "started": time.time()}
    log.close()
    if run := recorder.start(f"Process #{pid}", str(args["command"]), cwd=cwd):
        follower = open(log.name, "rb")  # noqa: SIM115 (the task below owns it and closes it when the process ends)
        _procs[pid]["follower"] = asyncio.create_task(_follow(run, proc, follower))
    return ToolResult(text=f"Started process {pid}: {args['command']}", summary=f"Started process {pid}")


async def _follow(run: recorder.Run, proc: asyncio.subprocess.Process, file) -> None:
    with file:
        await recorder.follow_background(run, proc, file)


def _state(p: dict) -> str:
    rc = p["proc"].returncode
    return "running" if rc is None else f"exited {rc}"


@tool(
    "proc_list",
    "List background processes you started and whether they are still running.",
    {"type": "object", "properties": {}},
)
async def proc_list(args: dict, ctx: ToolContext) -> ToolResult:
    lines = [f"#{i} {_state(p)} · {int(time.time() - p['started'])}s · {p['command'][:80]}" for i, p in _procs.items()]
    return ToolResult(text="\n".join(lines) or "No background processes.", summary=f"{len(lines)} process(es)")


@tool(
    "proc_read",
    "Read the latest output of a background process.",
    {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
)
async def proc_read(args: dict, ctx: ToolContext) -> ToolResult:
    p = _procs.get(int(args["id"]))
    if not p:
        return ToolResult(text="No such process.", ok=False)
    data = Path(p["log"]).read_bytes()[-TAIL:].decode(errors="replace")
    return ToolResult(text=f"[{_state(p)}]\n{data}", summary=f"Process {args['id']} {_state(p)}")


@tool(
    "proc_stop",
    "Stop a background process (and everything it started).",
    {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    risk=ACT,
)
async def proc_stop(args: dict, ctx: ToolContext) -> ToolResult:
    p = _procs.get(int(args["id"]))
    if not p:
        return ToolResult(text="No such process.", ok=False)
    if p["proc"].returncode is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(p["proc"].pid, signal.SIGTERM)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(p["proc"].wait(), 5)
        if p["proc"].returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p["proc"].pid, signal.SIGKILL)
            await p["proc"].wait()
    return ToolResult(text=f"Process {args['id']} stopped.", summary=f"Stopped process {args['id']}")


def stop_all() -> None:
    """On shutdown nothing the agent started is left running."""
    for p in _procs.values():
        if p["proc"].returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p["proc"].pid, signal.SIGKILL)
