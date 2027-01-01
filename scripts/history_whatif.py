#!/usr/bin/env python3
"""What would a history strategy send? Replays stored chats through candidates with no model call and prints the sizes.

Run from backend/: PYTHONPATH=. .venv/bin/python ../scripts/history_whatif.py [--min-results 8] [--limit 40]
"No cache" is every character sent; "ideal cache" counts only what follows the part shared with the previous request.
Sizes are characters of history only (no system prompt or tool schemas), so compare strategies, do not read them as tokens.
"""

import argparse
import json
import os
from dataclasses import dataclass

from sqlmodel import Session, col, select

from app.core.events import Event
from app.core.messages import INTERRUPTED, build_messages
from app.features.tokens import receipts
from app.foundation.db import engine
from app.foundation.models import AgentEvent

STUB = "[earlier page state omitted]"


def stubs(messages):
    idx = [i for i, m in enumerate(messages) if m["role"] == "tool" and m["content"] != INTERRUPTED]
    out = list(messages)
    for i in idx[:-2]:
        out[i] = {**out[i], "content": STUB}
    return out


def receipts_of(keep_chars: int):
    return lambda messages: receipts.compact(messages, keep_chars=keep_chars)


STRATEGIES = {
    "old stubs (keep 2)": stubs,
    "receipts, keep 4k": receipts_of(4000),
    "receipts, keep 8k": receipts_of(8000),
    "receipts, keep 16k": receipts_of(16000),
    "receipts, keep 32k": receipts_of(32000),
    "no trimming": lambda m: m,
}


@dataclass
class Tally:
    sent: int = 0
    fresh: int = 0
    lost: int = 0


def chars(messages):
    return json.dumps(messages, ensure_ascii=False)


def replay(events):
    """The messages at each model call of a stored chat."""
    for i, e in enumerate(events):
        if e.type == "model.reply" and (e.data.get("tool_calls") or e.data.get("content")):
            yield build_messages(events[:i])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-results", type=int, default=8)
    ap.add_argument("--limit", type=int, default=40)
    args = ap.parse_args()
    with Session(engine) as s:
        rows = s.exec(
            select(AgentEvent)
            .where(col(AgentEvent.type).in_(["input", "model.reply", "tool.result", "budget.note"]))
            .order_by(AgentEvent.id)
        ).all()
    chats: dict[int, list[Event]] = {}
    for r in rows:
        chats.setdefault(r.session_id, []).append(Event(r.type, r.session_id, dict(r.data or {}), id=r.id or 0))
    picked = [v for v in chats.values() if sum(e.type == "tool.result" for e in v) >= args.min_results]
    picked = sorted(picked, key=lambda v: -len(v))[: args.limit]
    totals = {name: Tally() for name in STRATEGIES}
    steps = 0
    for events in picked:
        previous = dict.fromkeys(STRATEGIES, "")
        for messages in replay(events):
            steps += 1
            for name, strategy in STRATEGIES.items():
                text = chars(strategy([dict(m) for m in messages]))
                shared = len(os.path.commonprefix([previous[name], text]))
                totals[name].sent += len(text)
                totals[name].fresh += len(text) - shared
                previous[name] = text
    print(f"{len(picked)} chats, {steps} model calls replayed\n")
    base = totals["old stubs (keep 2)"]
    print(f"{'strategy':26} {'no cache':>12} {'vs stubs':>9} {'ideal cache':>13} {'vs stubs':>9}")
    for name, t in totals.items():
        print(f"{name:26} {t.sent:12,} {t.sent / base.sent:9.2f} {t.fresh:13,} {t.fresh / base.fresh:9.2f}")


if __name__ == "__main__":
    main()
