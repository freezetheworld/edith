"""One trace per turn (docs/53 Phase 1): what the model was asked, what it called, how long each step took and what it cost
in tokens, read back from the event log the loop already writes and the usage rows each model call already leaves.
Nothing new is recorded; this is the view later phases debug with."""

from sqlmodel import Session, select

from app.foundation.models import AgentEvent, UsageEvent


def turns(events: list[AgentEvent], usage: list[UsageEvent]) -> list[dict]:
    """Group a chat's events into turns: [{started, ended, reason, steps: [...], tokens: {...}}], newest last."""
    out: list[dict] = []
    cur: dict | None = None
    last_ts = 0.0
    for e in events:
        if e.type == "turn.start" and cur is not None and not cur["steps"] and cur["ended"] is None:
            continue  # the input that started this turn already opened it
        if e.type in ("turn.start", "input") and (cur is None or cur["ended"] is not None) or cur is None:
            cur = {"started": e.ts, "ended": None, "reason": "", "steps": [], "prompt_tokens": 0, "completion_tokens": 0}
            out.append(cur)
            last_ts = e.ts
            if e.type in ("turn.start", "input"):
                continue
        if e.type == "model.reply":
            calls = [c.get("name", "") for c in e.data.get("tool_calls") or []]
            cur["steps"].append({"kind": "model", "ms": round((e.ts - last_ts) * 1000), "calls": calls,
                                 "answer": bool(e.data.get("content")) and not calls})  # fmt: skip
        elif e.type == "tool.result":
            cur["steps"].append({"kind": "tool", "name": e.data.get("name", ""), "ms": int(e.data.get("ms") or 0),
                                 "status": e.data.get("status") or ("ok" if e.data.get("ok", True) else "error"),
                                 "summary": str(e.data.get("summary") or "")[:120]})  # fmt: skip
        elif e.type == "turn.end":
            cur["ended"], cur["reason"] = e.ts, e.data.get("reason", "")
        last_ts = e.ts
    for turn in out:  # usage rows carry wall-clock time: each belongs to the turn it falls in
        end = turn["ended"] or float("inf")
        for u in usage:
            at = u.created_at.timestamp()
            if turn["started"] - 1 <= at <= end + 1:
                turn["prompt_tokens"] += u.prompt_tokens
                turn["completion_tokens"] += u.completion_tokens
        turn["ms"] = round(((turn["ended"] or last_ts) - turn["started"]) * 1000)
        turn["model_calls"] = sum(1 for s in turn["steps"] if s["kind"] == "model")
        turn["tool_calls"] = sum(1 for s in turn["steps"] if s["kind"] == "tool")
    return out


def of_session(s: Session, session_id: int, last: int = 5) -> list[dict]:
    events = list(s.exec(select(AgentEvent).where(AgentEvent.session_id == session_id).order_by(AgentEvent.id)).all())
    usage = list(s.exec(select(UsageEvent).where(UsageEvent.session_id == session_id).order_by(UsageEvent.id)).all())
    return turns(events, usage)[-last:]
