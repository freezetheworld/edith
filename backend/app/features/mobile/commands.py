"""`/phones`: which iPhones are paired, when they were last seen, which are revoked.

A read-only owner command, and the one registration the mobile plugin owns in the kernel: the facade itself is a router,
not a tool, so without this the plugin would have nothing for the kernel to unload (tests/agent/test_plugins.py checks that
every plugin removes something).
"""

from sqlmodel import Session, select

from app.agent import commands
from app.features.mobile.models import MobileDevice
from app.foundation.models import AgentSession


def describe(rows: list[MobileDevice]) -> str:
    if not rows:
        return (
            "No iPhones are paired with Sanctuary. Open the phone icon in the dashboard's left rail and choose "
            "Add device, then scan the QR in the EDITH app."
        )
    lines = ["Paired iPhones:"]
    for row in rows:
        seen = row.last_seen_at.strftime("%Y-%m-%d %H:%M") if row.last_seen_at else "never"
        state = "revoked" if row.revoked_at else "active"
        lines.append(f"- {row.name} ({row.id[:8]}…): added {row.created_at.date()}, last seen {seen}, {state}")
    return "\n".join(lines)


@commands.command(
    "phones",
    "/phones",
    "Which iPhones are paired with Sanctuary, and when each was last seen.",
    group="Agent",
    running=True,
)
def phones(session: Session, agent: AgentSession, args: str) -> commands.Result:
    rows = session.exec(select(MobileDevice).order_by(MobileDevice.created_at.desc())).all()
    return commands.Result(notice=describe(list(rows)))
