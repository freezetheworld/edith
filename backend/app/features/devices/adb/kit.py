"""adb for the agent: use any Android device the adb server can see (USB, or wireless debugging over the network).

The adb server is shared with the TV page, so nothing here ever kills it or removes other people's forwards. Rules:
  * read-only questions (getprop, dumpsys, pm list ...) run without asking; everything else is a DANGER call the owner approves;
  * factory resets, wipes and disk writes are refused in every mode (app/features/devices/rules.py);
  * files move only to/from the transfers folder.
"""

import asyncio
import contextlib
import os
import re
import shlex
import signal
import tempfile
import time
from dataclasses import dataclass

from app.features.devices.rules import refuse_reason  # noqa: F401  (re-exported for the tools)
from app.features.terminals import recorder

READ, DANGER = "read", "danger"

# Commands that only look. Each pipe/;/&& segment of a command must start with one of these (or be a pipe sink like head/grep).
_READ_WORDS = {
    "getprop",
    "uname",
    "uptime",
    "id",
    "whoami",
    "date",
    "df",
    "du",
    "ls",
    "stat",
    "ps",
    "pidof",
    "free",
    "ip",
    "ifconfig",
    "netstat",
    "dumpsys",
    "wm",
    "getenforce",
    "lsmod",
    "printenv",
    "env",
    "hostname",
    "pwd",
    "which",
    "type",
    "file",
    "md5sum",
    "sha1sum",
    "sha256sum",
    "nproc",
}
_SINKS = {
    "head",
    "tail",
    "grep",
    "egrep",
    "fgrep",
    "wc",
    "sort",
    "uniq",
    "cut",
    "tr",
    "awk",
    "sed",
    "less",
    "more",
    "tee",
}
_PM_READ = {"list", "path", "dump", "resolve-activity", "get-install-location", "get-max-users"}
_SETTINGS_READ = {"get", "list"}
_CAT_OK = re.compile(r"^/(?:proc|sys|system/build\.prop|vendor/build\.prop|etc)(?:/|$)")
_SPLIT = re.compile(r"\|\||&&|;|\|")
_NASTY = re.compile(r"[<>`]|\$\(")


def classify(command: str) -> str:
    """READ if every part of the command only looks at things, DANGER otherwise (including anything we can't read confidently)."""
    if not command.strip() or _NASTY.search(command) or "&" in re.sub(r"&&", "", command):
        return DANGER
    for part in _SPLIT.split(command):
        try:
            words = shlex.split(part.strip())
        except ValueError:
            return DANGER
        if not words:
            continue
        first, rest = words[0], words[1:]
        if first in _READ_WORDS or first in _SINKS:
            if first == "sed" and any(w.startswith("-i") for w in rest):
                return DANGER
            if first == "tee":
                return DANGER
            continue
        if first == "pm" and rest and rest[0] in _PM_READ:
            continue
        if first == "settings" and rest and rest[0] in _SETTINGS_READ:
            continue
        if (
            first == "cmd"
            and len(rest) >= 2
            and rest[0] == "package"
            and rest[1] in {"list", "path", "resolve-activity"}
        ):
            continue
        if first == "cat" and rest and all(_CAT_OK.match(w) for w in rest if not w.startswith("-")):
            continue
        if first == "logcat" and ("-d" in rest or "-t" in rest) and "-c" not in rest and "-G" not in rest:
            continue
        if first == "getevent" and "-p" in rest:
            continue
        return DANGER
    return READ


@dataclass
class Result:
    code: int
    out: bytes
    err: str
    secs: float
    kind: str = ""
    hint: str = ""

    @property
    def text(self) -> str:
        return self.out.decode(errors="replace")


def _classify_error(err: str) -> tuple[str, str]:
    low = err.lower()
    if "unauthorized" in low:
        return (
            "unauthorized",
            "The device has not authorized this computer. Unlock it and accept the 'Allow USB debugging' prompt (tick 'always allow').",
        )
    if "offline" in low:
        return "offline", "The device is offline. Replug it, or run adb_connect again for a wireless device."
    if "no devices" in low or "device not found" in low or "not found" in low and "device" in low:
        return "nodevice", "No such device is connected. Use adb_devices, or adb_connect host:port for a wireless one."
    if "more than one device" in low:
        return "ambiguous", "More than one device is connected: pass `device` (a serial from adb_devices)."
    if "connection refused" in low or "cannot connect" in low or "failed to connect" in low or "timed out" in low:
        return (
            "network",
            "Could not reach the device. Check it is on, on the same network, and that wireless debugging / adb over TCP is enabled.",
        )
    return "", ""


