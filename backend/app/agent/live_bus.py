"""In-process event bus: the loop, routes and tools publish; the dashboard's event stream (SSE) subscribes.

Events: {"type": "message", "session_id", "message"}  a message was added or changed (upsert by id)
        {"type": "delta", "session_id", "message_id", "text"}  more text for a message being streamed
        {"type": "session", "session": {...}}  a chat's status, title, goal or plan changed
        {"type": "deleted", "session_id"}
"""

import asyncio

_subs: set[asyncio.Queue] = set()
_loop: asyncio.AbstractEventLoop | None = None
# A page's stream names its client id; the page says which missions it shows (watch). An event with a "watch" key (a
# mission id) goes only to the streams of clients watching that mission: heavy per-mission frames never reach a tab
# that is not showing the mission. Every other event still goes to every stream.
_client_of: dict[asyncio.Queue, str] = {}
_watching: dict[str, set[int]] = {}
MAX_WATCH = 16


def bind(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


CLOSED = object()  # put on a dropped client's queue so its stream ends and the browser reconnects and resyncs


def loop() -> asyncio.AbstractEventLoop | None:
    """The event loop the bus (and the runner) live on, or None before the app started."""
    return _loop


def subscribe(client: str = "") -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    _subs.add(q)
    if client:
        _client_of[q] = client
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    _subs.discard(q)
    client = _client_of.pop(q, None)
    if client and client not in _client_of.values():
        _watching.pop(client, None)  # its page reconnects and says again what it shows


def watch(client: str, missions) -> set[int]:
    """The missions this client's page shows now (replaces what it said before)."""
    chosen = {int(m) for m in list(missions)[:MAX_WATCH]}
    if chosen:
        _watching[client] = chosen
    else:
        _watching.pop(client, None)
    return chosen


def watched(mission_id: int) -> bool:
    return any(mission_id in missions for missions in _watching.values())


def _dispatch(event: dict) -> None:
    scope = event.get("watch")
    for q in list(_subs):
        if scope is not None and scope not in _watching.get(_client_of.get(q, ""), ()):
            continue
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:  # a stuck client: drop it and end its stream, so it reconnects and resyncs
            _subs.discard(q)
            _close(q)


def _close(q: asyncio.Queue) -> None:
    """Make room for the close marker: the client is already behind, so what it misses it re-reads on reconnect."""
    while True:
        try:
            q.put_nowait(CLOSED)
            return
        except asyncio.QueueFull:
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                return


def publish(event: dict) -> None:
    """Safe from the event loop and from sync route handlers running in the thread pool."""
    if not _loop or not _loop.is_running():
        return
    try:
        here = asyncio.get_running_loop()
    except RuntimeError:
        here = None
    if here is _loop:
        _dispatch(event)
    else:
        _loop.call_soon_threadsafe(_dispatch, event)


def subscriber_count() -> int:
    return len(_subs)


def call_soon(fn, *args) -> None:
    """Run fn on the event loop's thread. Safe to call from sync route handlers (which run in a thread pool)."""
    if _loop and _loop.is_running():
        _loop.call_soon_threadsafe(fn, *args)
