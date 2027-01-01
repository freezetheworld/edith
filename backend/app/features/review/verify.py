"""Prove the edit before finishing: after the agent changed code, check it, and send failures back instead of ending the turn.

Built-in checks are cheap and safe (Python compiles, JSON parses, JavaScript passes `node --check`). If
settings.code_check is set (for example `make check`) it runs in the workspace root too. At most
settings.verify_max_nudges times in a row, so a stubborn failure is reported to the person instead of looping.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.core import Continue, Event
from app.features.code import codekit
from app.features.shell.shell_run import run_shell
from app.foundation.config import settings
from app.foundation.nodebin import node_bin

EDITORS = {"code_patch", "code_write"}
CHECK_SECONDS = 120
Runner = Callable[[str, str, int], Awaitable]  # (command, cwd, timeout) -> ToolResult-like with .ok and .text


async def check_file(path: Path) -> str:
    """'' when the file passes the cheap checks, else what is wrong."""
    if not path.exists():
        return ""
    if path.suffix == ".py":
        proc = await asyncio.create_subprocess_exec(
            "python3", "-m", "py_compile", str(path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        out, _ = await proc.communicate()
        return out.decode(errors="replace").strip() if proc.returncode else ""
    if path.suffix == ".json":
        try:
            json.loads(path.read_text())
        except ValueError as exc:
            return f"{path}: invalid JSON: {exc}"
    if path.suffix in {".js", ".mjs", ".cjs"} and (node := node_bin()):
        proc = await asyncio.create_subprocess_exec(
            node, "--check", str(path), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        out, _ = await proc.communicate()
        return out.decode(errors="replace").strip()[:800] if proc.returncode else ""
    return ""


def install(scope, runner: Runner = run_shell) -> None:
    edited: dict[int, set[str]] = {}
    nudges: dict[int, int] = {}

    def record(e: Event) -> None:
        if e.data.get("name") in EDITORS and e.data.get("status") == "ok" and e.data.get("args", {}).get("path"):
            try:
                edited.setdefault(e.session, set()).add(str(codekit.guard(str(e.data["args"]["path"]))))
            except codekit.CodeError:
                pass

    def reset(e: Event) -> None:
        if not e.data.get("auto"):  # a person spoke: the budget starts over
            nudges[e.session] = 0

    async def verify(e: Event):
        if e.data["reason"] != "answered" or e.data.get("continued"):
            return None  # not finished yet: keep what was edited for the turn that does finish
        paths = edited.pop(e.session, set())
        if not paths:
            return None
        problems = [m for p in sorted(paths) if (m := await check_file(Path(p)))]
        if settings.code_check:
            res = await runner(settings.code_check, str(codekit.root(e.session)), CHECK_SECONDS)
            if not res.ok:
                problems.append(f"`{settings.code_check}` failed:\n{res.text[:1500]}")
        if not problems or nudges.get(e.session, 0) >= settings.verify_max_nudges:
            return None
        nudges[e.session] = nudges.get(e.session, 0) + 1
        return Continue(
            "Checking your edits found problems. Fix them, then finish:\n\n" + "\n\n".join(problems)[:3000],
            {"verify": True, "display": "Checking the edits…"},
        )

    scope.on("tool.result", record)
    scope.on("input", reset)
    scope.on("turn.end", verify, timeout=CHECK_SECONDS + 30)
