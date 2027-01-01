"""shell_run: the most powerful tool. Ask mode: every call needs the owner's approval. Read-only: refused. Yolo: runs."""

import asyncio
import contextlib
import os
import re
import signal
import tempfile
from pathlib import Path

from app.agent.registry import tool
from app.agent.types import DANGER, ToolContext, ToolResult
from app.features.code import codekit
from app.features.devices import rules as devices
from app.features.terminals import recorder
from app.features.vault import store as vault

LIMIT = 6000


async def _describe(args: dict, ctx: ToolContext) -> str:
    return f"Run in a shell: {str(args.get('command', ''))[:300]}"


@tool(
    "shell_run",
    "Run a shell command on the owner's computer. It starts in the vault; set cwd (absolute, or relative to the code workspace) "
    "to work in a project. Output is trimmed. Use it for real work that needs files, git, scripts or system tools. In ask mode each call is shown to the owner for approval; in YOLO mode nothing is asked, "
    "but commands that wipe a disk, delete a top-level or home folder, or control VMs are refused in every mode.",
    {
        "type": "object",
        "properties": {"command": {"type": "string"}, "cwd": {"type": "string"}, "timeout": {"type": "integer"}},
        "required": ["command"],
    },
    risk=DANGER,
    describe=_describe,
)
async def shell_run(args: dict, ctx: ToolContext) -> ToolResult:
    cwd = vault.root()
    if want := str(args.get("cwd") or "").strip():
        cwd = (codekit.root(ctx.session.id) / Path(want).expanduser()).resolve()
        if not cwd.is_dir():
            return ToolResult(text=f"Not run: {cwd} is not a folder.", summary="No such folder", ok=False)
    return await run_shell(str(args["command"]), str(cwd), int(args.get("timeout", 30)))


# Her browser is driven through the browser_* tools, which hold the guards (no own ports, approval for sends). A
# script against the browser's debug port skips all of them (web benchmark, b-contact: she wrote a raw CDP client).
_DEBUG_PORT = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\]):(?:9222|9333)\b|/json/version|devtools/(?:page|browser)/|remote-debugging")


# Her own database: chats, tool logs and the encrypted provider keys. She reads her history with the recall tools; a
# script against Postgres reads everything at once (the web benchmark's auto lane queried it to check her own work).
_OWN_DB = re.compile(r"127\.0\.0\.1:5433|localhost:5433|-p\s*5433\b|port=5433|postgresql(?:\+psycopg)?://sanctuary")


# A process that leaves Sanctuary behind (detached, or put in cron/systemd) runs with nobody watching: no chat, no
# Activity entry, no stop button. Unattended work goes through schedule_add; long-running servers through proc_start.
_DETACH = re.compile(r"\b(?:setsid|nohup|disown|systemd-run|crontab)\b|start_new_session\s*=\s*True|os\.setsid\b|daemon\s*\(")


def detached_reason(command: str) -> str | None:
    if _DETACH.search(command):
        return (
            "Blocked: that starts a process outside Sanctuary (detached, cron or systemd), which nobody can see or stop. "
            "For work that runs later or repeats, use schedule_add; for a server you need while working, proc_start."
        )
    return None


def browser_bypass_reason(command: str) -> str | None:
    if _OWN_DB.search(command):
        return "Blocked: that is Sanctuary's own database. Use recall (past chats) or the vault tools to look things up."
    if _DEBUG_PORT.search(command):
        return (
            "Blocked: this talks to the browser's debug port directly, which skips the browser tools' safety checks. "
            "Use browser_read, browser_click, browser_type (it chooses dropdown options and fills dates) and browser_press."
        )
    return None


def local_refusal(command: str) -> str | None:
    return (
        devices.refuse_reason(command) or devices.hypervisor_reason(command) or browser_bypass_reason(command)
        or detached_reason(command)
    )  # fmt: skip


def _output(out) -> str:
    """Head and tail of what the command printed. Test runners and compilers put the verdict at the END, so the tail is
    what must never be lost; a note says how much was cut."""
    size = out.seek(0, os.SEEK_END)
    out.seek(0)
    if size <= LIMIT:
        return out.read().decode(errors="replace")
    head = out.read(LIMIT // 3).decode(errors="replace")
    out.seek(size - (LIMIT - LIMIT // 3))
    tail = out.read().decode(errors="replace")
    return f"{head}\n[… {size - LIMIT:,} bytes cut from the middle …]\n{tail}"


async def run_shell(command: str, cwd: str, timeout: int = 30, show: str = "") -> ToolResult:
    """`show` is what the Terminals panel shows, when the command itself is not what a person would want to read.

    Every local command (shell_run, code_run, py_run) passes here, so the refusals hold in every mode, YOLO included.
    They match the command text: a speed bump against the obvious disaster, not a sandbox."""
    if why := local_refusal(command):
        return ToolResult(text=why, ok=False, summary="Blocked")
    timeout = max(1, min(timeout, 120))
    # Output goes to a file, not a pipe: a backgrounded child (`app &`) keeps a pipe open forever, which used to make
    # this wait out the whole timeout and report failure for a command that had worked. We wait for the shell itself.
    with tempfile.TemporaryFile() as out:
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=cwd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=out,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,  # own process group: a timeout can kill the whole tree, a background child survives a normal exit
        )
        async with recorder.recording(recorder.THIS_COMPUTER, show or command, [out], cwd=cwd) as rec:
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
                rec.done(proc.returncode)
            except asyncio.CancelledError:  # Stop was pressed: do not leave the command running
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                raise
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
                rec.done(None, f"Timed out after {timeout}s and was killed")
                partial = _output(out)
                return ToolResult(
                    text=f"Timed out after {timeout}s and was killed.\n{partial}".strip(),
                    ok=False,
                    summary=f"Timed out after {timeout}s",
                )
        text = _output(out)
    return ToolResult(
        text=f"exit {proc.returncode}\n{text}",
        summary=f"Ran `{command[:50]}` (exit {proc.returncode})",
        ok=proc.returncode == 0,
        extra={"receipt": {"exit": proc.returncode}},
    )
