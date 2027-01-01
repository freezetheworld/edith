"""Live view of the in-app browser. Frames and the tab list go out; when the person takes control, their input comes in.

The view is passive: it shows a browser that is already running and never starts one. Starting is a deliberate act (the
Start button, or an agent that needs the browser)."""

import asyncio
import base64
import contextlib
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.features.browser.engine import browser
from app.foundation.config import settings

router = APIRouter()
log = logging.getLogger(__name__)


class Screencast:
    """Chromium pushes a frame whenever the page it shows changes (Page.startScreencast), so the view keeps up with
    typing and scrolling. The old loop took a full screenshot every 0.25 s (and a second sharp one), about 3 frames a
    second at best. Follows the tab being viewed; only the newest frame is kept."""

    def __init__(self, quality: int = 75, every_nth: int = 1, max_width: int | None = None) -> None:
        self.page = None
        self.cdp = None
        self.frames: asyncio.Queue[bytes] = asyncio.Queue(maxsize=1)
        # The dashboard takes every frame at full size; a client may ask for fewer, smaller ones.
        self.params: dict = {"format": "jpeg", "quality": quality, "everyNthFrame": every_nth}
        if max_width:
            self.params |= {"maxWidth": max_width, "maxHeight": max_width * 2}

    async def follow(self, page) -> None:
        if page is self.page and self.cdp is not None:
            return
        await self.stop()
        cdp = await page.context.new_cdp_session(page)

        def on_frame(ev: dict) -> None:
            asyncio.ensure_future(cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]}))
            if self.frames.full():
                self.frames.get_nowait()
            self.frames.put_nowait(base64.b64decode(ev["data"]))

        cdp.on("Page.screencastFrame", on_frame)
        await cdp.send("Page.startScreencast", self.params)
        self.page, self.cdp = page, cdp

    async def stop(self) -> None:
        if self.cdp is not None:
            with contextlib.suppress(Exception):
                await self.cdp.send("Page.stopScreencast")
                await self.cdp.detach()
        self.page = self.cdp = None


async def send_frames(ws: WebSocket, state: dict, cast: Screencast) -> None:
    """Frames, page metadata and the tab list, out to one socket until it closes. `state["paused"]` stops the cast
    without closing anything (a hidden dashboard tab, a phone with the browser off its stage)."""

    async def pump() -> None:  # frames go out the moment Chromium paints them (up to 60 a second)
        while True:
            frame = await cast.frames.get()
            await ws.send_bytes(frame)

    pumping = asyncio.create_task(pump())
    last_meta, last_tabs, tabs_at, polled = None, None, 0.0, b""
    try:
        while True:
            try:
                if state["paused"]:
                    await cast.stop()
                    await asyncio.sleep(0.5)
                    continue
                page = await browser.page(start=False)
                if page is None:  # nothing is running: say so, once, and look again in a moment
                    await cast.stop()
                    idle = {"idle": True}
                    if idle != last_meta:
                        await ws.send_json(idle)
                        await ws.send_json({"tabs": [], "agent": None, "view": None})
                        last_meta, last_tabs = idle, None
                    await asyncio.sleep(1)
                    continue
                view = browser._view_page() or page
                try:
                    await cast.follow(view)  # a different tab is being viewed: the cast moves with it
                except Exception:  # no screencast here (an odd target): fall back to screenshots
                    log.warning("screencast unavailable, falling back to screenshots", exc_info=True)
                    await cast.stop()
                    shot = await browser.frame()
                    if shot and shot[0] != polled:
                        polled = shot[0]
                        await ws.send_bytes(polled)
                if browser.cdp:
                    await browser._sync_viewport(view)  # clicks are mapped with the page's real size
                meta = {
                    "url": view.url,
                    "title": await view.title(),
                    "tab": browser.view_id,
                    "control": browser.human_in_control,
                    "mode": "cdp" if browser.cdp else "idle",
                    "cursor": browser.cursor if browser.cursor and time.time() - browser.cursor["t"] < 4 else None,
                    "w": browser.viewport["width"],
                    "h": browser.viewport["height"],
                }
                if meta != last_meta:
                    await ws.send_json(meta)
                    last_meta = meta
                if time.monotonic() - tabs_at >= 1.0:  # reading every tab's title and icon is not free: once a second
                    tabs_at = time.monotonic()
                    tabs = {"tabs": await browser.tabs_info(), "agent": browser.agent_tab, "view": browser.view_id}
                    if tabs != last_tabs:
                        await ws.send_json(tabs)
                        last_tabs = tabs
            except WebSocketDisconnect:
                return
            except Exception:
                await cast.stop()
                await asyncio.sleep(1)
            await asyncio.sleep(0.3)
    finally:
        pumping.cancel()
        await cast.stop()


@router.websocket("/api/v1/browser/stream")
async def stream(ws: WebSocket) -> None:
    # A page here can drive a signed-in browser, so only the dashboard's own origins (and the token, when set) connect.
    origin = ws.headers.get("origin")
    if origin and origin not in settings.cors_origins:
        await ws.close(code=4403)
        return
    if settings.api_token and ws.query_params.get("token") != settings.api_token:
        await ws.close(code=4401)
        return
    await ws.accept()
    state = {"paused": False}  # paused: the dashboard tab is hidden, so send nothing and spend nothing

    async def handle(kind: str | None, msg: dict) -> None:
        # Things that are always allowed: looking, and managing tabs from the dashboard.
        if kind == "pause":
            state["paused"] = True
        elif kind == "resume":
            state["paused"] = False
        elif kind == "viewport":
            await browser.set_viewport(int(msg["w"]), int(msg["h"]))
        elif kind == "start":
            await browser.start()
        elif kind == "view":
            with contextlib.suppress(ValueError):
                browser.set_view(msg.get("tab"))
        elif kind == "agent_tab":
            with contextlib.suppress(ValueError):
                await browser.tab_switch(str(msg["tab"]))
        elif kind == "close_tab":
            with contextlib.suppress(ValueError):
                await browser.tab_close(str(msg["tab"]))
        elif kind == "new_tab":
            browser.touch()
            tab = await browser.tab_new(str(msg["url"]) if msg.get("url") else None)
            browser.set_view(tab)
        elif kind == "control":
            browser.human_in_control = bool(msg.get("on"))
            if browser.human_in_control:
                browser.touch()
        elif browser.human_in_control:  # input is view-only unless the person has taken control
            browser.touch()
            if kind == "click":
                await browser.click_at(float(msg["x"]), float(msg["y"]))
            elif kind == "type":
                await browser.type_text(str(msg["text"]))
            elif kind == "key":
                await browser.press(str(msg["key"]), view=True)
            elif kind == "scroll":
                await browser.scroll(int(msg["dy"]), view=True)
            elif kind == "goto":
                await browser.goto(str(msg["url"]), view=True)

    sender = asyncio.create_task(send_frames(ws, state, Screencast()))
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            try:
                await handle(kind, msg)
            except WebSocketDisconnect:
                raise
            except Exception:  # one failed click or key must not drop the connection (and the person's control)
                log.warning("live view input %s failed", kind, exc_info=True)
                with contextlib.suppress(Exception):
                    await ws.send_json({"error": f"That {kind} did not go through. Try again."})
    except WebSocketDisconnect:
        pass
    finally:
        browser.human_in_control = False
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sender
