"""One turn: ask the model, run the tools it calls, feed the results back, until it answers in plain text.

Everything else (policy, context, goals, titles, persistence, the UI) is a subscriber on the bus or an adapter behind a port.
"""

import asyncio
import contextlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.core.bus import Bus
from app.core.events import EPHEMERAL, Event, ModelError, ToolResult
from app.core.messages import build_messages
from app.core.ports import Model, Store, Tools

MAX_PARALLEL = 5
MAX_ROUNDS = 50  # Continue verdicts honoured per run_turn; a safety net, loop policies keep their own budgets


@dataclass
class Ctx:
    """Handed to tools: who is asking, and a way to tell subscribers what is happening while a tool still runs."""

    session: int
    bus: Bus
    store: Store

    async def emit(self, type: str, **data: Any) -> None:
        """Record an event of the tool's own (it is offered to subscribers and kept in the log)."""
        await _record(self.bus, self.store, Event(type, self.session, data))


async def _record(bus: Bus, store: Store, event: Event) -> Event:
    """Offer an event to subscribers, then store it (unless it is ephemeral)."""
    out = await bus.emit(event)
    return out.event if event.type in EPHEMERAL else store.append(out.event)


def _args(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}


async def _run_tool(session: int, call: dict, tools: Tools, bus: Bus, store: Store) -> tuple[ToolResult, str, int]:
    started = time.monotonic()
    out = await bus.emit(Event("tool.call", session, dict(call)))
    call = out.event.data
    if out.deny:
        result, status = ToolResult(out.deny.reason, out.deny.summary, ok=False), "denied"
    else:
        try:
            result = await bus.through(
                "tool.execute", call, lambda: tools.call(call["name"], call["args"], Ctx(session, bus, store))
            )
            # "Failed" is a result too, not only an exception: a tool that returns ok=False did not do what was asked.
            # Analytics, the step list and any learning built on the log must see that, or failures read as successes.
            status = "ok" if result.ok else "error"
        except Exception as exc:  # a failed click is information for the model, not a crashed run
            why = str(exc).strip() or type(exc).__name__
            result = ToolResult(f"That failed: {why[:200]}", f"Didn’t work: {why[:80]}", ok=False)
            status = "error"
    ms = int((time.monotonic() - started) * 1000)
    await _record(
        bus,
        store,
        Event(
            "tool.result",
            session,
            {
                "id": call["id"],
                "name": call["name"],
                "args": call["args"],
                "text": result.text,
                "summary": result.summary or call["name"],
                "ok": result.ok,
                "status": status,
                "ms": ms,
                **result.extras(),
            },
        ),
    )
    return result, status, ms


def _all_parallel_safe(tools: Tools, calls: list[dict]) -> bool:
    safe = getattr(tools, "parallel_safe", None)
    return safe is not None and all(safe(c["name"]) for c in calls)


async def _run_parallel(session: int, calls: list[dict], tools: Tools, bus: Bus, store: Store) -> list[dict]:
    gate = asyncio.Semaphore(MAX_PARALLEL)

    async def one(call: dict) -> dict:
        async with gate:
            result, _, _ = await _run_tool(session, call, tools, bus, store)
        return {"name": call["name"], "args": call["args"], "ok": result.ok}

    return list(await asyncio.gather(*[one(c) for c in calls]))


async def _ask(
    session: int,
    model: Model,
    store: Store,
    bus: Bus,
    messages: list[dict],
    tools: list[dict],
    call_timeout: float | None = None,
) -> dict:
    """One model call, streamed to subscribers. Raises ModelError. An empty tool list stays empty whatever subscribers add."""
    req = (await bus.emit(Event("model.request", session, {"messages": messages, "tools": tools}))).event

    seen = [asyncio.get_running_loop().time()]  # when the model last showed a sign of life

    async def collect() -> dict:
        reply: dict = {}
        thought: list[str] = []  # kept on the reply: some providers want it back on the next call (DeepSeek)
        async for kind, payload in model.stream(req.data["messages"], req.data["tools"] if tools else []):
            seen[0] = asyncio.get_running_loop().time()
            if kind == "delta":
                await bus.emit(Event("model.delta", session, {"text": payload}))
            elif kind == "reasoning":
                thought.append(str(payload))
                await bus.emit(Event("model.reasoning", session, {"text": payload}))
            elif kind == "done":
                reply = {**payload, **({"reasoning": "".join(thought)} if thought and not payload.get("reasoning") else {})}
            else:
                await _record(
                    bus,
                    store,
                    Event(f"model.{kind}", session, payload if isinstance(payload, dict) else {"value": payload}),
                )
        return reply

    if not call_timeout:
        return await bus.through("model.call", req.data, collect)
    # An idle timeout, not a total one: a long answer that keeps streaming (a big file write, a reasoning model) is
    # never cut off, and a failover to the next provider starts a fresh window. Only silence ends the call.
    task = asyncio.ensure_future(bus.through("model.call", req.data, collect))
    try:
        while True:
            loop_ = asyncio.get_running_loop()
            left = call_timeout - (loop_.time() - seen[0])
            if left <= 0:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                raise ModelError(
                    f"The model did not answer within {call_timeout:g}s. The turn was stopped; your work is saved. "
                    "Send a message to continue."
                )
            done, _ = await asyncio.wait({task}, timeout=left)
            if done:
                return task.result()
    except asyncio.CancelledError:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        raise


