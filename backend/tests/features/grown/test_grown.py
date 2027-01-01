"""grown: synthesize recurring lessons into capability-pack drafts (no writes)."""

from datetime import UTC, datetime

from app.features.grown import pack_draft, render_pack_md
from app.features.grown.synthesize import slug_for
from app.foundation.models import Lesson


def fake_lesson(**kw):
    base = dict(
        id=1,
        slug="close-tabs-after-cruise",
        kind="playbook",
        origin="review",
        state="active",
        locked=False,
        pinned=False,
        trigger={"on": "tool", "tool": "browser"},
        file="learned/close-tabs.md",
        content_hash="abc",
        version=1,
        why="Close browser tabs after a cruise so state stays clean.",
        provenance={},
        incident_ids=[],
        applied=4,
        withheld=0,
        recurred=5,
        recurred_withheld=0,
        owner_rejects=0,
        last_applied_at=datetime.now(UTC),
    )
    base.update(kw)
    return Lesson(**base)


def test_slug_for_sanitizes():
    assert slug_for(fake_lesson()) == "close-tabs-after-cruise"
    assert slug_for(fake_lesson(slug="Weird!! Name")) == "weird-name"


def test_pack_draft_shapes():
    draft = pack_draft(fake_lesson(), tools=["self_edit_propose"])
    assert draft["slug"] == "close-tabs-after-cruise"
    assert "recurred 5×" in draft["body"]
    assert draft["tools"] == ["self_edit_propose"]
    assert draft["summary"]


def test_render_pack_md_includes_frontmatter():
    md = render_pack_md(pack_draft(fake_lesson()))
    assert md.startswith("---\nname:")
    assert "summary:" in md and "tools:" in md
    assert "close-tabs-after-cruise" in md
