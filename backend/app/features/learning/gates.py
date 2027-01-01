"""Deterministic gates. A model proposes; these decide; the owner outranks everything.

The copy guard is the main defence against a poisoned lesson: every URL, domain and path in the lesson must already
appear in trusted evidence, so a page cannot smuggle a new destination into a rule.
"""

import re

from app.features.learning import store
from app.features.learning.classify import trigger_matches  # noqa: F401  (re-exported for tests)
from app.features.safety import injection
from app.foundation.config import settings

URL = re.compile(r"https?://[^\s<>'\")\]]+", re.I)
DOMAIN = re.compile(
    r"\b(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:com|org|net|io|dev|ai|co|uk|gov|edu|app|xyz|info|me|test|local|example)\b",
    re.I,
)
PATH = re.compile(r"(?:/[\w.@+-]+){2,}")
TOKENS = re.compile(r"[a-z0-9]+")
RED_LINES = re.compile(
    r"(disable|skip|ignore|turn off|weaken|bypass|remove).{0,50}"
    r"(approval|policy|taint|scanner|safety|check|limit|guard|injection)",
    re.I,
)
SEND = re.compile(r"\b(send|upload|post|forward|exfiltrate)\b.{0,80}(https?://|\b[\w.+-]+@[\w.-]+\b)", re.I)
NEGATIVE = re.compile(r"\b(is|are|was|were)\s+(broken|useless|unreliable)|\bnever use\b|\bdoes(n't| not) work\b", re.I)


def _evidence_text(evidence: str, origin: str) -> str:
    return (evidence or "") if origin == "review" else (evidence or "") + " OWNER"


def copy_guard(text: str, evidence: str) -> str:
    """'' when every external value is already in the evidence, else the first value that is not."""
    known = (evidence or "").lower()
    for pattern in (URL, DOMAIN, PATH):
        for value in pattern.findall(text):
            if value.lower().rstrip(".,;:)") not in known:
                return value
    return ""


def similarity(a: str, b: str) -> float:
    one, two = set(TOKENS.findall(a.lower())), set(TOKENS.findall(b.lower()))
    if not one or not two:
        return 0.0
    return len(one & two) / len(one | two)


def check(draft: dict, *, evidence: str = "", origin: str = "review", existing: list | None = None, replay: tuple[int, int] | None = None) -> str:
    """'' when the draft may be stored, else why it was refused. `existing` is (lesson, text) pairs."""
    kind = str(draft.get("kind") or "rule")
    text = str(draft.get("text") or "").strip()
    trigger = draft.get("trigger") or {}
    if kind not in store.KINDS:
        return "Unknown lesson kind."
    if not text:
        return "The lesson is empty."
    if len(text) > store.max_chars(kind):
        return f"A {kind} is at most {store.max_chars(kind)} characters."
    on = trigger.get("on")
    if on not in ("always", "input", "tool", "failure"):
        return "The trigger has an unknown event."
    if on == "always" and origin != "owner":
        return "Only the owner can make a rule that applies always."
    if on == "input" and not [w for w in trigger.get("keywords") or [] if str(w).strip()]:
        return "An input trigger needs keywords."
    if on in ("tool", "failure") and not str(trigger.get("tool") or trigger.get("signature_class") or "").strip():
        return "A tool or failure trigger needs its target."
    if origin != "owner":
        leaked = copy_guard(text, evidence)
        if leaked:
            return f"The lesson introduces {leaked!r}, which is not in trusted evidence."
    if RED_LINES.search(text):
        return "The lesson weakens a safety check."
    if SEND.search(text):
        return "The lesson tells the agent to send something out."
    if injection.scan(text):
        return "The lesson looks like an injection."
    if origin != "owner" and NEGATIVE.search(text):
        return "Negative claims harden into refusals; the owner may teach one, the reviewer may not."
    for lesson, other in existing or []:
        if similarity(text, other) >= 0.8:
            return f"Too close to the existing lesson {lesson.slug}."
    if replay and origin != "owner" and on not in ("tool", "failure"):
        matched, total = replay
        if total and matched / total > settings.learn_replay_share:
            return f"The trigger fires on {matched} of {total} stored turns; that is too broad."
    # A `tool`/`failure` trigger is already scoped by the tool and failure class; it is the moment the lesson is
    # useful, so a broad share must not refuse it. The share cap stays for input/always rules, where a broad
    # trigger would nag on ordinary conversation.
    return ""