async def _write_handoff(
    session: int, model: Model, store: Store, bus: Bus, instruction: str, call_timeout: float | None = None
) -> bool:
    """A last tool-free call. The instruction is not stored: it is for this call only. False when nothing usable came back."""
    messages = [*build_messages(store.read(session)), {"role": "user", "content": instruction}]
    try:
        reply = await _ask(session, model, store, bus, messages, [], call_timeout)
    except ModelError:
        return False
    text = (reply.get("content") or "").strip()
    if not text:
        return False
    await _record(bus, store, Event("model.reply", session, {"content": text, "tool_calls": [], "handoff": True}))
    return True


async def _steps(
    session: int,
    model: Model,
    store: Store,
    tools: Tools,
    bus: Bus,
    stop: Callable[[], bool],
    max_steps: int,
    call_timeout: float | None = None,
) -> str:
    """Model/tool rounds until the model answers. Returns why it ended."""
    used, limit, hard = 0, max_steps, False
    while True:
        if used >= limit:
            if stop():
                await _record(bus, store, Event("notice", session, {"text": "Stopped."}))
                return "stopped"
            out = await bus.emit(Event("budget.limit", session, {"used": used, "limit": limit, "hard": hard}))
            extra = out.again.data.get("extra", 0) if out.again else 0
            if extra:
                limit += extra
                await _record(bus, store, Event("notice", session, {"text": out.again.message}))
                continue
            instruction = out.event.data.get("handoff")
            if not (instruction and await _write_handoff(session, model, store, bus, instruction, call_timeout)):
                await _record(
                    bus,
                    store,
                    Event("error", session, {"text": f"Stopped after {limit} steps. Send a message to continue."}),
                )
            return "budget"
        started = await bus.emit(Event("step.start", session, {"used": used, "limit": limit}))
        if started.event.data.get("note"):
            await _record(bus, store, Event("budget.note", session, {"text": started.event.data["note"]}))
        if started.event.data.get("halt"):  # a limit that is already used up: no model call, not even for a handoff
            await _record(bus, store, Event("error", session, {"text": started.event.data["halt"]}))
            return "halted"
        if stop():
            await _record(bus, store, Event("notice", session, {"text": "Stopped."}))
            return "stopped"
        try:
            reply = await _ask(
                session, model, store, bus, build_messages(store.read(session)), tools.visible(session), call_timeout
            )
        except ModelError as exc:
            await _record(bus, store, Event("error", session, {"text": str(exc) or "Could not reach the AI provider."}))
            return "error"
        calls = [
            {"id": c["id"], "name": c["function"]["name"], "args": _args(c["function"].get("arguments"))}
            for c in reply.get("tool_calls") or []
        ]
        text = (reply.get("content") or "").strip()
        if text or calls:
            reasoning = {"reasoning": reply["reasoning"]} if reply.get("reasoning") else {}  # DeepSeek wants it back on every later call
            await _record(bus, store, Event("model.reply", session, {"content": text, "tool_calls": calls, **reasoning}))
        if not calls:
            if not text:
                await _record(
                    bus,
                    store,
                    Event("error", session, {"text": "The AI provider sent an empty reply. Send a message to retry."}),
                )
                return "error"
            return "answered"
        done = []
        if len(calls) > 1 and _all_parallel_safe(tools, calls):
            if stop():
                await _record(bus, store, Event("notice", session, {"text": "Stopped."}))
                return "stopped"
            done = await _run_parallel(session, calls, tools, bus, store)
            calls = []
        for call in calls:
            if stop():
                await _record(bus, store, Event("notice", session, {"text": "Stopped."}))
                return "stopped"
            result, _, _ = await _run_tool(session, call, tools, bus, store)
            done.append({"name": call["name"], "args": call["args"], "ok": result.ok})
            if result.ends_turn:
                if result.reply:
                    await _record(
                        bus,
                        store,
                        Event(
                            "model.reply", session, {"content": result.reply, "tool_calls": [], "asks": result.waits}
                        ),
                    )
                return "waiting" if result.waits else "answered"
        ended = await bus.emit(Event("step.end", session, {"calls": done}))
        if ended.event.data.get("stop_budget"):
            used, hard = limit, True
        elif not ended.event.data.get("free"):
            used += 1


async def hand_off(
    session: int, *, model: Model, store: Store, bus: Bus, instruction: str, call_timeout: float | None = None
) -> bool:
    """Ask a run that was cut off from outside (out of time) for its handoff, as a small turn of its own."""
    await _record(bus, store, Event("turn.start", session))
    written = await _write_handoff(session, model, store, bus, instruction, call_timeout)
    store.append((await bus.emit(Event("turn.end", session, {"reason": "budget"}))).event)
    return written


async def run_turn(
    session: int,
    *,
    model: Model,
    store: Store,
    tools: Tools,
    bus: Bus,
    input: dict | None = None,
    should_stop: Callable[[], bool] = lambda: False,
    max_steps: int = 30,
    call_timeout: float | None = None,
) -> str:
    """Run one turn (plus any Continue a turn.end subscriber asks for). Returns the final reason."""
    if input is not None:
        await _record(bus, store, Event("input", session, input))
    await _record(bus, store, Event("turn.start", session))
    reason = await _steps(session, model, store, tools, bus, should_stop, max_steps, call_timeout)
    for _ in range(MAX_ROUNDS):
        out = await bus.emit(Event("turn.end", session, {"reason": reason}))
        store.append(out.event)
        if not out.again or out.stop or reason in ("stopped", "error", "waiting"):
            break
        if out.again.message:
            await _record(
                bus, store, Event("input", session, {"text": out.again.message, "auto": True, **out.again.data})
            )
        reason = await _steps(session, model, store, tools, bus, should_stop, max_steps, call_timeout)
    return reason
