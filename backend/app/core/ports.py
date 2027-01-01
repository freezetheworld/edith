"""The three things the core needs from outside. Implemented by adapters; faked in tests."""

from collections.abc import AsyncIterator
from typing import Any, Protocol

from app.core.events import Event, ToolResult


class Model(Protocol):
    def stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[tuple[str, Any]]:
        """Yield ("delta", text) while it talks, other (kind, payload) for side reports, and finally
        ("done", {"content": str, "tool_calls": [{"id", "type", "function": {"name", "arguments"}}]}).
        Raises ModelError when it cannot answer."""
        ...


class Store(Protocol):
    def append(self, event: Event) -> Event:
        """Persist and return the event with its id set."""
        ...

    def read(self, session: int) -> list[Event]: ...


class Tools(Protocol):
    def visible(self, session: int) -> list[dict]:
        """OpenAI-style function schemas this session may call right now."""
        ...

    async def call(self, name: str, args: dict, ctx: Any) -> ToolResult:
        """Run one tool. Unknown names and failures may raise; the core turns that into an error result."""
        ...
