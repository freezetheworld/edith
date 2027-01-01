"""Incidents: what went wrong, recorded by the harness because the model will not volunteer it.

One-off web failures are counted, not reviewed: most are the site being down, and a lesson about that hardens into a
refusal long after the site works again. A signature that recurs in the turn, a denial, a correction, a stop or a spent
budget is worth reading.
"""

import re
from dataclasses import dataclass, field

from sqlmodel import Session, select

from app.features.learning.classify import classify, is_web
from app.foundation.db import engine
from app.foundation.models import Incident

CORRECTION = re.compile(
    r"\b(from now on|stop doing|don't do|do not do|that was wrong|not what i (asked|meant)|i prefer|i meant|"
    r"always|never|remember (that|this))\b",
    re.I,
)
EXCERPT = 240
LOCAL = ("code_run", "shell_run", "proc_start", "code_read", "code_patch", "code_write", "code_search", "code_diff", "code_undo", "vault_read", "vault_write")


@dataclass
class Turn:
    """What this turn has seen. Reset at turn.start so a recurrence is per turn, not per chat."""

    signatures: dict[str, int] = field(default_factory=dict)
    incident_sigs: set[str] = field(default_factory=set)
    domains_failed: set[str] = field(default_factory=set)
    domains_ok: set[str] = field(default_factory=set)
    delivered: list[int] = field(default_factory=list)
    withheld: list[int] = field(default_factory=list)
    notes: int = 0
    correction: bool = False


def correction_signal(text: str) -> bool:
    return bool(CORRECTION.search(text or ""))


def chats_with(signature: str) -> int:
    with Session(engine) as s:
        rows = s.exec(select(Incident.session_id).where(Incident.signature == signature)).all()
    return len(set(rows))


def _add(**fields) -> Incident:
    with Session(engine) as s:
        row = Incident(**fields)
        s.add(row)
        s.commit()
        s.refresh(row)
        s.expunge(row)
    return row


def _seen(session: int, signature: str) -> bool:
    with Session(engine) as s:
        row = s.exec(
            select(Incident).where(Incident.session_id == session, Incident.signature == signature)
        ).first()
    return row is not None


def failure(session: int, data: dict, turn: Turn) -> Incident | None:
    """Read one failed tool.result. Returns a new incident only when it is not just the web being unreliable."""
    name = str(data.get("name") or "")
    failure_class, signature = classify(data)
    turn.signatures[signature] = turn.signatures.get(signature, 0) + 1
    recurred = turn.signatures[signature]

    if is_web(name):
        domain = signature.rsplit(":", 1)[-1]
        turn.domains_failed.add(domain)
        if recurred < 2:  # one dead page is noise; two on one signature is a pattern
            return None

    if signature in turn.incident_sigs:
        return None  # one incident per signature per turn, however many retries follow
    turn.incident_sigs.add(signature)

    denied = data.get("status") == "denied"
    trust = "trusted" if denied or is_web(name) else ("local" if name in LOCAL else "local")
    text = "" if is_web(name) else str(data.get("text") or "")[:EXCERPT]
    return _add(
        session_id=session,
        kind="denied" if denied else "failure",
        failure_class=failure_class,
        tool=name,
        signature=signature,
        evidence=[
            {
                "call": data.get("id", ""),
                "tool": name,
                "class": failure_class,
                "status": data.get("status", ""),
                "ms": data.get("ms", 0),
            }
        ],
        trust=trust,
        text=text,
    )


def correction(session: int, text: str) -> Incident:
    return _add(
        session_id=session,
        kind="correction",
        failure_class="",
        tool="owner",
        signature="correction:owner",
        evidence=[{"text": text[:EXCERPT]}],
        trust="owner",
        text=text[:EXCERPT],
    )


def turn_ended(session: int, reason: str) -> Incident | None:
    """A stop, a spent budget or a model error is an incident by itself; the review may find nothing to teach."""
    if reason not in ("stopped", "budget", "error"):
        return None
    if _seen(session, f"turn:{reason}"):
        return None
    return _add(
        session_id=session,
        kind={"stopped": "stop", "budget": "budget", "error": "error"}[reason],
        signature=f"turn:{reason}",
        evidence=[{"turn": reason}],
        trust="trusted",
    )
