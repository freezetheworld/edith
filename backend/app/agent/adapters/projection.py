"""Shows the core's events in the dashboard: AgentMessage rows plus the live stream, exactly as the old loop did.

Subscribe one Projector to every event: bus.on("*", Projector().handle). Events that already have a msg_id are rows
the dashboard has (imported from it), so they are not shown twice.
"""

from app.agent import live_bus as ui_bus
from app.agent.adapters import rows
from app.core import Event

PARTIAL: dict[
    int, str
] = {}  # chat -> what the reply in flight has said so far, for a turn that gets stopped mid-sentence


class Projector:
    def __init__(self) -> None:
        self._open: dict[
            int, dict
        ] = {}  # session -> {"row": id, "text": str, "via": dict | None} for the reply in flight

    def _state(self, session: int) -> dict:
        return self._open.setdefault(session, {"row": None, "text": "", "via": None})

    def handle(self, e: Event) -> None:
        d, s = e.data, e.session
        st = self._state(s)
        if "msg_id" in d:
            return
        if e.type == "turn.start":
            self._open.pop(s, None)
            PARTIAL.pop(s, None)  # a stopped turn can leave a half-streamed reply behind; the new turn starts clean
        elif e.type == "input":
            body = {k: v for k, v in d.items() if k != "text"}
            d["msg_id"] = rows.add(s, "user", d.get("text", ""), body).id
        elif e.type == "model.route":
            st["via"] = d
            ui_bus.publish({"type": "route", "session_id": s, "phase": "start", **d})
        elif e.type == "model.fallback":
            ui_bus.publish({"type": "route", "session_id": s, "phase": "fallback", **d})
        elif e.type == "model.delta":
            if st["row"] is None:
                st["row"] = rows.add(
                    s, "assistant", "", {"streaming": True, **({"via": st["via"]} if st["via"] else {})}
                ).id
            st["text"] += d["text"]
            PARTIAL[s] = st["text"]
            ui_bus.publish({"type": "delta", "session_id": s, "message_id": st["row"], "text": d["text"]})
        elif e.type == "model.reasoning":
            # Live only: hidden thinking can be long and is not part of the answer, so it is never stored.
            ui_bus.publish({"type": "reasoning", "session_id": s, "text": d.get("text", "")})
        elif e.type == "model.reply":
            self._reply(e, st)
        elif e.type == "tool.result":
            data = {
                "call_id": d["id"],
                "name": d["name"],
                "args": d["args"],
                "result": d["text"],
                "status": d["status"],
                "ok": d.get("ok", d["status"] == "ok"),
                "tab": d.get("tab", ""),
                "ms": d["ms"],
                **({"sources": d["sources"]} if d.get("sources") else {}),
                **({"diff": d["diff"]} if d.get("diff") else {}),
                **({"ledger": d["ledger"]} if d.get("ledger") else {}),  # what the browser verified (docs/51)
            }
            d["msg_id"] = rows.add(s, "tool", d["summary"], data).id
        elif e.type in ("notice", "error"):
            if e.type == "error" and st["row"] is not None:  # a half-streamed reply stops being "streaming"
                rows.update_message(st["row"], st["text"], {})
            d["msg_id"] = rows.add(s, e.type, d["text"]).id
            self._open.pop(s, None)

    def _reply(self, e: Event, st: dict) -> None:
        d, s = e.data, e.session
        calls = d.get("tool_calls") or []
        data = {"tool_calls": calls} if calls else {}
        if st["via"]:
            data["via"] = st["via"]
        if d.get("asks") is not None:
            data["asks"] = d["asks"]
            if d["asks"]:
                rows.set_status(s, "waiting")
        if d.get("handoff"):
            data["handoff"] = True
        text = d.get("content") or ""
        if st["row"] is not None:
            rows.update_message(st["row"], text, data)
            d["msg_id"] = st["row"]
        elif text or calls:
            d["msg_id"] = rows.add(s, "assistant", text, data).id
        self._open.pop(s, None)


def setup(scope) -> None:
    """The projector plugin: the dashboard sees every event."""
    scope.on("*", Projector().handle)
