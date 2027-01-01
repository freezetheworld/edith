"""An in-memory Store: for tests, and for runs that need no persistence."""

import itertools

from app.core.events import Event


class MemoryStore:
    def __init__(self) -> None:
        self._events: dict[int, list[Event]] = {}
        self._ids = itertools.count(1)

    def append(self, event: Event) -> Event:
        event.id = next(self._ids)
        self._events.setdefault(event.session, []).append(event)
        return event

    def read(self, session: int) -> list[Event]:
        return list(self._events.get(session, []))
