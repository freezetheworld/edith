"""/activity: what EDITH did by herself lately, in the chat. The full timeline with undo is the Activity page."""

from app.agent.commands import Result, command
from app.foundation import journal


@command("activity", "/activity", "Show what EDITH changed about herself lately (memories, skills, packs, lessons).", group="Learning", running=True)
def activity(session, agent, args):
    rows = journal.entries(limit=12)
    if not rows:
        return Result(notice="Nothing yet: what EDITH saves or changes on her own shows up here and on the Activity page.")
    lines = ["Lately, on her own (undo any of it on the Activity page):"]
    lines += [f"  {r.at:%d %b %H:%M} · {r.kind} {r.action}: {r.title[:90]}{' (undone)' if r.undone_at else ''}" for r in rows]
    return Result(notice="\n".join(lines))
