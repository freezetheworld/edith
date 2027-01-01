#!/usr/bin/env python3
"""The `edith` MCP server: tools a Claude Code session uses to talk to EDITH directly — send her a message, wait for her
reply, read a chat, list chats, stop one. This is the owner's real EDITH (the Sanctuary agent), not a sub-agent.

Python stdlib only, so it runs with any python3. JSON-RPC 2.0 over stdio, one JSON object per line (same framing as
ops/sanctuary-mcp/server.py). stdout carries only protocol; everything else goes to stderr.

Env:
    SANCTUARY_URL          default http://127.0.0.1:4000 (the local dev backend). Point it at another
                           machine's backend to talk to that EDITH instead.
    SANCTUARY_API_TOKEN    optional Bearer token; the local backend runs open, so usually unset.
    EDITH_DEFAULT_AUTONOMY default "yolo" (EDITH acts without per-step approval; use "ask" to make her pause).
    EDITH_TURN_TIMEOUT_S   default 300; how long edith_say waits for a turn to finish.

Install once, from anywhere:
    claude mcp add edith -s user -- python3 /path/to/edith/ops/edith-mcp/server.py
Or rely on the project .mcp.json, which registers it for any session opened in the Sanctuary repo.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

NAME = "edith"
VERSION = "1.0.0"
DEFAULT_PROTOCOL = "2024-11-05"
URL = os.environ.get("SANCTUARY_URL", "http://127.0.0.1:4000").rstrip("/")
TOKEN = os.environ.get("SANCTUARY_API_TOKEN", "").strip()
DEFAULT_AUTONOMY = os.environ.get("EDITH_DEFAULT_AUTONOMY", "yolo").strip() or "yolo"
TURN_TIMEOUT_S = int(os.environ.get("EDITH_TURN_TIMEOUT_S", "300"))
POLL_S = 2.0
API = "/api/v1/agent"


class BackendError(Exception):
    pass


def log(message: str) -> None:
    print(f"[edith-mcp] {message}", file=sys.stderr, flush=True)


def http(method: str, path: str, body: dict | None = None, timeout: float = 30.0):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    request = urllib.request.Request(f"{URL}{path}", data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        detail = raw
        try:
            payload = json.loads(raw)
            detail = payload.get("detail") or payload.get("error") or raw
        except ValueError:
            pass
        raise BackendError(f"HTTP {exc.code} on {method} {path}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BackendError(
            f"EDITH's backend is not reachable at {URL}. Is sanctuary-backend running (systemctl --user status "
            f"sanctuary-backend), or set SANCTUARY_URL to where it runs? ({exc})"
        ) from None
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        raise BackendError(f"The backend answered {method} {path} with something that is not JSON.") from None


def data_of(payload):
    return payload.get("data") if isinstance(payload, dict) else payload


# --- the chat helpers ------------------------------------------------------------------------------------------------
def _create_session(autonomy: str, title: str) -> int:
    body = {"autonomy": autonomy}
    if title:
        body["title"] = title[:60]
    sess = data_of(http("POST", f"{API}/sessions", body))
    return int(sess["id"])


def _messages(session_id: int, limit: int = 200) -> tuple[str, list]:
    detail = data_of(http("GET", f"{API}/sessions/{session_id}?limit={limit}"))
    return str(detail.get("status") or ""), list(detail.get("messages") or [])


def _wait_idle(session_id: int, timeout_s: int) -> str:
    deadline = time.time() + timeout_s
    status = "running"
    while time.time() < deadline:
        status, _ = _messages(session_id, limit=1)
        if status in ("idle", "waiting", "sealed", ""):
            return status
        time.sleep(POLL_S)
    return status  # timed out while still running


def _render(messages: list, after_id: int) -> str:
    """EDITH's reply to one message: her assistant text plus the tools she used, for turns after `after_id`."""
    assistant: list[str] = []
    tools: list[str] = []
    asked = None
    for m in messages:
        if int(m.get("id") or 0) <= after_id:
            continue
        kind = m.get("kind")
        if kind == "assistant" and (m.get("content") or "").strip():
            assistant.append(m["content"].strip())
        elif kind == "tool":
            name = (m.get("data") or {}).get("name")
            if name:
                tools.append(name)
        elif kind in ("approval",) and (m.get("content") or "").strip():
            asked = m["content"].strip()
    parts = []
    if tools:
        parts.append(f"[tools used: {', '.join(tools)}]")
    parts.append("\n".join(assistant) if assistant else "(EDITH finished the turn with no closing message.)")
    if asked:
        parts.append(f"[EDITH is waiting for approval: {asked}]")
    return "\n\n".join(parts)


# --- tools -----------------------------------------------------------------------------------------------------------
def tool_edith_say(args: dict) -> str:
    message = str(args.get("message") or "").strip()
    if not message:
        raise BackendError("Give EDITH a message.")
    autonomy = str(args.get("autonomy") or DEFAULT_AUTONOMY)
    timeout_s = int(args.get("timeout_s") or TURN_TIMEOUT_S)
    session_id = args.get("session_id")
    if session_id:
        session_id = int(session_id)
    else:
        session_id = _create_session(autonomy, title=message)
    sent = data_of(http("POST", f"{API}/sessions/{session_id}/messages", {"text": message}))
    user_id = int((sent or {}).get("id") or 0)
    status = _wait_idle(session_id, timeout_s)
    _, messages = _messages(session_id, limit=200)
    reply = _render(messages, after_id=user_id)
    header = f"session {session_id} ({status})"
    if status == "running":
        header += f" — still working after {timeout_s}s; call edith_read(session_id={session_id}) later or raise timeout_s"
    return f"{header}\n\n{reply}"


