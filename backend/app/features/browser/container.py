"""The agent's browser runs in Docker: kernel-images' chromium-headful (Apache-2.0, github.com/kernel/kernel-images).

A real, non-headless Chromium on its own virtual X display inside a container. Sites see a normal desktop browser (real
screen, WebGL, visible page), and nothing ever appears on the owner's desktop: there is no window to hide or park.
The engine only attaches to its DevTools port; this module starts and stops the container.

- The profile (sign-ins, cookies) lives on the host in ``.agent-browser/user-data`` and survives every restart.
- Every start is a fresh container: ``docker restart`` leaves a stale X lock behind and the display never comes back.
- Ports are bound to 127.0.0.1 only. Chromium keeps its own sandbox (it needs SYS_ADMIN for user namespaces), so the
  container is never ``--privileged``.
"""

import asyncio
import contextlib
import json
import os
import socket
import time
from urllib.parse import urlparse

import httpx

from app.foundation.config import settings

NAME = "sanctuary-agent-browser"
START_TIMEOUT = 45.0
SCREEN = (1920, 1080)  # the most common desktop resolution: the least remarkable screen to present
FLAGS = [
    "--user-data-dir=/home/kernel/user-data",
    "--disable-dev-shm-usage",
    "--start-maximized",
    "--remote-allow-origins=*",
    "--disable-search-engine-choice-screen",
    "--no-first-run",
    # No GPU in the container: software WebGL. A browser with no WebGL at all is a louder tell than SwiftShader.
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
]


def _home() -> str:
    return os.path.abspath(settings.agent_browser_dir)


def _cdp_port() -> int:
    return urlparse(settings.browser_cdp_url).port or 9230


async def _docker(*args: str, timeout: float = 60) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        "docker", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return 1, f"docker {args[0]} timed out"
    return proc.returncode or 0, out.decode(errors="replace").strip()


def port_open() -> bool:
    with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", _cdp_port()), timeout=0.3):
        return True
    return False


async def running() -> bool:
    if not settings.agent_browser_managed:
        return port_open()
    code, out = await _docker("inspect", "-f", "{{.State.Running}}", NAME, timeout=10)
    return code == 0 and out == "true"


async def start() -> None:
    """Start the container (a fresh one) and wait until its DevTools port answers. Raises RuntimeError on failure."""
    if not settings.agent_browser_managed:  # someone else runs it: just wait for its DevTools port
        await _wait_port()
        return
    if await running() and port_open():
        return
    home = _home()
    os.makedirs(os.path.join(home, "user-data"), exist_ok=True)
    flags = os.path.join(home, "flags")
    with open(flags, "w") as f:
        json.dump({"flags": FLAGS}, f)
    await _docker("rm", "-f", NAME, timeout=30)
    code, out = await _docker(
        "run", "-d", "--name", NAME,
        "--cap-add=SYS_ADMIN", "--shm-size=2g", "--memory", "6g",
        "-p", f"127.0.0.1:{_cdp_port()}:9222",
        "-p", f"127.0.0.1:{settings.agent_browser_api_port}:10001",
        "-e", "DISPLAY_NUM=1", "-e", "RUN_AS_ROOT=false", "-e", f"TZ={settings.agent_browser_tz}",
        "-v", f"{home}/user-data:/home/kernel/user-data",
        "--mount", f"type=bind,src={flags},dst=/chromium/flags",
        settings.agent_browser_image,
        timeout=120,
    )  # fmt: skip
    if code != 0:
        raise RuntimeError(f"Could not start the agent browser container: {out[-300:]}")
    await _wait_port()
    # The image starts at 2048x1536 whatever WIDTH/HEIGHT say; its own API sets the real resolution.
    if await _set_screen(restart_chromium=True):
        await asyncio.sleep(1)
        await _wait_port()


async def ensure_screen() -> None:
    """When someone else runs the container (for example docker compose on a server), set its screen on each new connection.

    start() never runs the resize there, and the image comes back at 2048x1536 after any restart (docs/44). Chromium's
    window follows the new size without a restart, so open tabs are kept.
    """
    if not settings.agent_browser_managed:
        await _set_screen(restart_chromium=False)


async def _set_screen(restart_chromium: bool) -> bool:
    with contextlib.suppress(Exception):
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.patch(
                f"http://127.0.0.1:{settings.agent_browser_api_port}/display",
                json={
                    "width": SCREEN[0],
                    "height": SCREEN[1],
                    "refresh_rate": 60,
                    "require_idle": False,
                    "restart_chromium": restart_chromium,
                },
            )
            return r.is_success
    return False


async def _wait_port() -> None:
    deadline = time.monotonic() + START_TIMEOUT
    async with httpx.AsyncClient(timeout=2) as client:
        while time.monotonic() < deadline:
            with contextlib.suppress(Exception):
                if (await client.get(f"http://127.0.0.1:{_cdp_port()}/json/version")).status_code == 200:
                    return
            await asyncio.sleep(0.5)
    raise RuntimeError("The agent browser container did not open its DevTools port in time.")


async def stop() -> None:
    """Remove the container. The profile stays on the host."""
    if not settings.agent_browser_managed:  # not ours to remove; it keeps running
        return
    await _docker("rm", "-f", NAME, timeout=30)
