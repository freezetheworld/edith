"""The Design node's images reach only the lead, and only once the owner connects the node."""

import io

from PIL import Image

from app.features.design import store
from app.foundation.config import settings


def test_images_reach_claude_only_once_connected_and_file_names_cannot_escape(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "orchestra_worktrees", str(tmp_path / "worktrees"))
    raw = io.BytesIO()
    Image.new("RGB", (2400, 1200), "white").save(raw, "PNG")
    image = store.add(1, "../../etc/mockup.png", raw.getvalue())
    assert image["name"] == "mockup.png"
    assert list((tmp_path / "design" / "1").glob("*.png"))  # stored outside every repo and worktree

    assert store.for_claude(1)["images"] == []  # not connected: Claude sees nothing
    assert store.lead_note(1) == ""
    store.set_connected(1, True)
    assert "1 you have not seen yet" in store.lead_note(1)
    seen = store.for_claude(1)["images"]
    assert len(seen) == 1 and seen[0]["mime"] == "image/png"
    assert store.lead_note(1) == ""  # looked at: the next turn is not told again

    assert store.file_of(1, "../index") is None and not store.remove(1, "../index")
