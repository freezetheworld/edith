"""The one extension mechanism: subscribers on event types.

A subscriber is `fn(event) -> None | Event | Deny | Continue | Stop` (sync or async).
  None      observe only
  Event     rewrite: later subscribers and the core see the new event
  Deny      veto (tool.call)
  Continue  keep going (turn.end)
  Stop      end here
Order: phase "policy" first, then "rewrite", then "observe"; inside a phase by plugin rank, then registration order.
around(type, fn) wraps a call (a tool, a model) for timeouts and retries: `async fn(data, next)`, first registered is outermost.
A policy subscriber that fails denies (fail closed); any other failing subscriber is logged and skipped (fail open).
"""

import asyncio
import inspect
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from app.core.events import Continue, Deny, Event, Stop

log = logging.getLogger("core.bus")

PHASES = {"policy": 0, "rewrite": 1, "observe": 2}


@dataclass
class Outcome:
    event: Event
    deny: Deny | None = None
    again: Continue | None = None
    stop: Stop | None = None
    failures: list[str] = field(default_factory=list)


@dataclass
class _Sub:
    fn: Callable
    phase: int
    timeout: float | None
    order: int
    rank: int = 0


class Bus:
    def __init__(self) -> None:
        self._subs: dict[str, list[_Sub]] = {}
        self._sorted: dict[str, list[_Sub]] = {}  # emit() order per event type, rebuilt only when subscribers change
        self._around: dict[str, list[Callable]] = {}
        self._n = 0

    def on(
        self, type: str, fn: Callable, phase: str = "observe", timeout: float | None = 30.0, rank: int = 0
    ) -> Callable[[], None]:
        """Subscribe; `type` may end in `*` to match a prefix (`tool.*`). Returns a function that removes the subscription."""
        self._n += 1
        sub = _Sub(fn, PHASES[phase], timeout, self._n, rank)
        self._subs.setdefault(type, []).append(sub)
        self._sorted.clear()

        def off() -> None:
            group = self._subs.get(type, [])
            if sub in group:
                group.remove(sub)
            if not group:
                self._subs.pop(type, None)
            self._sorted.clear()

        return off

    def subscribe(self, type: str, phase: str = "observe", timeout: float | None = 30.0):
        def wrap(fn):
            self.on(type, fn, phase, timeout)
            return fn

        return wrap

    def around(self, type: str, fn: Callable) -> Callable[[], None]:
        """Reserved for retries and timeouts around tool.execute and model.call. Nothing registers one yet: the
        providers already fail over inside the model adapter."""
        chain = self._around.setdefault(type, [])
        chain.append(fn)

        def off() -> None:
            if fn in chain:
                chain.remove(fn)

        return off

    async def through(self, type: str, data: dict, inner: Callable):
        """Run inner through the wrappers. A wrapper that breaks before calling next is skipped: a bug in one must not stop the call."""
        chain = list(self._around.get(type, []))

        async def call(i: int):
            if i == len(chain):
                return await inner()
            reached = False

            async def next_():
                nonlocal reached
                reached = True
                return await call(i + 1)

            try:
                return await chain[i](data, next_)
            except Exception as exc:
                if reached:
                    raise
                log.warning("wrapper %r failed on %s: %r", chain[i], type, exc)
                return await call(i + 1)

        return await call(0)

    def _matching(self, type: str) -> list[_Sub]:
        """Subscribers for this type in run order. Cached: every streamed token is an event, and sorting the list for
        each one was pure overhead."""
        cached = self._sorted.get(type)
        if cached is not None:
            return cached
        subs = list(self._subs.get(type, []))
        for pattern, group in self._subs.items():
            if pattern.endswith("*") and pattern != type and type.startswith(pattern[:-1]):
                subs.extend(group)
        ordered = sorted(subs, key=lambda s: (s.phase, s.rank, s.order))
        self._sorted[type] = ordered
        return ordered

    async def emit(self, event: Event) -> Outcome:
        out = Outcome(event)
        for sub in self._matching(event.type):
            try:
                res = sub.fn(out.event)
                if inspect.isawaitable(res):
                    res = await asyncio.wait_for(res, sub.timeout)
            except Exception as exc:  # a broken extension must not crash a turn
                name = getattr(sub.fn, "__qualname__", repr(sub.fn))
                log.warning("subscriber %s failed on %s: %r", name, event.type, exc)
                out.failures.append(f"{name}: {exc!r}")
                if sub.phase == PHASES["policy"]:
                    out.deny = Deny(f"A safety check failed ({name}); refusing to continue.", "Blocked (check failed)")
                    return out
                continue
            if isinstance(res, Event):
                out.event = res
            elif isinstance(res, Deny):
                out.deny = res
                return out
            elif isinstance(res, Continue):
                out.again = out.again or res
                out.event.data["continued"] = True  # later subscribers can see that this turn is already going on
            elif isinstance(res, Stop):
                out.stop = res
                return out
        return out
