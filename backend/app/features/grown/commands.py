"""The /grown command: what the growth loop has drafted lately, for the chat.

The drafts live in detect/synthesize. The growth loop (plugin.py) writes them as packs on its own after each turn.
"""

from app.agent.commands import Result, command
from app.features.grown.detect import propose


@command("grown", "/grown", "Show lessons that keep recurring and the packs grown from them.", group="Learning", running=True)
def grown(session, agent, args):
    drafts = propose()
    if not drafts:
        return Result(notice="Nothing to grow yet. A lesson that keeps coming back becomes a pack on its own.")
    lines = [f"Grown from recurring lessons ({len(drafts)}); each is a pack, listed on the Activity page:"]
    lines += [f"  #{d['lesson_id']} {d['slug']} — recurred {d['recurred']}×: {d['why']}" for d in drafts]
    return Result(notice="\n".join(lines))
