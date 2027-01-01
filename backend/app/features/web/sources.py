"""The sources a chat has used: one numbered list per chat, kept in the tool messages themselves (data["sources"]), so a reload,
another browser or the notch all see the same list. The number is what the agent cites as [n]."""

from sqlmodel import Session, select

from app.features.web import safety
from app.foundation.db import engine
from app.foundation.models import AgentMessage


def _existing(session_id: int) -> tuple[dict[str, int], int]:
    by_url: dict[str, int] = {}
    top = 0
    with Session(engine) as s:
        rows = s.exec(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id, AgentMessage.kind == "tool")
            .order_by(AgentMessage.id)
        ).all()
    for row in rows:
        for src in (row.data or {}).get("sources") or []:
            by_url[safety.canonical(src["url"])] = src["n"]
            top = max(top, src["n"])
    return by_url, top


def assign(session_id: int, items: list[dict]) -> list[dict]:
    """Give every item its [n]: the same page keeps the same number for the whole chat."""
    by_url, top = _existing(session_id)
    for item in items:
        key = safety.canonical(item["url"])
        if key not in by_url:
            top += 1
            by_url[key] = top
        item["n"] = by_url[key]
        item.setdefault("domain", safety.domain(item["url"]))
    return items