def tool_edith_read(args: dict) -> str:
    session_id = int(args.get("session_id") or 0)
    if not session_id:
        raise BackendError("Give a session_id (see edith_sessions).")
    limit = int(args.get("limit") or 40)
    status, messages = _messages(session_id, limit=limit)
    lines = [f"session {session_id} ({status}), last {len(messages)} messages:"]
    for m in messages:
        kind = m.get("kind")
        if kind == "tool":
            d = m.get("data") or {}
            lines.append(f"  · tool {d.get('name')}: {str(d.get('preview') or '')[:160]}")
        elif (m.get("content") or "").strip():
            lines.append(f"  {kind}: {m['content'].strip()[:400]}")
    return "\n".join(lines)


def tool_edith_sessions(args: dict) -> str:
    rows = data_of(http("GET", f"{API}/sessions")) or []
    limit = int(args.get("limit") or 15)
    out = ["EDITH's recent chats (id · status · title):"]
    for r in rows[:limit]:
        out.append(f"  {r.get('id')} · {r.get('status')} · {(r.get('title') or '')[:50]}")
    return "\n".join(out)


def tool_edith_stop(args: dict) -> str:
    session_id = int(args.get("session_id") or 0)
    if not session_id:
        raise BackendError("Give a session_id to stop.")
    http("POST", f"{API}/sessions/{session_id}/messages", {"text": "/stop"})
    return f"Asked session {session_id} to stop."


def tool_edith_status(args: dict) -> str:
    rows = data_of(http("GET", f"{API}/sessions")) or []
    running = [r for r in rows if r.get("status") == "running"]
    return (
        f"EDITH backend reachable at {URL}. {len(rows)} chats; {len(running)} running"
        + (": " + ", ".join(f"{r.get('id')}/{(r.get('title') or '')[:24]}" for r in running) if running else ".")
    )


HANDLERS = {
    "edith_say": tool_edith_say,
    "edith_read": tool_edith_read,
    "edith_sessions": tool_edith_sessions,
    "edith_stop": tool_edith_stop,
    "edith_status": tool_edith_status,
}

TOOLS = [
    {
        "name": "edith_say",
        "description": (
            "Send a message to EDITH (the owner's real Sanctuary agent) and wait for her reply. Omit session_id to start "
            "a new chat; pass it to continue one. Returns her closing message and the tools she used. Use this to drive "
            "or test EDITH end to end — e.g. ask her to do a browser task and see what she does."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "What to say to EDITH."},
                "session_id": {"type": "integer", "description": "Continue this chat; omit to start a new one."},
                "autonomy": {"type": "string", "enum": ["yolo", "ask", "read_only"], "description": "New-chat autonomy (default yolo: she acts without per-step approval)."},
                "timeout_s": {"type": "integer", "description": "How long to wait for the turn (default 300)."},
            },
            "required": ["message"],
        },
    },
    {
        "name": "edith_read",
        "description": "Read the recent messages of one EDITH chat (what she said and the tools she ran).",
        "inputSchema": {"type": "object", "properties": {"session_id": {"type": "integer"}, "limit": {"type": "integer"}}, "required": ["session_id"]},
    },
    {
        "name": "edith_sessions",
        "description": "List EDITH's recent chats (id, status, title), newest first.",
        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
    },
    {
        "name": "edith_stop",
        "description": "Stop a running EDITH chat.",
        "inputSchema": {"type": "object", "properties": {"session_id": {"type": "integer"}}, "required": ["session_id"]},
    },
    {
        "name": "edith_status",
        "description": "Is EDITH's backend reachable, and which chats are running right now.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def reply(req_id, method: str, params: dict):
    if method == "initialize":
        return {
            "result": {
                "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": NAME, "version": VERSION},
            }
        }
    if method == "ping":
        return {"result": {}}
    if method == "tools/list":
        return {"result": {"tools": TOOLS}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        handler = HANDLERS.get(name)
        if handler is None:
            return {"error": {"code": -32602, "message": f"No such tool {name!r}. EDITH tools: {', '.join(sorted(HANDLERS))}."}}
        try:
            text = handler(params.get("arguments") or {})
        except BackendError as exc:
            return {"result": {"content": [{"type": "text", "text": str(exc)}], "isError": True}}
        except Exception as exc:  # noqa: BLE001 — a tool bug is a tool error, never a crash
            log(f"{name} crashed: {exc!r}")
            return {"result": {"content": [{"type": "text", "text": f"The edith tool {name} failed: {exc}"}], "isError": True}}
        return {"result": {"content": [{"type": "text", "text": text}], "isError": False}}
    return {"error": {"code": -32601, "message": f"Unknown method {method!r}."}}


def handle(raw: str):
    try:
        message = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(message, dict) or message.get("method") is None:
        return None
    if "id" not in message:
        return None  # a notification
    return {"jsonrpc": "2.0", "id": message["id"], **reply(message["id"], message["method"], message.get("params") or {})}


def main() -> None:
    log(f"starting; backend {URL}, token {'set' if TOKEN else 'unset'}")
    while True:
        raw = sys.stdin.readline()
        if not raw:
            break
        answer = handle(raw)
        if answer is not None:
            print(json.dumps(answer, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
