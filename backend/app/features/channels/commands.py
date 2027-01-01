"""`/channels`: which channels are linked to EDITH and who may reach her.

A read-only owner command, and — like mobile's /phones — the one registration this plugin owns in the kernel, so it has
something to unload (tests/agent/test_plugins.py checks that every plugin removes something).
"""

from sqlmodel import Session, select

from app.agent import commands
from app.features.channels.models import Channel, ChannelSender
from app.foundation.models import AgentSession


def describe(rows: list[Channel], senders: dict[int, list[ChannelSender]]) -> str:
    if not rows:
        return "No channels are linked. Open the Channels item in the dashboard's left rail to link WhatsApp."
    lines = []
    for row in rows:
        state = row.status if row.status != "open" else f"linked as {row.number or 'unknown number'}"
        names = ", ".join(s.label or s.address for s in senders.get(row.id, [])) or "no allowed senders"
        lines.append(f"- {row.kind}: {state}, {row.enabled and 'enabled' or 'paused'}, senders: {names}")
    return "\n".join(lines)


@commands.command(
    "channels",
    "/channels",
    "Which channels are linked to EDITH (WhatsApp first), their status, and who may reach her.",
    group="Agent",
    running=True,
)
def channels(session: Session, agent: AgentSession, args: str) -> commands.Result:
    rows = session.exec(select(Channel).order_by(Channel.id)).all()
    senders: dict[int, list[ChannelSender]] = {}
    for row in rows:
        senders[row.id] = list(session.exec(select(ChannelSender).where(ChannelSender.channel_id == row.id)).all())
    return commands.Result(notice=describe(list(rows), senders))
