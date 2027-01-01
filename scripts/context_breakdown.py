#!/usr/bin/env python3
"""What each model call of a stored chat carried, by part, and how much of its page text was new (docs/42 step 1).

Run from backend/ (in a container: with the image's backend/.venv/bin/python):
    PYTHONPATH=. .venv/bin/python ../scripts/context_breakdown.py 98 99 [--every 10]

Replays the event log through build_messages + receipts.compact, the same as a live request, with no model call. Counts
characters of history only: add the fixed part (system prompt + tool schemas, about 6-8k tokens) for the whole request.
reasoning_content is left out: only api.deepseek.com is sent it back (providers/client.py REASONING_BACK).
The page lines show what docs/42 found in chats 98-99: element lists dwarf page text on card sites, and most kept page
text repeats an earlier look.
"""

import argparse
import collections

from sqlmodel import Session, col, select

from app.core.events import Event
from app.core.messages import build_messages
from app.features.tokens import receipts
from app.foundation.db import engine
from app.foundation.models import AgentEvent, UsageEvent


def parts(messages: list[dict]) -> collections.Counter:
    calls = {
        c["id"]: c["function"]["name"] for m in messages if m["role"] == "assistant" for c in m.get("tool_calls") or []
    }
    b: collections.Counter = collections.Counter()
    for m in messages:
        c = m.get("content") or ""
        if m["role"] == "tool":
            name = calls.get(m.get("tool_call_id"), "?")
            if c.startswith("[Earlier page"):
                b["old pages"] += len(c)
            elif c.startswith("[Shortened"):
                b["other receipts"] += len(c)
            elif name.startswith("browser_"):
                b["live page"] += len(c)
            else:
                b["other results"] += len(c)
        elif m["role"] == "assistant":
            b["assistant"] += len(c) + sum(
                len(t["function"].get("arguments") or "") + 40 for t in m.get("tool_calls") or []
            )
        else:
            b[m["role"]] += len(c)
    return b


def pages(events: list[Event]) -> str:
    seen: set[str] = set()
    text = elements = total = unique = n = 0
    for e in events:
        name = str(e.data.get("name") or "")
        if e.type != "tool.result" or not name.startswith("browser_") or name in receipts.NOT_PAGES:
            continue
        body = str(e.data.get("text") or "")
        n += 1
        m = receipts._TEXT.search(body)
        lines = (m.group(1) if m else "").splitlines()
        text += sum(len(x) for x in lines)
        at = body.find("Elements (")
        elements += len(body) - at if at > 0 else 0
        for line in (x.strip() for x in lines):
            if line:
                total += len(line)
                if line not in seen:
                    seen.add(line)
                    unique += len(line)
    share = unique * 100 // max(total, 1)
    return (
        f"{n} page results: page text {text:,} chars, element lists {elements:,}; new text lines {share}% of kept text"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("sessions", type=int, nargs="+")
    ap.add_argument("--every", type=int, default=10, help="print every Nth call (the last is always printed)")
    args = ap.parse_args()
    for sid in args.sessions:
        with Session(engine) as s:
            rows = s.exec(select(AgentEvent).where(AgentEvent.session_id == sid).order_by(col(AgentEvent.id))).all()
            usage = [
                u.prompt_tokens
                for u in s.exec(
                    select(UsageEvent).where(UsageEvent.session_id == sid).order_by(col(UsageEvent.id))
                ).all()
            ]
        events = [Event(r.type, r.session_id, dict(r.data or {}), id=r.id or 0) for r in rows]
        keep = receipts.budget(sid)
        replies = [i for i, e in enumerate(events) if e.type == "model.reply"]
        print(f"== chat {sid}: {len(replies)} model calls, {sum(usage):,} prompt tokens billed")
        for k, i in enumerate(replies, 1):
            if k % args.every and k != len(replies):
                continue
            b = parts(receipts.compact([dict(m) for m in build_messages(events[:i])], keep))
            billed = usage[k - 1] if k - 1 < len(usage) else "?"
            shown = ", ".join(f"{key} {v:,}" for key, v in b.most_common())
            print(f"call {k:3}: billed {billed} tokens | history {sum(b.values()):,} chars: {shown}")
        print(pages(events))
        print()


if __name__ == "__main__":
    main()
