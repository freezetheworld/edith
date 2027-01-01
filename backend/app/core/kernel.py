"""Plugins that own what they register. Unloading one undoes all of it: listeners, effects, services, registry entries.

A plugin's setup receives a Scope, which offers Bus.on, so an install(bus) function runs unchanged. A plugin that needs a service
waits (pending) until it exists, and goes back to waiting if it is lost. The idea is Cordis's; this is the small part EDITH needs.

Setup and cleanups are sync, so starting or stopping a plugin cannot interleave with anything: no loading or unloading states.

The registries a kernel owns are shared tables (the tool registry, prompt sections, ...). One kernel owns a table at a
time: a new kernel, or one that claim()s them back, first makes the previous owner hand back everything it was holding
and detaches it. So two kernels in one process (tests beside the runner's) never take entries from each other.
"""

import asyncio
import inspect
import logging
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from app.core.bus import Bus
from app.core.events import Event

log = logging.getLogger("core.kernel")

_owners: dict[int, "Kernel"] = {}  # id(registry table) -> the kernel that owns it now


class PluginError(Exception):
    pass


class PluginBusy(PluginError):
    """Chats stayed mid-step for the whole wait, so the plugin was left as it was."""


def _discard(awaitable: Any) -> None:
    """The kernel cannot await it. Closing a coroutine avoids Python's "never awaited" warning on top of our own error."""
    if inspect.iscoroutine(awaitable):
        awaitable.close()


@dataclass
class Plugin:
    name: str
    setup: Callable[["Scope"], None]
    needs: Sequence[str] = ()
    owns: Mapping[str, Sequence[str]] = field(
        default_factory=dict
    )  # registry name -> keys that leave and return with it
    required: bool = False  # the system must not run without it: a failure to start is raised


class Scope:
    """What one activation of a plugin registered. Disposed as a whole, newest first."""

    def __init__(self, kernel: "Kernel", rank: int) -> None:
        self.kernel = kernel
        self.rank = rank
        self.disposers: list[Callable[[], None]] = []
        self.provided: list[str] = []
        self.closed = False

    def _check_open(self) -> None:
        """Nothing would ever undo a registration made after the plugin stopped, so it must not happen."""
        if self.closed:
            raise PluginError("This plugin has stopped, so it cannot register anything more.")

    def on(self, type: str, fn: Callable, phase: str = "observe", timeout: float | None = 30.0) -> Callable:
        self._check_open()
        self.add(self.kernel.bus.on(type, fn, phase, timeout, rank=self.rank))
        return fn

    def around(self, type: str, fn: Callable) -> Callable:
        """Reserved: wraps a tool or model call (tool.execute, model.call). No plugin uses it yet; it keeps its place
        in the chain only until the plugin reloads."""
        self._check_open()
        self.add(self.kernel.bus.around(type, fn))
        return fn

    def add(self, disposer: Callable[[], None]) -> None:
        self._check_open()
        if inspect.iscoroutinefunction(disposer):
            raise PluginError("A cleanup must be sync: the kernel cannot await it.")
        self.disposers.append(disposer)

    def effect(self, start: Callable[[], Callable[[], None] | None]) -> None:
        self._check_open()
        stop = start()
        if inspect.isawaitable(stop):
            _discard(stop)
            raise PluginError("An effect must start synchronously: the kernel cannot await it.")
        if stop:
            self.add(stop)

    def provide(self, name: str, service: Any) -> None:
        self._check_open()
        if name in self.kernel.services:
            raise PluginError(f"The service {name!r} is already provided.")
        self.kernel.services[name] = service
        self.provided.append(name)

    def service(self, name: str) -> Any:
        return self.kernel.service(name)


@dataclass
class _Entry:
    plugin: Plugin
    rank: int
    state: str = "pending"  # pending | active | failed | disposed
    error: str = ""
    scope: Scope | None = None
    saved: dict[str, dict[str, Any]] = field(default_factory=dict)  # registry entries held while not active
    adopted: dict[str, set[str]] = field(default_factory=dict)  # registry keys added at runtime (pack scripts, MCP)


