"""The phone's event stream: the dashboard's SSE, reduced to the types a chat screen draws.

Same mechanics as app/api/events.py (`retry: 1500`, a `: ping` comment every 15 s, `bus.CLOSED` ends the stream, the queue
is unsubscribed in a `finally`, proxy buffering off), with two differences:

  * it is authenticated by the device token (headers, never a query string, so no token can end up in a proxy log);
  * it forwards only `ALLOWED`. Orchestra missions, Claude, projects and the rest are the desktop's business. A phone that
    does not understand an event must not have to care that it arrived.

A revoked device's open streams are closed at once by `close_device` (the CLI and Settings → Unpair both call it), and every
ping is a chance to notice a revocation that happened in another process.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.agent import live_bus as bus
from app.features.mobile.auth import device_active, require_device
from app.features.mobile.models import MobileDevice

router = APIRouter()

ALLOWED = frozenset(
    {"session", "deleted", "message", "delta", "reasoning", "route", "web", "terminal", "panels", "panels_changed"}
)
PING_S = 15
RUN_TITLE = "Scheduled: "  # the title agent/scheduler.py gives a run's chat


def scheduled_run(event: dict) -> bool:
    """A scheduled run's chat appearing: the phone keeps runs under Schedule, so it is not announced as a new chat."""
    if event.get("type") != "session":
        return False
    chat = event.get("session") or {}
    return not chat.get("parent_id") and str(chat.get("title", "")).startswith(RUN_TITLE)


_queues: dict[str, set[asyncio.Queue]] = {}


def close_device(device_id: str) -> None:
    """End this device's streams now (a revocation must not wait for the next ping)."""
    for queue in list(_queues.get(device_id, ())):
        _end(queue)


def online(device_id: str) -> bool:
    """Whether this device has an event stream open right now (the app is in the foreground)."""
    return bool(_queues.get(device_id))


def _end(queue: asyncio.Queue) -> None:
    """Put the bus's close marker on a queue, making room if it is full (what live_bus does for a lagging client)."""
    while True:
        try:
            queue.put_nowait(bus.CLOSED)
            return
        except asyncio.QueueFull:
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                return


def _register(device_id: str, queue: asyncio.Queue) -> None:
    _queues.setdefault(device_id, set()).add(queue)


_last_seen_close: dict[str, float] = {}  # device id → monotonic time its last stream closed


def _forget(device_id: str, queue: asyncio.Queue) -> None:
    queues = _queues.get(device_id)
    if not queues:
        return
    queues.discard(queue)
    if not queues:
        _queues.pop(device_id, None)
        _last_seen_close[device_id] = time.monotonic()


def recent(device_id: str, within_s: float) -> bool:
    """Whether this device's stream closed within the last `within_s` seconds: the phone was in hand just now, so a
    push would arrive seconds after the person stopped looking at the very chat it talks about."""
    closed = _last_seen_close.get(device_id)
    return closed is not None and time.monotonic() - closed < within_s


async def frames(
    queue: asyncio.Queue, device_id: str, active: Callable[[str], bool] = device_active
) -> AsyncIterator[str]:
    """The SSE body. `active` is injected so a test can drive it without a database."""
    try:
        yield "retry: 1500\n\n"
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=PING_S)
            except TimeoutError:
                if not await asyncio.to_thread(active, device_id):
                    return
                yield ": ping\n\n"
                continue
            if event is bus.CLOSED:  # the server dropped this client for falling behind: end, so it reconnects
                return
            if isinstance(event, dict) and event.get("type") in ALLOWED and not scheduled_run(event):
                yield f"data: {json.dumps(event, default=str)}\n\n"
    finally:
        bus.unsubscribe(queue)


@router.get("/events")
async def events(device: MobileDevice = Depends(require_device)) -> StreamingResponse:
    queue = bus.subscribe()
    _register(device.id, queue)

    async def gen() -> AsyncIterator[str]:
        try:
            async for frame in frames(queue, device.id):
                yield frame
        finally:
            _forget(device.id, queue)

    return StreamingResponse(
        gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
