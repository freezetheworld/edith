"""The mailbox: what the person says while the agent is working.

Such a message is stored at once as a user row with state "pending", so the dashboard shows it, but the agent's log
ignores it (store_sql.HELD) until it is *delivered* at a safe moment: delivering flips the row to "delivered" and
the next read of the log imports it at the tail, after any tool results (providers need a tool call followed directly
by its results). Lanes: steer = next step, redirect = right now (the runner cuts the step), queue = after the turn.
"""

import time

from sqlmodel import Session, select

from app.agent.adapters import rows
from app.foundation.db import engine
from app.foundation.models import AgentMessage

FRAME = {"steer": "steer", "redirect": "redirect", "queue": None}


def pending(session_id: int, lanes: tuple[str, ...] | None = None) -> list[AgentMessage]:
    with Session(engine) as s:
        found = s.exec(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id, AgentMessage.kind == "user")
            .order_by(AgentMessage.id)
        ).all()
    return [m for m in found if m.data.get("state") == "pending" and (lanes is None or m.data.get("lane") in lanes)]


def deliver(session_id: int, lanes: tuple[str, ...] | None = None, plain: bool = False) -> int:
    """Hand pending messages to the agent. `plain` skips the mid-turn framing (a stopped or finished turn)."""
    count = 0
    for m in pending(session_id, lanes):
        frame = None if plain else FRAME.get(m.data.get("lane", "steer"))
        waited = max(int(time.time() - m.created_at.timestamp()), 0)
        data = {**m.data, "state": "delivered", "frame": frame, "waited": waited}
        rows.update_message(m.id, m.content, data)
        count += 1
    return count


def withdraw(session_id: int) -> int:
    """Take back whatever is still pending (the chat finished without reading it). Returns how many."""
    count = 0
    for m in pending(session_id):
        rows.update_message(m.id, m.content, {**m.data, "state": "withdrawn"})
        count += 1
    return count
