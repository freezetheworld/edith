"""adb tools: look at and operate any Android device the adb server can see (USB, or wireless debugging over the network).

Questions that only look (getprop, dumpsys, pm list ...) run freely; anything that changes the device is a DANGER call, approved per
autonomy mode like shell_run. Factory resets and disk wipes are refused in every mode. Engine: app/features/devices/adb/kit.py.
"""

import time

from app.agent.registry import tool
from app.agent.types import DANGER, READ, ToolContext, ToolResult
from app.features.devices import rules as devices
from app.features.devices.adb import kit as adbkit

DEVICE = {"type": "string", "description": "Serial from adb_devices. Optional when exactly one device is ready."}


def _fail(res: adbkit.Result, what: str) -> ToolResult:
    detail = devices.trim(res.err or res.text, 1200)
    return ToolResult(
        text=f"{what} failed"
        + (f" ({res.kind})" if res.kind else "")
        + f": {res.hint or detail}"
        + (f"\n{detail}" if res.hint and detail else ""),
        ok=False,
        summary=f"{what}: {res.kind or 'failed'}",
    )


async def _shell_risk(args: dict, ctx: ToolContext) -> str:
    return READ if adbkit.classify(str(args.get("command", ""))) == adbkit.READ else DANGER


async def _describe_shell(args: dict, ctx: ToolContext) -> str:
    return f"On the Android device {args.get('device') or '(the connected one)'}: adb shell {str(args.get('command', ''))[:300]}"


@tool(
    "adb_devices",
    "List the Android devices adb can see (USB and wireless): serial, state, model.",
    {"type": "object", "properties": {}},
)
async def adb_devices(args: dict, ctx: ToolContext) -> ToolResult:
    rows = await adbkit.devices()
    if not rows:
        return ToolResult(
            text="No devices. Plug one in with USB debugging on, or use adb_connect host:port for wireless debugging.",
            summary="No adb devices",
        )
    lines = [
        f"- {r['serial']}  {r['state']}  {r['model'] or r['product'] or '?'}  ({r['transport']})"
        + ("  <- unlock it and accept the debugging prompt" if r["state"] == "unauthorized" else "")
        for r in rows
    ]
    return ToolResult(text="Devices:\n" + "\n".join(lines), summary=f"{len(rows)} adb device(s)")


@tool(
    "adb_connect",
    "Connect adb to a device over the network (wireless debugging or adb-over-TCP), e.g. 192.168.0.214:5555. If the device needs pairing first "
    "(Android 11+), use adb_pair.",
    {
        "type": "object",
        "properties": {"address": {"type": "string", "description": "host:port"}},
        "required": ["address"],
    },
    risk=DANGER,
    describe=lambda args, ctx: _describe_connect(args),
)
async def adb_connect(args: dict, ctx: ToolContext) -> ToolResult:
    address = str(args.get("address", "")).strip()
    if not address or address.startswith("-") or " " in address:
        return ToolResult(text="Give an address like 192.168.0.214:5555.", ok=False, summary="Bad address")
    res = await adbkit.connect(address)
    ok = res.code == 0 and (
        "connected" in res.text.lower() and "cannot" not in res.text.lower() and "failed" not in res.text.lower()
    )
    return ToolResult(
        text=devices.trim(res.text or res.err, 600) or "No answer.",
        ok=ok,
        summary=f"{'Connected' if ok else 'Could not connect'} {address}",
    )


async def _describe_connect(args: dict) -> str:
    return f"Connect adb to {args.get('address', '')}"


@tool(
    "adb_pair",
    "Pair with an Android 11+ device for wireless debugging using the pairing address and 6-digit code shown on the device, then adb_connect to its main port.",
    {
        "type": "object",
        "properties": {
            "address": {"type": "string", "description": "host:port of the PAIRING dialog"},
            "code": {"type": "string"},
        },
        "required": ["address", "code"],
    },
    risk=DANGER,
    describe=lambda args, ctx: _describe_connect(args),
)
async def adb_pair(args: dict, ctx: ToolContext) -> ToolResult:
    address, code = str(args.get("address", "")).strip(), str(args.get("code", "")).strip()
    if not address or address.startswith("-") or not code.isdigit():
        return ToolResult(
            text="Give the pairing address (host:port) and the numeric code.", ok=False, summary="Bad pairing details"
        )
    res = await adbkit.pair(address, code)
    ok = "successfully paired" in res.text.lower()
    return ToolResult(text=devices.trim(res.text or res.err, 600), ok=ok, summary="Paired" if ok else "Pairing failed")


