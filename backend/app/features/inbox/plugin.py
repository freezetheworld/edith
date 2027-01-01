"""Words sent while the agent works reach it at safe moments (see adapters/mailbox).

step.start: deliver steer messages, so they land after the tool batch that was running.
turn.end:   deliver everything left (steer and queue) and keep going instead of finishing.
"""

from app.agent.adapters import mailbox
from app.core import Continue, Event

CURRENT: dict[
    int, str
] = {}  # chat -> the tool in flight, stamped on a message sent meanwhile ("it was running web_search")


def current_tool(session: int) -> str:
    return CURRENT.get(session, "")


def install(scope) -> None:
    def started(e: Event) -> None:
        CURRENT[e.session] = e.data["name"]

    def finished(e: Event) -> None:
        CURRENT.pop(e.session, None)

    def step(e: Event) -> None:
        mailbox.deliver(e.session, ("steer",))

    def end(e: Event):
        CURRENT.pop(e.session, None)
        if e.data["reason"] in ("stopped", "error", "waiting"):
            return None  # the runner decides what happens to words that arrive as a turn stops or waits for an answer
        if mailbox.deliver(e.session, ("steer", "queue")):
            return Continue("")
        return None

    scope.on("tool.call", started)
    scope.on("tool.result", finished)
    scope.on("step.start", step)
    scope.on("turn.end", end)
