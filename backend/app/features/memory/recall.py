"""session_search: find what was said in earlier chats."""

import re

from sqlmodel import Session, col, select

from app.agent.adapters.store_sql import SqlStore
from app.agent.registry import tool
from app.agent.types import ToolContext, ToolResult
from app.features.tokens.receipts import FETCH_TOOL as RESULT_TOOL
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession


def snippet(text: str, terms: list[str], width: int = 160) -> str:
    low = text.lower()
    at = min((i for t in terms if (i := low.find(t.lower())) >= 0), default=0)
    start = max(0, at - width // 3)
    out = text[start : start + width].replace("\n", " ").strip()
    return ("…" if start else "") + out + ("…" if start + width < len(text) else "")


@tool(
    "session_search",
    "Search what you and the owner said in earlier chats (their words and your answers). Every word must appear. "
    "Use it when they refer to something from before. Returns chat title, id, date and a snippet.",
    {
        "type": "object",
        "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
        "required": ["query"],
    },
)
async def session_search(args: dict, ctx: ToolContext) -> ToolResult:
    terms = [t for t in re.split(r"\s+", str(args["query"]).strip()) if t][:6]
    if not terms:
        return ToolResult(text="Give at least one word to search for.", ok=False)
    limit = max(1, min(int(args.get("limit") or 8), 25))
    q = (
        select(AgentMessage, AgentSession)
        .join(AgentSession, col(AgentMessage.session_id) == col(AgentSession.id))
        .where(col(AgentMessage.kind).in_(["user", "assistant"]), AgentMessage.session_id != ctx.session.id)
    )
    for t in terms:
        q = q.where(col(AgentMessage.content).ilike("%" + t.replace("%", r"\%").replace("_", r"\_") + "%"))
    with Session(engine) as s:
        rows = s.exec(q.order_by(col(AgentMessage.id).desc()).limit(limit)).all()
    lines = [
        f"[{chat.title} · chat {chat.id} · {m.created_at:%Y-%m-%d}] {'you' if m.kind == 'assistant' else 'owner'}: {snippet(m.content, terms)}"
        for m, chat in rows
    ]
    return ToolResult(
        text="\n".join(lines) or "Nothing found in earlier chats.", summary=f"{len(lines)} past message(s) match"
    )


@tool(
    RESULT_TOOL,
    "Get the full text of an earlier tool result in this chat that was shortened to a receipt. Pass the id the receipt shows. "
    "Prefer this to running the original call again.",
    {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
)
async def tool_result(args: dict, ctx: ToolContext) -> ToolResult:
    wanted = str(args.get("id", "")).strip()
    found = [e for e in SqlStore().read(ctx.session.id) if e.type == "tool.result" and e.data.get("id") == wanted]
    if not found:
        return ToolResult(text=f"No result with id {wanted!r} in this chat.", summary="No such result", ok=False)
    return ToolResult(text=found[-1].data.get("text", ""), summary=f"Reread {found[-1].data.get('name', 'a result')}")
