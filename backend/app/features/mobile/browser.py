"""The phone watching EDITH's browser: the dashboard's live view, reduced to looking.

`WS /api/v1/mobile/browser` sends exactly what `/api/v1/browser/stream` sends (JPEG screencast frames as binary messages;
`{url, title, cursor, w, h, ...}`, `{tabs, agent, view}` and `{idle: true}` as JSON), through the same `send_frames` loop,
with two differences:

  * it is authenticated by the device token in headers, like every other facade route (never a query string);
  * the socket is **watch only**. The only messages it accepts are `pause` and `resume`. Clicking, typing, taking control
    and starting the browser stay on the desktop: the facade lets the phone look at what EDITH does, not drive it.

Tabs are the one exception, over plain HTTP: the phone may choose which tab it looks at (`PUT /mobile/browser/view`) and
close a tab (`DELETE /mobile/browser/tabs/{tab}`), exactly what the dashboard's tab strip does. Both answer with the fresh
`{tabs, agent, view}`, so the phone redraws at once instead of waiting for the socket's next tab poll.

Frames are sized for a phone (at most 1000 px wide, every second frame painted), so a cellular link keeps up.
"""

import asyncio
import contextlib
import logging

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from app.features.browser.engine import browser
from app.features.browser.router_ws import Screencast, send_frames
from app.features.mobile.auth import require_device
from app.features.mobile.models import MobileDevice

router = APIRouter()
log = logging.getLogger("sanctuary.mobile")

MAX_WIDTH = 1000
EVERY_NTH = 2
QUALITY = 60


def _device_id(ws: WebSocket) -> str | None:
    """The device behind a socket, or None. The same check as `require_device`, which a WebSocket cannot raise through."""
    try:
        device = require_device(ws.headers.get("authorization"), ws.headers.get("x-edith-device"))
    except HTTPException:
        return None
    return device.id


@router.websocket("/browser")
async def browser_view(ws: WebSocket) -> None:
    device = await asyncio.to_thread(_device_id, ws)
    if device is None:
        await ws.close(code=4401)
        return
    await ws.accept()
    state = {"paused": False}
    sender = asyncio.create_task(
        send_frames(ws, state, Screencast(quality=QUALITY, every_nth=EVERY_NTH, max_width=MAX_WIDTH))
    )
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type") if isinstance(msg, dict) else None
            if kind == "pause":
                state["paused"] = True
            elif kind == "resume":
                state["paused"] = False
            # Anything else is ignored, never an error: the phone cannot drive the browser.
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        sender.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sender


# ---------- tabs ----------


class ViewBody(BaseModel):
    tab: str | None = None  # None (or EDITH's own tab) follows her again


async def _tabs() -> dict:
    return {"data": {"tabs": await browser.tabs_info(), "agent": browser.agent_tab, "view": browser.view_id}}


@router.put("/browser/view")
async def view_tab(body: ViewBody, device: MobileDevice = Depends(require_device)) -> dict:
    """Look at another tab. Only what is shown changes: EDITH keeps working in hers."""
    if await browser.page(start=False) is None:
        raise HTTPException(409, "The browser isn't running.")
    try:
        browser.set_view(body.tab)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return await _tabs()


@router.delete("/browser/tabs/{tab}")
async def close_tab(tab: str, device: MobileDevice = Depends(require_device)) -> dict:
    if await browser.page(start=False) is None:
        raise HTTPException(409, "The browser isn't running.")
    try:
        await browser.tab_close(tab)
    except ValueError as e:  # unknown tab, or the only one left
        raise HTTPException(409, str(e)) from e
    log.info("phone closed browser tab %s (device %s)", tab, device.id)
    return await _tabs()
