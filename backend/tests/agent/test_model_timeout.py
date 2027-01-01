"""A provider that stops answering must end the turn, not leave the chat running forever."""

import asyncio

from app.core import Bus, ToolResult, run_turn
from app.core.fakes import FakeTools
from app.core.memory_store import MemoryStore


class Stalled:
    async def stream(self, messages, tools):
        await asyncio.sleep(5)
        yield "done", {"content": "too late", "tool_calls": []}


def test_a_stalled_model_call_ends_the_turn(monkeypatch):
    bus, store = Bus(), MemoryStore()
    reason = asyncio.run(
        asyncio.wait_for(
            run_turn(
                1,
                model=Stalled(),
                store=store,
                tools=FakeTools(t=lambda a: ToolResult("r")),
                bus=bus,
                input={"text": "go"},
                max_steps=2,
                call_timeout=0.05,
            ),
            1,
        )
    )
    assert reason == "error"
    errors = [e for e in store.read(1) if e.type == "error"]
    assert errors and "did not answer" in errors[-1].data["text"]