@tool(
    "adb_shell",
    "Run a shell command on an Android device (`adb shell`). Questions that only look (getprop, dumpsys, pm list, settings get, ls, logcat -d ...) run without "
    "asking; anything that changes the device (input, am, pm install/uninstall, settings put, rm, reboot, svc ...) needs the owner's approval. Factory resets and "
    "wipes are refused.",
    {
        "type": "object",
        "properties": {
            "command": {"type": "string"},
            "device": DEVICE,
            "timeout": {"type": "integer", "description": "Seconds, 1-300 (default 30)."},
        },
        "required": ["command"],
    },
    risk=_shell_risk,
    describe=_describe_shell,
)
async def adb_shell(args: dict, ctx: ToolContext) -> ToolResult:
    command = str(args.get("command", "")).strip()
    if not command:
        return ToolResult(text="Give a command.", ok=False, summary="No command")
    if why := adbkit.refuse_reason(command):
        return ToolResult(text=why, ok=False, summary="Blocked command")
    try:
        serial = await adbkit.pick(str(args.get("device") or ""))
        timeout = max(1, min(int(args.get("timeout") or 30), 300))
    except (ValueError, TypeError) as exc:
        return ToolResult(text=str(exc), ok=False, summary="No device")
    res = await adbkit.shell(serial, command, timeout)
    if res.kind:
        return _fail(res, "adb shell")
    parts = [f"[{serial}] exit {res.code} · {res.secs:.1f}s"]
    if res.text.strip():
        parts.append(devices.trim(res.text))
    if res.err.strip():
        parts += ["--- stderr ---", devices.trim(res.err, 2000)]
    return ToolResult(text="\n".join(parts), ok=res.code == 0, summary=f"{serial}: `{command[:40]}` (exit {res.code})")


def _copy_tool(verb: str):
    async def describe(args: dict, ctx: ToolContext) -> str:
        return f"{verb} {args.get('file') or args.get('remote_path', '')} on the Android device {args.get('device') or '(the connected one)'}"

    return describe


@tool(
    "adb_push",
    "Copy a file from the transfers folder to an Android device. `file` is a plain name in the transfers folder; `remote_path` is where it goes on the device (e.g. /sdcard/Download/x.apk).",
    {
        "type": "object",
        "properties": {"file": {"type": "string"}, "remote_path": {"type": "string"}, "device": DEVICE},
        "required": ["file", "remote_path"],
    },
    risk=DANGER,
    describe=_copy_tool("Push"),
)
async def adb_push(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        local = devices.local_file(str(args.get("file", "")), must_exist=True)
        serial = await adbkit.pick(str(args.get("device") or ""))
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary="Can't push")
    remote = str(args.get("remote_path", ""))
    if remote.startswith("-"):
        return ToolResult(text="The remote path must not start with a dash.", ok=False, summary="Bad path")
    res = await adbkit.push(serial, str(local), remote)
    if res.code:
        return _fail(res, "adb push")
    return ToolResult(
        text=f"Pushed {local.name} to {serial}:{args.get('remote_path')}.\n{res.err.strip() or res.text.strip()}".strip(),
        summary=f"Pushed {local.name} to {serial}",
    )


@tool(
    "adb_pull",
    "Copy a file from an Android device into the transfers folder. `remote_path` is on the device; `file` is the plain name to save it as.",
    {
        "type": "object",
        "properties": {"remote_path": {"type": "string"}, "file": {"type": "string"}, "device": DEVICE},
        "required": ["remote_path", "file"],
    },
    risk=DANGER,
    describe=_copy_tool("Pull"),
)
async def adb_pull(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        local = devices.local_file(str(args.get("file", "")), must_exist=False)
        serial = await adbkit.pick(str(args.get("device") or ""))
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary="Can't pull")
    remote = str(args.get("remote_path", ""))
    if remote.startswith("-"):
        return ToolResult(text="The remote path must not start with a dash.", ok=False, summary="Bad path")
    res = await adbkit.pull(serial, remote, str(local))
    if res.code:
        return _fail(res, "adb pull")
    return ToolResult(
        text=f"Pulled {args.get('remote_path')} from {serial} to transfers/{local.name} ({local.stat().st_size if local.exists() else 0:,} bytes).",
        summary=f"Pulled {local.name} from {serial}",
    )


@tool(
    "adb_install",
    "Install (or update) an APK from the transfers folder on an Android device.",
    {
        "type": "object",
        "properties": {
            "file": {"type": "string", "description": "APK name in the transfers folder."},
            "device": DEVICE,
        },
        "required": ["file"],
    },
    risk=DANGER,
    describe=_copy_tool("Install"),
)
async def adb_install(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        local = devices.local_file(str(args.get("file", "")), must_exist=True)
        serial = await adbkit.pick(str(args.get("device") or ""))
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary="Can't install")
    res = await adbkit.install(serial, str(local))
    ok = res.code == 0 and "success" in res.text.lower()
    return ToolResult(
        text=devices.trim(res.text or res.err, 800),
        ok=ok,
        summary=f"{'Installed' if ok else 'Install failed:'} {local.name} on {serial}",
    )


@tool(
    "adb_screenshot",
    "Take a screenshot of an Android device and save it as a PNG in the transfers folder (screens/). Returns the file name.",
    {"type": "object", "properties": {"device": DEVICE}},
    risk=DANGER,
    describe=_copy_tool("Screenshot"),
)
async def adb_screenshot(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        serial = await adbkit.pick(str(args.get("device") or ""))
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary="No device")
    res = await adbkit.screenshot(serial)
    if res.code or not res.out.startswith(b"\x89PNG"):
        return _fail(res, "adb screenshot")
    name = f"screens/{serial.replace(':', '_')}-{time.strftime('%Y%m%d-%H%M%S')}.png"
    path = devices.local_file(name, must_exist=False)
    path.write_bytes(res.out)
    return ToolResult(
        text=f"Saved screenshot of {serial}: transfers/{name} ({len(res.out):,} bytes).",
        summary=f"Screenshot of {serial}",
    )
