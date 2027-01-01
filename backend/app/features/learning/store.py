"""The lesson library: one markdown file per lesson in vault/learned/, state and counters in the database.

The file is the content, so the vault's git history is the version history and undo comes free. An owner edit changes the
hash, which turns the lesson into the owner's and locks it against silent review edits.
"""

import hashlib
import re
from datetime import UTC, datetime, timedelta

from sqlmodel import Session, col, select

from app.features.vault import store as vault
from app.foundation import journal
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import Incident, Lesson

SLUG_WORD = re.compile(r"[a-z0-9]+")
STATES = ("candidate", "trial", "active", "retired", "rejected")
KINDS = ("rule", "playbook")


def _now() -> datetime:
    return datetime.now(UTC)


def hash_of(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()[:16]


def slugify(text: str, fallback: str = "lesson") -> str:
    words = SLUG_WORD.findall(text.lower())[:5]
    slug = "-".join(words) or fallback
    return slug[:40].strip("-") or fallback


def unique_slug(base: str) -> str:
    with Session(engine) as s:
        taken = set(s.exec(select(Lesson.slug)).all())
    slug, n = base, 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    return slug


def max_chars(kind: str) -> int:
    return settings.learn_playbook_chars if kind == "playbook" else settings.learn_rule_chars


def text_of(lesson: Lesson) -> str:
    try:
        return vault.read(lesson.file).strip()
    except (ValueError, OSError):
        return ""


def _write(lesson: Lesson, text: str) -> None:
    vault.write(lesson.file, text.strip() + "\n")


def create(
    *,
    kind: str,
    origin: str,
    state: str,
    text: str,
    trigger: dict,
    why: str = "",
    provenance: dict | None = None,
    incident_ids: list | None = None,
    locked: bool = False,
    slug: str = "",
) -> Lesson:
    kind = kind if kind in KINDS else "rule"
    base = slug or slugify(text, kind)
    row = Lesson(
        slug=unique_slug(base),
        kind=kind,
        origin=origin,
        state=state if state in STATES else "candidate",
        locked=locked,
        trigger=trigger,
        file=f"learned/{unique_slug(base)}.md",
        content_hash=hash_of(text),
        why=why,
        provenance=provenance or {},
        incident_ids=incident_ids or [],
        expires_at=_now() + timedelta(days=settings.learn_trial_days) if state == "trial" else None,
    )
    row.file = f"learned/{row.slug}.md"
    with Session(engine) as s:
        s.add(row)
        s.commit()
        s.refresh(row)
        s.expunge(row)
    _write(row, text)
    if origin != "owner":
        journal.record("lesson", "added", text.strip().splitlines()[0][:200] if text.strip() else row.slug, subject=f"lesson:{row.id}",
                       after=text, reason=why, origin="learning", undo={"id": row.id, "state": "retired"})  # fmt: skip
    return row


def _journal_state(row: Lesson, old: str) -> None:
    """She changed a lesson's standing on her own evidence (trial, kept, retired): one Activity entry, undoable."""
    if row.state != old:
        action = {"active": "kept", "trial": "trial", "retired": "retired"}.get(row.state, row.state)
        journal.record("lesson", action, row.slug, subject=f"lesson:{row.id}", before=old, after=row.state,
                       reason=row.why or "", origin="learning", undo={"id": row.id, "state": old})  # fmt: skip


@journal.undoer("lesson")
def _undo_lesson(entry) -> str:
    row = set_state(int(entry.undo["id"]), str(entry.undo["state"]))
    return f"Lesson {row.slug} is {row.state} again." if entry.action != "added" else f"Lesson {row.slug} retired."


def owner_rule(session_id: int, text: str, why: str = "") -> Lesson:
    """A rule the owner taught directly. Active at once, locked, never withheld."""
    text = text.strip()
    if not text:
        raise ValueError("Say what the rule is.")
    if len(text) > settings.learn_rule_chars:
        raise ValueError(f"A rule is at most {settings.learn_rule_chars} characters; keep it to one instruction.")
    return create(
        kind="rule",
        origin="owner",
        state="active",
        text=text,
        trigger={"on": "always"},
        why=why or "Taught by the owner in chat.",
        provenance={"source": "chat", "session_id": session_id, "trust": "owner"},
        locked=True,
    )


def edit(lesson_id: int, text: str, why: str | None = None) -> Lesson:
    """An owner edit: the new words are theirs, so the lesson is locked and keeps its state."""
    text = text.strip()
    with Session(engine) as s:
        row = s.get(Lesson, lesson_id)
        if not row:
            raise KeyError("lesson_not_found")
        if len(text) > max_chars(row.kind):
            raise ValueError(f"A {row.kind} is at most {max_chars(row.kind)} characters.")
        _write(row, text)
        row.content_hash = hash_of(text)
        row.origin = "owner"
        row.locked = True
        row.version += 1
        row.applied = row.withheld = row.recurred = row.recurred_withheld = 0
        if why is not None:
            row.why = why
        row.last_applied_at = None
        s.add(row)
        s.commit()
        s.refresh(row)
        s.expunge(row)
    return row


def set_state(lesson_id: int, state: str, *, reject: bool = False) -> Lesson:
    with Session(engine) as s:
        row = s.get(Lesson, lesson_id)
        if not row:
            raise KeyError("lesson_not_found")
        if row.locked and state in ("retired", "rejected") and row.origin == "owner":
            raise PermissionError("locked_lesson")  # the owner may delete it, not the pipeline
        row.state = state
        if reject:
            row.owner_rejects += 1
        if state == "active":
            row.expires_at = None
        s.add(row)
        s.commit()
        s.refresh(row)
        s.expunge(row)
    return row


def remove(lesson_id: int) -> None:
    with Session(engine) as s:
        row = s.get(Lesson, lesson_id)
        if not row:
            raise KeyError("lesson_not_found")
        target = vault.root() / row.file
        if target.exists():
            target.unlink()  # the vault's git history keeps the words
        s.delete(row)
        s.commit()


def lessons(state: str | None = None) -> list[Lesson]:
    with Session(engine) as s:
        query = select(Lesson)
        if state:
            query = query.where(Lesson.state == state)
        rows = list(s.exec(query.order_by(col(Lesson.id).desc())).all())
        for row in rows:
            s.expunge(row)
    return rows


def deliverable() -> list[Lesson]:
    # Candidates are advice, not standing rules: delivering them is how a lesson earns its promotion instead of
    # sitting in vault/learned/ forever. They are labelled as unproven by `apply._note`.
    return [lesson for lesson in lessons() if lesson.state in ("active", "trial", "candidate")]


def standing() -> list[Lesson]:
    return [lesson for lesson in deliverable() if (lesson.trigger or {}).get("on") == "always"]


def standing_text() -> str:
    """What goes in every prompt: only owned, always-on rules, in a stable order and under a hard budget."""
    lines, used = [], 0
    for lesson in sorted((x for x in standing() if x.origin == "owner"), key=lambda x: x.id):
        text = f"- {text_of(lesson)}"
        if used + len(text) > settings.learn_standing_chars:
            break
        used += len(text)
        lines.append(text)
    return "\n".join(lines)


def record_application(lesson: Lesson, *, withheld: bool = False) -> None:
    with Session(engine) as s:
        row = s.get(Lesson, lesson.id)
        if not row:
            return
        if withheld:
            row.withheld += 1
        else:
            row.applied += 1
            row.last_applied_at = _now()
        s.add(row)
        s.commit()


def _signatures(lesson: Lesson) -> set[str]:
    if not lesson.incident_ids:
        return set()
    with Session(engine) as s:
        return set(s.exec(select(Incident.signature).where(Incident.id.in_(lesson.incident_ids))).all())


def record_recurrence(lesson_ids: list[int], signature: str) -> None:
    """A lesson was delivered earlier this turn and the same failure came back: that is the outcome that matters."""
    if not lesson_ids:
        return
    changed: list = []
    with Session(engine) as s:
        s.expire_on_commit = False
        for lesson_id in set(lesson_ids):
            row = s.get(Lesson, lesson_id)
            if row is None or signature not in _signatures(row):
                continue  # only the failure it was written for counts
            old = row.state
            row.recurred += 1
            row.last_outcome_at = _now()
            if row.state == "trial" and row.recurred >= 3 and row.recurred >= row.applied - 1:
                row.state = "retired"  # three times in a row: it is not helping
            elif row.state == "trial" and row.applied >= 3 and row.recurred * 3 <= row.applied and row.owner_rejects == 0:
                row.state = "active"
            elif (
                row.state == "candidate"
                and row.applied >= 3
                and row.recurred * 3 <= row.applied
                and row.owner_rejects == 0
            ):
                row.state = "trial"  # it has been delivered a few times and did not come back: give it a real trial
                row.expires_at = _now() + timedelta(days=settings.learn_trial_days)
            s.add(row)
            changed.append((row, old))
        s.commit()
    for row, old in changed:
        _journal_state(row, old)


def record_withheld_recurrence(lesson_ids: list[int], signature: str) -> None:
    if not lesson_ids:
        return
    changed: list = []
    with Session(engine) as s:
        s.expire_on_commit = False
        for lesson_id in set(lesson_ids):
            row = s.get(Lesson, lesson_id)
            if row is None or signature not in _signatures(row):
                continue
            old = row.state
            row.recurred_withheld += 1
            row.last_outcome_at = _now()
            if row.state == "trial" and row.withheld >= 3 and row.recurred_withheld >= row.withheld - 1:
                row.state = "retired"  # withdrawing it changed nothing: it is not helping
            s.add(row)
            changed.append((row, old))
        s.commit()
    for row, old in changed:
        _journal_state(row, old)


def retire_expired() -> int:
    """A trial that never found enough data is retired honestly, not kept alive as decoration."""
    cutoff = _now()
    n = 0
    changed: list = []
    with Session(engine) as s:
        s.expire_on_commit = False
        for row in s.exec(select(Lesson).where(Lesson.state == "trial")).all():
            old = row.state
            if row.expires_at and row.expires_at <= cutoff and row.applied == 0 and not row.pinned:
                row.state = "retired"
                row.why = (row.why + " (Retired: not enough evidence in the trial.)").strip()
                s.add(row)
                changed.append((row, old))
                n += 1
        s.commit()
    for row, old in changed:
        _journal_state(row, old)
    return n
