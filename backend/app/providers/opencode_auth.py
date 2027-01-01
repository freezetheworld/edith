"""OpenCode Go signs in with your OpenCode account, not an API key.

`opencode auth login` stores an OAuth login in OpenCode's own database. Sanctuary reads the access token from there
when it makes a request (it is never copied into Sanctuary's database) and drives `opencode auth login/logout`
for the Sign in / Sign out buttons.
"""

import json
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

DB = Path.home() / ".local/share/opencode/opencode.db"
BIN = shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode")
# The device flow: OpenCode prints a code and an opencode.ai link that works from any device, so signing in also works
# on a headless server, where nothing opens a browser. Without --method the CLI stops at an interactive picker and never prints a link.
METHOD = "device"


class NoCli(RuntimeError):
    """The OpenCode CLI is not installed where the backend runs."""


def uses_login(base_url: str) -> bool:
    return "opencode.ai" in base_url


def _row() -> dict | None:
    if not DB.exists():
        return None
    try:
        with sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=2) as c:
            r = c.execute(
                "select value from credential where integration_id='opencode' order by active desc, time_updated desc limit 1"
            ).fetchone()
        return json.loads(r[0]) if r else None
    except (sqlite3.Error, ValueError):
        return None


def status() -> dict:
    cred = _row()
    if not cred or not cred.get("access"):
        return {"signed_in": False, "email": "", "expired": False}
    expired = bool(cred.get("expires")) and cred["expires"] / 1000 < time.time()
    return {"signed_in": not expired, "expired": expired, "email": (cred.get("metadata") or {}).get("email", "")}


def token() -> str:
    """The current access token, or "" when signed out or expired."""
    cred = _row()
    if not cred or status()["expired"]:
        return ""
    return cred.get("access", "")


_pending: dict = {"proc": None, "url": "", "code": "", "output": ""}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _pump(proc: subprocess.Popen) -> None:
    for line in proc.stdout:  # keep reading so the process never blocks on a full pipe
        if proc is not _pending["proc"]:
            continue
        line = _ANSI.sub("", line)
        _pending["output"] = (_pending["output"] + line)[-4000:]
        if m := re.search(r"https?://\S+", line):
            _pending["url"] = m.group(0).rstrip(").,>\"'")
        if m := re.search(r"code:\s*([A-Z0-9]{3,}-[A-Z0-9]{3,})", line):
            _pending["code"] = m.group(1)
    proc.wait()  # reap it: in the container uvicorn is PID 1 and never collects exited children


def _failure() -> str:
    """What the CLI said when it stopped without giving a link (its last few meaningful lines)."""
    lines = [ln.strip(" │┌└■●◇◆") for ln in _pending["output"].splitlines()]
    lines = [ln for ln in lines if ln and "Connect an integration" not in ln]
    return " ".join(lines[-3:]) or "OpenCode stopped before giving a sign-in link."


def login_state() -> dict:
    proc = _pending["proc"]
    waiting = bool(proc and proc.poll() is None)
    error = "" if waiting or _pending["url"] or proc is None else _failure()
    return {"url": _pending["url"], "code": _pending["code"], "waiting": waiting, "error": error}


def login() -> dict:
    """Start the device sign-in. Nothing opens a browser on a headless server, so the link and code it prints go to the UI to copy."""
    old = _pending["proc"]
    if old and old.poll() is None:
        old.terminate()
    if not (shutil.which(BIN) or Path(BIN).is_file()):
        raise NoCli(
            f"The OpenCode CLI is not installed here ({BIN}). Install OpenCode 2.x for the backend's user, then sign in again."
        )
    proc = subprocess.Popen(
        [BIN, "auth", "login", "opencode", "--method", METHOD],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    _pending.update(proc=proc, url="", code="", output="")
    threading.Thread(target=_pump, args=(proc,), daemon=True).start()
    # A cold start (OpenCode's background service not running yet) takes 5-7 s on a small server before the link is printed.
    for _ in range(150):  # up to ~15 s for the link to appear
        if _pending["url"] or proc.poll() is not None:
            break
        time.sleep(0.1)
    return login_state()


def logout() -> None:
    subprocess.run(
        [BIN, "auth", "logout", "opencode"], stdin=subprocess.DEVNULL, capture_output=True, timeout=20, check=False
    )
