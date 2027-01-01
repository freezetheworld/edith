"""Claude Code accounts: several claude.ai logins side by side, one of them active, and a login EDITH can run for the
owner without a terminal.

Each account is its own Claude config folder (CLAUDE_CONFIG_DIR): `default` is the folder Claude Code uses anyway
(~/.claude, or $CLAUDE_CONFIG_DIR when the backend was started with it), every other account lives in
~/.claude-accounts/<name>/. Credentials never leave those folders and are never read here; status comes from
`claude auth status --json`.

Login (`start_login` then `finish_login`): `claude auth login` runs in the background with no browser, prints the
claude.ai authorize link (handed to the owner) and waits on stdin for the code the owner copies from the page after
signing in. One pending login per account; it is killed after LOGIN_TTL_S.
"""

import asyncio
import contextlib
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.features.claude import policy
from app.foundation.config import settings

DEFAULT = "default"
ACCOUNTS_DIR = Path(os.environ.get("CLAUDE_ACCOUNTS_DIR") or Path.home() / ".claude-accounts")
LIMIT_RE = re.compile(r"(?:you'?ve |you have )?hit your [^.\n]{0,40}?limit[^\n]*|usage limit reached[^\n]*", re.I)
RESET_RE = re.compile(
    r"resets\s+(?:(?P<mon>[A-Za-z]{3})[a-z]*\.?\s+(?P<day>\d{1,2}),?\s+(?:at\s+)?)?"
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)?(?:\s*\((?P<tz>[^)]+)\))?",
    re.I,
)
MONTHS = {m: i for i, m in enumerate(("jan feb mar apr may jun jul aug sep oct nov dec").split(), 1)}
UNKNOWN_RESET_S = 3600
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
URL_RE = re.compile(r"https://\S+/oauth/authorize\S*")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
LOGIN_TTL_S = 15 * 60
URL_WAIT_S = 30.0
CODE_WAIT_S = 60.0
STATUS_WAIT_S = 20.0


class AccountError(ValueError):
    """A request the owner can fix (bad name, no pending login, …); the message is shown as is."""


def default_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def check_name(name: str) -> str:
    name = str(name or "").strip().lower()
    if not NAME_RE.match(name):
        raise AccountError(
            "An account name is 1-32 characters: lowercase letters, digits and dashes (e.g. work, personal-2)."
        )
    return name


def config_dir(name: str) -> Path:
    name = check_name(name)
    return default_dir() if name == DEFAULT else ACCOUNTS_DIR / name


def sessions_dir(name: str | None = None) -> Path:
    """Where Claude Code registers its running sessions for this account (engine.session_holder reads it)."""
    return config_dir(name or active()) / "sessions"


def names() -> list[str]:
    found = []
    if ACCOUNTS_DIR.is_dir():
        found = sorted(
            p.name for p in ACCOUNTS_DIR.iterdir() if p.is_dir() and NAME_RE.match(p.name) and p.name != DEFAULT
        )
    return [DEFAULT, *found]


def active() -> str:
    """The account every new Claude session uses. Falls back to default when the chosen one was removed."""
    with contextlib.suppress(OSError):
        name = (ACCOUNTS_DIR / "active").read_text().strip()
        if name in names():
            return name
    return DEFAULT


def set_active(name: str) -> str:
    name = check_name(name)
    if name not in names():
        raise AccountError(f"There is no Claude account called {name!r}. Add it with a login first.")
    ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    (ACCOUNTS_DIR / "active").write_text(name + "\n")
    return name


def env_for(name: str | None = None) -> dict[str, str]:
    """The CLAUDE_CONFIG_DIR for an account. For default only the backend's own one, if it was started with it (the
    child env drops everything else), so Claude behaves exactly as it always did: with the variable unset it keeps
    ~/.claude.json next to the folder."""
    name = name or active()
    if name == DEFAULT:
        return {"CLAUDE_CONFIG_DIR": os.environ["CLAUDE_CONFIG_DIR"]} if os.environ.get("CLAUDE_CONFIG_DIR") else {}
    return {"CLAUDE_CONFIG_DIR": str(config_dir(name))}


def _env(name: str) -> dict[str, str]:
    env = policy.build_env(account_env=env_for(name))
    env["BROWSER"] = "/bin/false"  # never open a browser on the server: the owner opens the link
    env.pop("DISPLAY", None)
    return env


