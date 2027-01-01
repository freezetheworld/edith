"""Read Claude Code's `--output-format stream-json` lines into live events and one turn record. Pure: no I/O.

The real output of Claude Code 2.1.325 is the source of the field names used here; unknown lines and non-JSON lines
are ignored, never fatal. Text and thinking deltas arrive as `stream_event` chunks, the complete tool input arrives in
the `assistant` message (the deltas before it are partial JSON), tool output in a `user` message, and the verdict in
one final `result` line.

Lines that belong to one of Claude's own sub-agents carry `parent_tool_use_id` (the Task tool call that started the
sub-agent); it is kept on live and stored events as `parent` (docs/31 §5.2, Phase 9). A `tool` event named `Task` (or
`Agent`) is Claude spawning a sub-agent and is marked `subagent: true`, and each such sub-agent also gets a node:
`subagent` state events (live `phase`, stored `kind`) carry id, status, type, description and tool count (§8.4). The
foreground hand-back tool_result ends the node, and so does a `system/task_notification` for background spawns.
"""

import json
import os
from dataclasses import dataclass, field

EDIT_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
SUBAGENT_TOOLS = frozenset({"Task", "Agent"})  # Claude's own sub-agent tool, under two names (§5.2)
TEXT_CAP = 200_000  # what the run itself keeps in memory; stored and live text is capped far lower
MAX_EVENTS = 400  # first 50 + last 350, as the spec promises
KEEP_HEAD = 50


def _cap(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit]


