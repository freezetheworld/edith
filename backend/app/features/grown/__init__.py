"""grown: the autonomous growth loop. Detect recurring lessons, synthesize draft
capability packs, and let the owner approve/reject them in the panel. Approving
routes the draft through the existing pack_write mechanism — it never writes to
disk by itself."""

from app.features.grown.detect import propose as detect_proposals
from app.features.grown.synthesize import pack_draft, render_pack_md

__all__ = ["detect_proposals", "pack_draft", "render_pack_md"]