async def status(name: str) -> dict:
    """`claude auth status --json` for one account, trimmed to what the owner needs. Never raises."""
    name = check_name(name)
    out = {"name": name, "active": name == active(), "logged_in": False}
    if not os.path.isfile(settings.claude_bin):
        return {**out, "error": f"Claude Code is not installed at {settings.claude_bin}."}
    try:
        proc = await asyncio.create_subprocess_exec(
            settings.claude_bin,
            "auth",
            "status",
            "--json",
            env=_env(name),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        raw, _ = await asyncio.wait_for(proc.communicate(), timeout=STATUS_WAIT_S)
        data = json.loads(raw.decode(errors="replace") or "{}")
    except (OSError, TimeoutError, ValueError) as exc:
        with contextlib.suppress(Exception):
            proc.kill()
        return {**out, "error": f"could not read the login status ({type(exc).__name__})"}
    out.update(
        logged_in=bool(data.get("loggedIn")),
        method=data.get("authMethod") or "",
        email=data.get("email") or "",
        plan=data.get("subscriptionType") or data.get("planTier") or "",
        org=data.get("orgName") or "",
        expires_at=data.get("loginExpiresAt") or "",
    )
    if name in _logins:
        out["login_pending"] = True
    if hit := limits().get(name):
        out["limited_until"] = datetime.fromtimestamp(hit["until"]).astimezone().isoformat(timespec="minutes")
        out["limit"] = hit["text"]
    return out


async def all_status() -> list[dict]:
    return list(await asyncio.gather(*(status(n) for n in names())))


# ---- usage limits and failover (docs/49 part 2) ----------------------------------------------------------------


def _read_json(path: Path) -> dict:
    with contextlib.suppress(OSError, ValueError):
        data = json.loads(path.read_text())
        if isinstance(data, dict):
            return data
    return {}


def _write_json(path: Path, data: dict) -> None:
    ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def options() -> dict:
    return {"failover": bool(_read_json(ACCOUNTS_DIR / "settings.json").get("failover", True))}


def set_options(failover: bool) -> dict:
    _write_json(
        (ACCOUNTS_DIR / "settings.json"), {**_read_json(ACCOUNTS_DIR / "settings.json"), "failover": bool(failover)}
    )
    return options()


def limit_text(text: str) -> str:
    """The usage-limit sentence in a Claude answer or error ("You've hit your 5-hour limit · resets 6:40am (UTC)")."""
    m = LIMIT_RE.search(str(text or ""))
    return m.group(0).strip()[:200] if m else ""


def reset_at(text: str, now: float | None = None) -> float:
    """When a limit lifts: the next `resets 6:40am (UTC)` (or `resets Nov 25, 3pm (Zone)`) after now; else one hour."""
    now = time.time() if now is None else now
    m = RESET_RE.search(text or "")
    if not m:
        return now + UNKNOWN_RESET_S
    try:
        zone = ZoneInfo(m["tz"].strip()) if m["tz"] else datetime.now().astimezone().tzinfo
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    hour, minute = int(m["h"]), int(m["m"] or 0)
    if m["ap"]:
        hour = hour % 12 + (12 if m["ap"].lower() == "pm" else 0)
    if hour > 23 or minute > 59:
        return now + UNKNOWN_RESET_S
    base = datetime.fromtimestamp(now, zone)
    if m["mon"] and m["mon"].lower()[:3] in MONTHS:
        try:
            when = base.replace(
                month=MONTHS[m["mon"].lower()[:3]], day=int(m["day"]), hour=hour, minute=minute, second=0, microsecond=0
            )
        except ValueError:
            return now + UNKNOWN_RESET_S
        if when.timestamp() < now - 86400:  # "Jan 2" seen in late December
            when = when.replace(year=when.year + 1)
    else:
        when = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if when.timestamp() <= now:
            when += timedelta(days=1)
    return when.timestamp()


def limits(now: float | None = None) -> dict[str, dict]:
    """Accounts at a usage limit right now: {name: {until, text}}. Limits whose time has passed are left out."""
    now = time.time() if now is None else now
    return {
        k: v
        for k, v in _read_json(ACCOUNTS_DIR / "limits.json").items()
        if isinstance(v, dict) and float(v.get("until") or 0) > now
    }


def note_limit(name: str, text: str, now: float | None = None) -> dict:
    name = check_name(name)
    entry = {"until": reset_at(text, now), "text": limit_text(text) or str(text)[:200]}
    _write_json((ACCOUNTS_DIR / "limits.json"), {**limits(now), name: entry})
    return entry


async def failover(name: str, text: str, exclude: set[str] | None = None) -> str | None:
    """`name` hit a usage limit: record it and, with failover on, make the next free logged-in account active.

    Returns the account switched to, or None (failover off, or every other account is limited or logged out)."""
    note_limit(name, text)
    if not options()["failover"]:
        return None
    skip = set(exclude or ()) | {name} | set(limits())
    order = names()
    start = order.index(name) + 1 if name in order else 0
    for candidate in order[start:] + order[:start]:
        if candidate in skip:
            continue
        if (await status(candidate)).get("logged_in"):
            return set_active(candidate)
    return None


# ---- login -----------------------------------------------------------------------------------------------------


@dataclass
class Login:
    name: str
    proc: asyncio.subprocess.Process
    started: float = field(default_factory=time.monotonic)
    output: list[str] = field(default_factory=list)
    url: str = ""
    reader: asyncio.Task | None = None
    reaper: asyncio.Task | None = None


_logins: dict[str, Login] = {}


def _clean(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r", "")


async def _read(login: Login) -> None:
    assert login.proc.stdout is not None
    with contextlib.suppress(OSError, ValueError):
        while chunk := await login.proc.stdout.read(4096):
            login.output.append(_clean(chunk.decode(errors="replace")))
            if not login.url and (m := URL_RE.search("".join(login.output))):
                login.url = m.group(0)


def _tail(login: Login, lines: int = 4) -> str:
    text = "".join(login.output)
    text = URL_RE.sub("<link>", text)  # the link carries the login's state; it is not needed in an error
    kept = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(kept[-lines:])[-600:]


async def _kill(login: Login) -> None:
    if login.proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            login.proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(login.proc.wait(), 5)
    for task in (login.reader, login.reaper):
        if task and task is not asyncio.current_task():
            task.cancel()


async def _expire(login: Login) -> None:
    await asyncio.sleep(LOGIN_TTL_S)
    if _logins.get(login.name) is login:
        _logins.pop(login.name, None)
        await _kill(login)


async def cancel_login(name: str) -> bool:
    login = _logins.pop(check_name(name), None)
    if login:
        await _kill(login)
    return login is not None


async def start_login(name: str, email: str = "", console: bool = False) -> dict:
    """Start `claude auth login` for an account (created if new) and return the link the owner must open."""
    name = check_name(name)
    if not os.path.isfile(settings.claude_bin):
        raise AccountError(f"Claude Code is not installed at {settings.claude_bin}.")
    await cancel_login(name)  # one pending login per account: a new link replaces the old one
    folder = config_dir(name)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    argv = [settings.claude_bin, "auth", "login", "--console" if console else "--claudeai"]
    if email := str(email or "").strip():
        argv += ["--email", email]
    proc = await asyncio.create_subprocess_exec(
        *argv,
        env=_env(name),
        cwd=str(folder),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    login = Login(name=name, proc=proc)
    login.reader = asyncio.create_task(_read(login))
    deadline = time.monotonic() + URL_WAIT_S
    while not login.url and proc.returncode is None and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
    if not login.url:
        await _kill(login)
        raise AccountError("Claude Code did not give a login link." + (f"\n{_tail(login)}" if login.output else ""))
    login.reaper = asyncio.create_task(_expire(login))
    _logins[name] = login
    return {"name": name, "url": login.url, "expires_in_s": LOGIN_TTL_S}


async def finish_login(name: str, code: str) -> dict:
    """Give the pending login the code from the page, wait for Claude Code to finish, and return the account status."""
    name = check_name(name)
    code = re.sub(r"\s+", "", str(code or ""))
    if not code:
        raise AccountError("Paste the whole code from the page, including the # in the middle.")
    login = _logins.get(name)
    if login is None or login.proc.returncode is not None:
        _logins.pop(name, None)
        raise AccountError(f"No login is waiting for {name!r} (it may have expired). Start a new one for a fresh link.")
    assert login.proc.stdin is not None
    mark = len(login.output)
    try:
        login.proc.stdin.write(code.encode() + b"\n")
        await login.proc.stdin.drain()
        await asyncio.wait_for(login.proc.wait(), CODE_WAIT_S)
    except (OSError, TimeoutError):
        pass
    if login.reader:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(login.reader, 2)
    _logins.pop(name, None)
    reply = Login(name=name, proc=login.proc, output=login.output[mark:])
    await _kill(login)
    result = await status(name)
    if not result.get("logged_in"):
        detail = _tail(reply) or "Claude Code did not accept the code."
        raise AccountError(f"The login for {name!r} did not finish:\n{detail}\nStart a new login for a fresh link.")
    return result


async def logout(name: str) -> dict:
    name = check_name(name)
    await cancel_login(name)
    if name not in names():
        raise AccountError(f"There is no Claude account called {name!r}.")
    with contextlib.suppress(OSError, TimeoutError):
        proc = await asyncio.create_subprocess_exec(
            settings.claude_bin,
            "auth",
            "logout",
            env=_env(name),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), STATUS_WAIT_S)
    return await status(name)


async def remove(name: str) -> None:
    """Log out and delete an added account's folder (its sessions too). Default and the active account are kept."""
    name = check_name(name)
    if name == DEFAULT:
        raise AccountError("The default account is Claude Code's own folder; it can be logged out but not removed.")
    if name == active():
        raise AccountError(f"{name!r} is the active account. Switch to another one first.")
    await logout(name)
    folder = config_dir(name)
    if folder.parent == ACCOUNTS_DIR and folder.is_dir():
        shutil.rmtree(folder)


def shutdown() -> None:
    for login in list(_logins.values()):
        if login.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                login.proc.kill()
    _logins.clear()