def _result_text(content) -> str:
    """A tool result's text: a string, or a list of text blocks (the real CLI uses both)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(block.get("text") or "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return "" if content is None else str(content)


@dataclass
class Reducer:
    cap: int = 4000  # claude_event_text_cap: per stored event and per live text field
    cwd: str = ""

    text: str = ""
    thinking: str = ""
    model: str = ""
    session_id: str = ""
    parent: str = ""  # the current line's parent_tool_use_id: a Task tool call id when this is a sub-agent's line
    result: str = ""
    cost_usd: float = 0.0
    duration_ms: int = 0
    is_error: bool = False
    subtype: str = ""
    ended: bool = False

    events: list[dict] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    subs: dict[str, dict] = field(default_factory=dict)  # Agent tool_use id -> that sub-agent's node state (§8.4)
    _sub_tasks: dict[str, str] = field(default_factory=dict)  # background task_id -> sub-agent node id
    _tool_counts: dict[str, int] = field(default_factory=dict)
    _tools_seen: set[str] = field(default_factory=set)
    _results_seen: set[str] = field(default_factory=set)
    _saw_text_delta: bool = False
    _saw_thinking_delta: bool = False

    # ---- live events -------------------------------------------------------------------------------------------
    def feed(self, line: str) -> list[dict]:
        """One line in, zero or more live events out. Never raises on a malformed line."""
        line = (line or "").strip()
        if not line:
            return []
        try:
            data = json.loads(line)
        except (TypeError, ValueError):
            return []
        if not isinstance(data, dict):
            return []
        kind = data.get("type")
        if "parent_tool_use_id" in data:  # present (null or an id) on every line; set means a sub-agent's line
            self.parent = str(data.get("parent_tool_use_id") or "")
        if kind == "stream_event":
            return self._stream_event(data.get("event") or {})
        if kind == "assistant":
            return self._assistant(data.get("message") or {})
        if kind == "user":
            return self._user(data.get("message") or {})
        if kind == "system":
            if data.get("subtype") == "init":
                self.model = str(data.get("model") or self.model)
                self.session_id = str(data.get("session_id") or self.session_id)
            return self._system(data)
        if kind == "result":
            self._result(data)
        return []

    def _parent(self) -> dict:
        """`parent` on live and stored events, only while a sub-agent's line is in scope (§5.2)."""
        return {"parent": self.parent} if self.parent else {}

    def _stream_event(self, event: dict) -> list[dict]:
        if event.get("type") != "content_block_delta":
            return []
        delta = event.get("delta") or {}
        if delta.get("type") == "text_delta":
            piece = str(delta.get("text") or "")
            if not piece:
                return []
            self._saw_text_delta = True
            self.text = _cap(self.text + piece, TEXT_CAP)
            self._add("text", piece)
            return [{"phase": "text", "text": _cap(piece, self.cap), **self._parent()}]
        if delta.get("type") == "thinking_delta":
            piece = str(delta.get("thinking") or "")
            if not piece:
                return []
            self._saw_thinking_delta = True
            self.thinking = _cap(self.thinking + piece, TEXT_CAP)
            self._add("thinking", piece)
            return [{"phase": "thinking", "text": _cap(piece, self.cap), **self._parent()}]
        return []

    def _assistant(self, message: dict) -> list[dict]:
        out: list[dict] = []
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                out += self._tool(block)
            elif block.get("type") == "text" and not self._saw_text_delta:
                piece = str(block.get("text") or "")
                if piece:
                    self.text = _cap(self.text + piece, TEXT_CAP)
                    self._add("text", piece)
                    out.append({"phase": "text", "text": _cap(piece, self.cap), **self._parent()})
            elif block.get("type") == "thinking" and not self._saw_thinking_delta:
                piece = str(block.get("thinking") or "")
                if piece:
                    self.thinking = _cap(self.thinking + piece, TEXT_CAP)
                    self._add("thinking", piece)
                    out.append({"phase": "thinking", "text": _cap(piece, self.cap), **self._parent()})
        return out

    def _tool(self, block: dict) -> list[dict]:
        tool_id = str(block.get("id") or "")
        name = str(block.get("name") or "tool")
        if not tool_id or tool_id in self._tools_seen:  # the complete input also follows the streamed partial one
            return []
        self._tools_seen.add(tool_id)
        raw_input = block.get("input") if isinstance(block.get("input"), dict) else {}
        self._tool_counts[name] = self._tool_counts.get(name, 0) + 1
        event = {"kind": "tool", "id": tool_id, "name": name, "input": self._input(raw_input)}
        if self.parent:
            event["parent"] = self.parent
        if name in SUBAGENT_TOOLS:
            event["subagent"] = True  # Claude spawning one of its own sub-agents (viewport node, §8.4)
        self.events.append(event)
        if name in EDIT_TOOLS:
            path = raw_input.get("file_path") or raw_input.get("notebook_path")
            if isinstance(path, str) and path:
                self._file(path)
        live = {"phase": "tool", "id": tool_id, "name": name, "input": self._input(raw_input), **self._parent()}
        if name in SUBAGENT_TOOLS:
            live["subagent"] = True
            return [live, self._sub_start(tool_id, raw_input)]
        sub = self.subs.get(self.parent)
        if sub is not None and sub["status"] == "running":  # a sub-agent's own tool call: count it on its node
            sub["tools"] += 1
            self.events.append({"kind": "subagent", **sub})
            return [live, {"phase": "subagent", **sub}]
        return [live]

    def _user(self, message: dict) -> list[dict]:
        out: list[dict] = []
        for block in message.get("content") or []:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            tool_id = str(block.get("tool_use_id") or "")
            if not tool_id or tool_id in self._results_seen:
                continue
            self._results_seen.add(tool_id)
            text = _cap(_result_text(block.get("content")), self.cap)
            is_error = bool(block.get("is_error"))
            event = {"kind": "tool_result", "id": tool_id, "text": text, "is_error": is_error}
            if self.parent:
                event["parent"] = self.parent
            self.events.append(event)
            out.append({"phase": "tool_result", "id": tool_id, "text": text, "is_error": is_error, **self._parent()})
            sub = self.subs.get(tool_id)
            if sub is not None and sub["status"] == "running" and not sub["background"]:
                # the foreground hand-back: the sub-agent's report is in (a background spawn acks at launch instead)
                sub["status"] = "failed" if is_error else "done"
                self.events.append({"kind": "subagent", **sub})
                out.append({"phase": "subagent", **sub})
        return out

    def _system(self, data: dict) -> list[dict]:
        """Background-task bookkeeping (2.1.325, real lines): `task_started` ties a task id to its Agent tool call, and
        `task_notification` ends the node with the real status and usage; a node already ended by the hand-back ignores
        these, and task lines for other tools (Bash, …) never match a sub-agent."""
        subtype = data.get("subtype")
        if subtype == "task_started":
            sub = self.subs.get(str(data.get("tool_use_id") or ""))
            if sub is not None and data.get("task_id"):
                self._sub_tasks[str(data["task_id"])] = sub["id"]
            return []
        if subtype != "task_notification":
            return []
        sub_id = str(data.get("tool_use_id") or "") or self._sub_tasks.get(str(data.get("task_id") or ""), "")
        sub = self.subs.get(sub_id)
        if sub is None or sub["status"] != "running":
            return []
        status = str(data.get("status") or "")
        if status == "completed":
            sub["status"] = "done"
        elif status in ("failed", "killed", "stopped", "interrupted"):
            sub["status"] = "failed"
        else:
            return []
        tools = (data.get("usage") or {}).get("tool_uses")
        if isinstance(tools, int) and tools > sub["tools"]:
            sub["tools"] = tools
        self.events.append({"kind": "subagent", **sub})
        return [{"phase": "subagent", **sub}]

    def _sub_start(self, sub_id: str, raw_input: dict) -> dict:
        """A Claude sub-agent node (docs/31 §5.2, §8.4): born running; the hand-back or a task notification ends it.

        The type is named `subagent_type` (the CLI's own input field): a plain `type` would clobber the live event
        family in `publish_live`'s `{type: "claude", **event}` spread."""
        description = str(raw_input.get("description") or raw_input.get("prompt") or "")
        state = {
            "id": sub_id,
            "status": "running",
            "subagent_type": str(raw_input.get("subagent_type") or ""),
            "description": _cap(description, 200),
            "tools": 0,
            "background": bool(raw_input.get("run_in_background")),
        }
        self.subs[sub_id] = state
        self.events.append({"kind": "subagent", **state})
        return {"phase": "subagent", **state}

    def _result(self, data: dict) -> None:
        self.ended = True
        self.session_id = str(data.get("session_id") or self.session_id)
        self.is_error = bool(data.get("is_error"))
        self.subtype = str(data.get("subtype") or "")
        self.result = _cap(str(data.get("result") or self.result or self.text), TEXT_CAP)
        try:
            self.cost_usd = float(data.get("total_cost_usd") or 0.0)
        except (TypeError, ValueError):
            self.cost_usd = 0.0
        try:
            self.duration_ms = int(data.get("duration_ms") or 0)
        except (TypeError, ValueError):
            self.duration_ms = 0

    # ---- record ------------------------------------------------------------------------------------------------
    def _add(self, kind: str, text: str) -> None:
        """Merge consecutive deltas of the same kind and scope (a sub-agent's text never merges into the lead's), so
        the transcript is readable, and cap every field."""
        last = self.events[-1] if self.events else None
        if last and last.get("kind") == kind and last.get("parent", "") == self.parent:
            last["text"] = _cap(str(last.get("text") or "") + text, self.cap)
        else:
            event = {"kind": kind, "text": _cap(text, self.cap)}
            if self.parent:
                event["parent"] = self.parent
            self.events.append(event)

    def _input(self, value):
        if isinstance(value, dict):
            return {key: self._input(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._input(item) for item in value]
        return _cap(value, self.cap) if isinstance(value, str) else value

    def _file(self, path: str) -> None:
        shown = path
        if os.path.isabs(path) and self.cwd:
            try:
                relative = os.path.relpath(path, self.cwd)
            except ValueError:
                relative = path
            if relative != ".." and not relative.startswith(".." + os.sep):
                shown = relative
        if shown not in self.files:
            self.files.append(shown)

    def record(self) -> dict:
        """The turn record stored as `claude.turn`, with the event list trimmed as the spec says."""
        events = self.events
        if len(events) > MAX_EVENTS:
            events = [*events[:KEEP_HEAD], *events[-(MAX_EVENTS - KEEP_HEAD):]]
        return {
            "text": _cap(self.text, TEXT_CAP),
            "thinking": _cap(self.thinking, TEXT_CAP),
            "model": self.model,
            "session_id": self.session_id,
            "result": self.result,
            "cost_usd": round(self.cost_usd, 8),
            "duration_ms": self.duration_ms,
            "is_error": self.is_error,
            "ended": self.ended,
            "subtype": self.subtype,
            "tools": [{"name": name, "count": count} for name, count in self._tool_counts.items()],
            "files": self.files[:200],
            "events": events,
        }