async def _adb(args: list[str], timeout: float = 30.0, serial: str = "", show: tuple[str, str] | None = None) -> Result:
    """`show` is (shell, command) for a command the Terminals panel should show."""
    cmd = ["adb", *(["-s", serial] if serial else []), *args]
    started = time.monotonic()
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True
            )
        except FileNotFoundError:
            return Result(
                -1, b"", "adb is not installed on this machine.", 0.0, "missing", "Install adb (android-tools-adb)."
            )
        async with recorder.recording(
            *(show or ("", "")), [out, err], user="shell", host=serial or "android", cwd="/"
        ) as rec:
            try:
                await asyncio.wait_for(proc.wait(), timeout=timeout)
                rec.done(proc.returncode)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                await proc.wait()
                rec.done(None, f"Timed out after {timeout:.0f}s and was killed")
                out.seek(0)
                return Result(
                    -1,
                    out.read(400_000),
                    "",
                    time.monotonic() - started,
                    "timeout",
                    f"Timed out after {timeout:.0f}s and was killed.",
                )
        out.seek(0)
        err.seek(0)
        so, se = out.read(8_000_000), err.read(40_000).decode(errors="replace")
    kind, hint = _classify_error(se + so[:300].decode(errors="replace")) if proc.returncode else ("", "")
    return Result(proc.returncode or 0, so, se, time.monotonic() - started, kind, hint)


async def devices() -> list[dict]:
    res = await _adb(["devices", "-l"], timeout=10)
    rows = []
    for line in res.text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        info = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        rows.append(
            {
                "serial": parts[0],
                "state": parts[1],
                "model": info.get("model", ""),
                "product": info.get("product", ""),
                "transport": "network" if re.match(r"^[\w.\-\[\]:]+:\d+$", parts[0]) else "usb",
            }
        )
    return rows


async def pick(serial: str = "") -> str:
    """The serial to use: the one asked for, or the only device that is ready. Raises ValueError with what to do."""
    rows = await devices()
    ready = [r for r in rows if r["state"] == "device"]
    if serial:
        match = next((r for r in rows if r["serial"] == serial), None)
        if not match:
            raise ValueError(
                f"No device {serial}. Connected: {', '.join(r['serial'] for r in rows) or 'none'}. adb_connect host:port adds a wireless one."
            )
        if match["state"] != "device":
            _, hint = _classify_error(match["state"])
            raise ValueError(f"{serial} is {match['state']}. {hint}")
        return serial
    if len(ready) == 1:
        return ready[0]["serial"]
    if not ready:
        bad = [f"{r['serial']} ({r['state']})" for r in rows]
        raise ValueError(
            "No device is ready."
            + (f" Seen: {', '.join(bad)}." if bad else " Nothing is connected over USB or the network.")
            + " Use adb_connect host:port for a wireless device."
        )
    raise ValueError(f"More than one device is ready ({', '.join(r['serial'] for r in ready)}): pass `device`.")


async def shell(serial: str, command: str, timeout: float = 30.0) -> Result:
    return await _adb(["shell", command], timeout=timeout + 3, serial=serial, show=(f"Phone: {serial}", command))


async def connect(address: str) -> Result:
    return await _adb(["connect", address], timeout=12)


async def pair(address: str, code: str) -> Result:
    return await _adb(["pair", address, code], timeout=20)


async def disconnect(address: str) -> Result:
    return await _adb(["disconnect", address], timeout=8)


async def push(serial: str, local: str, remote: str) -> Result:
    return await _adb(["push", local, remote], timeout=300, serial=serial)


async def pull(serial: str, remote: str, local: str) -> Result:
    return await _adb(["pull", remote, local], timeout=300, serial=serial)


async def install(serial: str, apk: str) -> Result:
    return await _adb(["install", "-r", apk], timeout=300, serial=serial)


async def screenshot(serial: str) -> Result:
    return await _adb(["exec-out", "screencap", "-p"], timeout=20, serial=serial)
