"""Replay a trigger over stored chats with no model call: it must match its source incident, and not everything else."""

from sqlmodel import Session, select

from app.features.learning.classify import classify, trigger_matches
from app.foundation.db import engine
from app.foundation.models import AgentEvent


def ratio(trigger: dict, *, session: int, sample: int = 400) -> tuple[int, int]:
    """(matching turns, total turns) over recent history; a 5% cap keeps a rule from firing all day."""
    on = (trigger or {}).get("on")
    if on == "input":
        with Session(engine) as s:
            rows = list(
                s.exec(
                    select(AgentEvent).where(AgentEvent.type == "input").order_by(AgentEvent.id.desc()).limit(sample)
                ).all()
            )
        texts = [str((r.data or {}).get("text") or "") for r in rows if not (r.data or {}).get("auto")]
        matched = sum(1 for text in texts if trigger_matches(trigger, text=text))
        return matched, len(texts)
    if on in ("tool", "failure"):
        with Session(engine) as s:
            rows = list(
                s.exec(
                    select(AgentEvent)
                    .where(AgentEvent.type == "tool.result")
                    .order_by(AgentEvent.id.desc())
                    .limit(sample)
                ).all()
            )
        if on == "tool":
            matched = sum(
                1
                for r in rows
                if trigger_matches(trigger, tool=str((r.data or {}).get("name") or ""), args=(r.data or {}).get("args") or {})
            )
        else:
            matched = 0
            for r in rows:
                data = r.data or {}
                if data.get("ok", True):
                    continue
                failure, signature = classify(data)
                if trigger_matches(
                    trigger,
                    tool=str(data.get("name") or ""),
                    args=data.get("args") or {},
                    failure=failure,
                    signature=signature,
                ):
                    matched += 1
        return matched, len(rows)
    return 0, 0


def matches_source(trigger: dict, incident) -> bool:
    """The trigger must at least match the incident that produced it; a rule about something else is a fabrication."""
    on = (trigger or {}).get("on")
    if on == "always":
        return True
    if incident.kind == "correction":
        return on == "input"
    if on == "input" or on == "tool":
        return on == "tool" and trigger.get("tool") == incident.tool
    if on == "failure":
        if trigger.get("signature_class") != incident.failure_class:
            return False
        if trigger.get("tool") and trigger["tool"] != incident.tool:
            return False
        domain = str(trigger.get("domain") or "").lower()
        return not domain or incident.signature.endswith(f":{domain}")
    return False