class Kernel:
    def __init__(self, bus: Bus, registries: Mapping[str, dict] | None = None) -> None:
        self.bus = bus
        self._tables = dict(registries or {})  # the shared tables; self.registries is them only while this kernel owns them
        self.registries = dict(self._tables)
        self.services: dict[str, Any] = {}
        self._entries: dict[str, _Entry] = {}
        self._mid_step: dict[int, asyncio.Task | None] = {}
        self._unloads: list[tuple[str, asyncio.Future]] = []
        self._changing = False
        self.claim()
        bus.on("step.start", self._step_started)
        bus.on("step.end", self._step_done)
        bus.on("turn.end", self._step_done)

    def owns_tables(self) -> bool:
        return all(_owners.get(id(table)) is self for table in self._tables.values())

    def claim(self) -> None:
        """Own the shared tables: the previous owner hands back what it holds, then this kernel holds back again
        whatever belongs to its own switched-off plugins."""
        for table in self._tables.values():
            previous = _owners.get(id(table))
            if previous is not None and previous is not self:
                previous._let_go()
            _owners[id(table)] = self
        self.registries = dict(self._tables)
        for entry in self._entries.values():
            if entry.state != "active":
                self._take_owned(entry)

    def _let_go(self) -> None:
        """A newer kernel owns these tables now: put back everything held, and stop touching the shared ones."""
        for entry in self._entries.values():
            for registry, held in entry.saved.items():
                if registry in self.registries:
                    self.registries[registry].update(held)
                held.clear()
        self.registries = {name: {} for name in self._tables}  # detached until it claim()s them back

    def provide(self, name: str, service: Any) -> None:
        """A service from the host (the database, the event store, the approval prompt). It lasts as long as the kernel."""
        if name in self.services:
            raise PluginError(f"The service {name!r} is already provided.")
        self.services[name] = service
        with self._change():
            self._settle()

    def adopt(self, plugin: str, registry: str, key: str) -> None:
        """A registry entry added at runtime that belongs to a plugin (a pack script, an MCP tool): it leaves and
        returns with that plugin. Added while the plugin is off, it is held back at once. Unknown plugins are ignored."""
        entry = self._entries.get(plugin)
        if entry is None or registry not in self.registries:
            return
        entry.adopted.setdefault(registry, set()).add(key)
        table = self.registries[registry]
        if entry.state != "active" and key in table:
            entry.saved.setdefault(registry, {})[key] = table.pop(key)

    def disown(self, plugin: str, registry: str, key: str) -> None:
        """The runtime entry is gone for good (the script was deleted, the server disconnected): forget it."""
        entry = self._entries.get(plugin)
        if entry is None:
            return
        entry.adopted.get(registry, set()).discard(key)
        entry.saved.get(registry, {}).pop(key, None)

    def _step_started(self, e: Event) -> None:
        self._mid_step[e.session] = asyncio.current_task()

    def _step_done(self, e: Event) -> None:
        self._mid_step.pop(e.session, None)
        self._run_waiting_unloads()

    def _running_steps(self) -> list[int]:
        """A turn that crashed or was cancelled never sends step.end or turn.end, so a finished task counts as done."""
        for session, task in list(self._mid_step.items()):
            if task and task.done():
                del self._mid_step[session]
        return sorted(self._mid_step)

    def _run_waiting_unloads(self) -> None:
        """Called the moment the last step ends. It must run here: the next step can start before any waiting task gets a turn."""
        if self._running_steps():
            return
        waiting, self._unloads = self._unloads, []
        for name, done in waiting:
            try:
                self.unmount(name)
            except Exception as exc:
                done.set_exception(exc)
            else:
                done.set_result(None)

    @contextmanager
    def _change(self) -> Iterator[None]:
        """Plugins start and stop one at a time. Without this, a setup that mounts a plugin breaks the loop in _settle."""
        if self._changing:
            raise PluginError("Plugins cannot be mounted or unloaded while another one is starting or stopping.")
        self._changing = True
        try:
            yield
        finally:
            self._changing = False

    def mount(self, plugin: Plugin) -> None:
        with self._change():
            if plugin.name in self._entries:
                raise PluginError(f"A plugin named {plugin.name!r} is already mounted.")
            entry = _Entry(plugin, len(self._entries) + 1)
            self._entries[plugin.name] = entry
            self._take_owned(entry)
            self._settle()

    def unmount(self, name: str) -> None:
        with self._change():
            entry = self._entries[name]
            self._deactivate(entry, "disposed")
            self._settle()

    async def unmount_when_quiet(self, name: str, timeout: float = 30.0) -> None:
        """Unload at the first moment no chat is mid-step, so nothing disappears under a running tool. Raises PluginBusy
        and changes nothing if that moment does not come in time."""
        done = asyncio.get_running_loop().create_future()
        self._unloads.append((name, done))
        end = time.monotonic() + timeout
        try:
            while True:
                self._run_waiting_unloads()  # a turn that crashed sends no step.end, so this has to look as well
                if done.done():
                    return done.result()
                if time.monotonic() >= end:
                    raise PluginBusy(
                        "A chat is still working, so nothing changed. Try again when it finishes, or stop it."
                    )
                await asyncio.wait([done], timeout=0.02)
        finally:
            self._unloads = [waiter for waiter in self._unloads if waiter[1] is not done]

    def remount(self, name: str) -> None:
        with self._change():
            entry = self._entries[name]
            if entry.state == "active":
                self._deactivate(entry, "pending")
            entry.state, entry.error = "pending", ""
            self._settle()

    def state(self, name: str) -> str:
        return self._entries[name].state

    def service(self, name: str) -> Any:
        return self.services[name]

    def status(self) -> list[dict]:
        return [
            {
                "name": name,
                "state": e.state,
                "error": e.error,
                "waiting_for": [n for n in e.plugin.needs if n not in self.services] if e.state == "pending" else [],
                "required": e.plugin.required,
                "owns": {
                    registry: [*e.plugin.owns.get(registry, ()), *sorted(e.adopted.get(registry, ()))]
                    for registry in {*e.plugin.owns, *(r for r, keys in e.adopted.items() if keys)}
                },
            }
            for name, e in self._entries.items()
        ]

    def _settle(self) -> None:
        """Start everything whose needs are met, repeating because a plugin may provide what another waits for."""
        moved = True
        while moved:
            moved = False
            for entry in self._entries.values():
                if entry.state == "pending" and all(n in self.services for n in entry.plugin.needs):
                    self._activate(entry)
                    moved = True

    def _activate(self, entry: _Entry) -> None:
        entry.scope = Scope(self, entry.rank)
        self._restore_owned(entry)
        try:
            result = entry.plugin.setup(entry.scope)
            if inspect.isawaitable(result):
                _discard(result)
                raise PluginError("setup must be sync: the kernel cannot await it")
        except Exception as exc:
            self._dispose(entry)
            self._take_owned(entry)
            entry.state, entry.error = "failed", str(exc) or type(exc).__name__
            log.warning("plugin %s failed to start: %s", entry.plugin.name, entry.error)
            if entry.plugin.required:
                raise PluginError(f"The required plugin {entry.plugin.name!r} failed to start: {entry.error}") from exc
            return
        entry.state, entry.error = "active", ""

    def _deactivate(self, entry: _Entry, state: str) -> None:
        if entry.state == "active" and entry.scope:
            lost = set(entry.scope.provided)
            for other in self._entries.values():
                if other.state == "active" and lost.intersection(other.plugin.needs):
                    self._deactivate(other, "pending")
            self._dispose(entry)
            self._take_owned(entry)
        entry.state = state

    def _dispose(self, entry: _Entry) -> None:
        scope, entry.scope = entry.scope, None
        if not scope:
            return
        scope.closed = True
        for name in scope.provided:
            self.services.pop(name, None)
        for disposer in reversed(scope.disposers):
            try:
                result = disposer()
                if inspect.isawaitable(result):
                    _discard(result)
                    raise PluginError("a cleanup returned something to await, so it did not finish")
            except Exception as exc:  # the rest must still be undone
                log.warning("plugin %s: a disposer failed: %r", entry.plugin.name, exc)

    def _take_owned(self, entry: _Entry) -> None:
        for registry in {*entry.plugin.owns, *entry.adopted}:
            table = self.registries[registry]
            held = entry.saved.setdefault(registry, {})
            for key in [*entry.plugin.owns.get(registry, ()), *entry.adopted.get(registry, ())]:
                if key in table:
                    held[key] = table.pop(key)

    def _restore_owned(self, entry: _Entry) -> None:
        for registry, held in entry.saved.items():
            if registry in self.registries:
                self.registries[registry].update(held)
            held.clear()
