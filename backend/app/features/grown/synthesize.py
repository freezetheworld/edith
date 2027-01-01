"""grown/synthesize: turn a recurring lesson into a PACK.md draft (no write).

Synthesis reads the lesson's vault markdown file (the words) and frames it as a
capability pack: a name, a one-line summary and the list of tools that pack would
slot into. The owner edits and approves in the panel; only THEN does it go through
the existing pack_write path. Nothing here writes to disk.
"""

from __future__ import annotations

import re

from app.features.grown.detect import _theme_of
from app.foundation.models import Lesson

_SAFE = re.compile(r"[^a-z0-9_-]")
_MAX_SUMMARY = 120


def slug_for(lesson: Lesson) -> str:
    theme = _SAFE.sub("-", _theme_of(lesson).lower()).strip("-")
    theme = re.sub(r"-{2,}", "-", theme)
    return (theme or "grown")[:40]


def pack_draft(lesson: Lesson, tools: list[str] | None = None) -> dict:
    """Return a PACK.md-front-matter draft for one lesson."""
    tools = tools or ("self_edit_propose", "self_edit_apply")
    summary = (lesson.why or lesson.slug or "").strip().replace("\n", " ")
    summary = summary[:_MAX_SUMMARY] + ("…" if len(summary) > _MAX_SUMMARY else "")
    if not summary:
        summary = "A lesson that has recurring often enough to become a capability pack."
    body = f"Grown from lesson `{lesson.slug}` (recurred {lesson.recurred}×).\n"
    return {
        "slug": slug_for(lesson),
        "summary": summary,
        "tools": list(tools),
        "body": body,
    }


def render_pack_md(draft: dict) -> str:
    """Render the final PACK.md text for the draft (what the owner will see)."""
    tools = ", ".join(draft["tools"])
    return (
        f"---\n"
        f"name: {draft['slug']}\n"
        f"summary: {draft['summary']}\n"
        f"tools: {tools}\n"
        f"---\n"
        f"{draft['body']}\n"
    )
