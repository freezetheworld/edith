"""grown/detect: find lessons that recurred enough to deserve a capability pack.

The growth loop watches the learning library for *recurrence*: a lesson that has
been applied repeatedly (recurred >= RESURGE_MIN) is a candidate to become a
reusable tool/playbook pack rather than a one-off nudge. Detection is pure and
cheap: it only reads lessons and does not write anything. The owner sees the
proposals in the panel and approves/rejects them.
"""

from __future__ import annotations

import re

from app.features.learning.store import lessons
from app.foundation.models import Lesson

RECUR_MIN = 3          # times a lesson must have recurred to be a candidate
AVAILABLE_TOOLS = ("self_edit_propose", "self_edit_apply", "pack_write", "pack_remove")


def _theme_of(lesson: Lesson) -> str:
    """Coarse theme from the slug or first words of content (best effort)."""
    slug = lesson.slug or ""
    theme = re.sub(r"[-_]", " ", slug).strip()
    return theme[:48] or "unthemed"


def candidates(limit: int = 8) -> list[Lesson]:
    """Lessons that recurred enough, active/trial, not locked, sorted by recurrence."""
    rows = lessons()
    return sorted(
        (row for row in rows
         if row.recurred >= RECUR_MIN
         and row.state in ("active", "trial")
         and not row.locked),
        key=lambda r: (-r.recurred, r.slug),
    )[:limit]


def propose(limit: int = 8) -> list[dict]:
    """Return proposal dicts ready for the panel/API (no side effects)."""
    out = []
    for lesson in candidates(limit):
        out.append(
            {
                "lesson_id": lesson.id,
                "slug": lesson.slug,
                "theme": _theme_of(lesson),
                "recurred": lesson.recurred,
                "kind": lesson.kind,
                "origin": lesson.origin,
                "why": (lesson.why or "")[:200],
                "tools": AVAILABLE_TOOLS,
            }
        )
    return out
