"""Scripted stand-ins for tests: a model that replays replies, and tools backed by plain functions."""

import json
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.events import ModelError, ToolResult


def call(call_id: str, name: str, **args: Any) -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class ScriptedModel:
    """Each stream() call plays the next scripted reply: a dict {content, tool_calls}, or an Exception to raise."""

    def __init__(self, *replies: dict | Exception) -> None:
        self._replies = list(replies)
        self.requests: list[dict] = []  # what the core sent, for assertions

    async def stream(self, messages: list[dict], tools: list[dict]):
        self.requests.append({"messages": messages, "tools": tools})
        if not self._replies:
            raise ModelError("script exhausted")
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if reply.get("content"):
            yield "delta", reply["content"]
        yield "done", reply


class FakeTools:
    def __init__(self, **handlers: Callable[[dict], Awaitable[ToolResult] | ToolResult]) -> None:
        self.handlers = handlers

    def visible(self, session: int) -> list[dict]:
        return [
            {"type": "function", "function": {"name": n, "description": n, "parameters": {}}} for n in self.handlers
        ]

    async def call(self, name: str, args: dict, ctx: Any) -> ToolResult:
        if name not in self.handlers:
            raise KeyError(f"Unknown tool {name}.")
        res = self.handlers[name](args)
        return await res if hasattr(res, "__await__") else res
