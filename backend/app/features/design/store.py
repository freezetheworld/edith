"""The Design node's files, per mission: the owner's reference images, whether the node is connected to Claude, which
images Claude has looked at, and the design plan Claude wrote.

They live outside every repo (beside the orchestra worktrees), so no crew worktree ever holds them and hot reload never
sees them. Only the lead sees the images, through the sanctuary MCP tool design_refs (router.py /claude)."""

import base64
import io
import json
import logging
import re
import secrets
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image, ImageOps

from app.foundation.config import settings

MAX_BYTES = 20 * 1024 * 1024
MAX_IMAGES = 40
MAX_PLAN = 100_000
CLAUDE_EDGE = (
    1568  # the longest side Claude reads at full detail; larger images are scaled down for it (the original stays)
)
CLAUDE_MAX_B64 = 4_500_000  # under the 5 MB per-image limit
PAGE = 6  # images per design_refs call
TYPES = {
    "PNG": ("image/png", "png"),
    "JPEG": ("image/jpeg", "jpg"),
    "WEBP": ("image/webp", "webp"),
    "GIF": ("image/gif", "gif"),
}
IMAGE_ID = re.compile(r"^[0-9a-f]{16}$")
_lock = threading.Lock()


class DesignError(ValueError):
    """The owner's input was refused; the message says why, in words the owner reads."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


log = logging.getLogger(__name__)


def root() -> Path:
    return Path(settings.orchestra_worktrees).expanduser().resolve().parent / "design"


def sweep() -> int:
    """Remove the folders of missions that no longer exist. Only folders named by a mission id are touched, and only
    when the mission list could be read: an unreadable database deletes nothing."""
    from sqlmodel import Session, select

    from app.features.orchestra.models import Mission
    from app.foundation.db import engine

    base = root()
    if not base.is_dir():
        return 0
    try:
        with Session(engine) as session:
            alive = {str(mission_id) for mission_id in session.exec(select(Mission.id)).all()}
    except Exception:  # noqa: BLE001
        log.warning("design sweep skipped: the mission list could not be read")
        return 0
    removed = 0
    for path in base.iterdir():
        if path.is_dir() and path.name.isdigit() and path.name not in alive:
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
    return removed


def folder(mission_id: int) -> Path:
    return root() / str(int(mission_id))


def _index(mission_id: int) -> Path:
    return folder(mission_id) / "index.json"


def load(mission_id: int) -> dict:
    try:
        data = json.loads(_index(mission_id).read_text())
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("connected", False)
    data.setdefault("images", [])
    data.setdefault("seen", [])
    data.setdefault("plan_at", None)
    return data


def _save(mission_id: int, data: dict) -> None:
    path = _index(mission_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)  # atomic: a crash never leaves half an index


def _clean_name(name: str) -> str:
    name = Path(name or "").name.strip()
    name = re.sub(r"[\x00-\x1f]", "", name)[:120]
    return name or "image"


def unseen(data: dict) -> int:
    seen = set(data["seen"])
    return sum(1 for image in data["images"] if image["id"] not in seen)


def plan(mission_id: int) -> str:
    try:
        return (folder(mission_id) / "plan.md").read_text()
    except OSError:
        return ""


def add(mission_id: int, name: str, raw: bytes) -> dict:
    name = _clean_name(name)
    if len(raw) > MAX_BYTES:
        raise DesignError("over 20 MB")
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            fmt = probe.format
            probe.verify()
        with Image.open(io.BytesIO(raw)) as img:
            width, height = img.size
    except Exception as exc:  # noqa: BLE001 — any decoder failure means "not an image we take"
        raise DesignError("not a PNG, JPEG, WebP or GIF image") from exc
    if fmt not in TYPES:
        raise DesignError("not a PNG, JPEG, WebP or GIF image")
    mime, ext = TYPES[fmt]
    with _lock:
        data = load(mission_id)
        if len(data["images"]) >= MAX_IMAGES:
            raise DesignError(f"the Design node already holds {MAX_IMAGES} images; remove some first")
        image_id = secrets.token_hex(8)
        folder(mission_id).mkdir(parents=True, exist_ok=True)
        (folder(mission_id) / f"{image_id}.{ext}").write_bytes(raw)
        entry = {
            "id": image_id,
            "name": name,
            "mime": mime,
            "ext": ext,
            "size": len(raw),
            "w": width,
            "h": height,
            "at": _now(),
        }
        data["images"].append(entry)
        _save(mission_id, data)
    return entry


def file_of(mission_id: int, image_id: str) -> tuple[Path, str] | None:
    if not IMAGE_ID.match(image_id or ""):
        return None
    for image in load(mission_id)["images"]:
        if image["id"] == image_id:
            path = folder(mission_id) / f"{image_id}.{image['ext']}"
            return (path, image["mime"]) if path.is_file() else None
    return None


def remove(mission_id: int, image_id: str) -> bool:
    if not IMAGE_ID.match(image_id or ""):
        return False
    with _lock:
        data = load(mission_id)
        keep = [image for image in data["images"] if image["id"] != image_id]
        if len(keep) == len(data["images"]):
            return False
        gone = next(image for image in data["images"] if image["id"] == image_id)
        data["images"] = keep
        data["seen"] = [seen for seen in data["seen"] if seen != image_id]
        _save(mission_id, data)
    (folder(mission_id) / f"{image_id}.{gone['ext']}").unlink(missing_ok=True)
    return True


def set_connected(mission_id: int, connected: bool) -> dict:
    with _lock:
        data = load(mission_id)
        data["connected"] = bool(connected)
        _save(mission_id, data)
    return data


def save_plan(mission_id: int, text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise DesignError("The plan is empty.")
    if len(text) > MAX_PLAN:
        raise DesignError("The plan is over 100 000 characters; keep it to what the builders need.")
    with _lock:
        data = load(mission_id)
        folder(mission_id).mkdir(parents=True, exist_ok=True)
        (folder(mission_id) / "plan.md").write_text(text)
        data["plan_at"] = _now()
        _save(mission_id, data)
    return data["plan_at"]


def _for_claude(path: Path) -> tuple[str, str]:
    """(mime, base64) small enough for Claude: scaled to CLAUDE_EDGE, the first frame of a GIF, PNG unless JPEG is smaller."""
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        img.thumbnail((CLAUDE_EDGE, CLAUDE_EDGE))
        has_alpha = img.mode in ("RGBA", "LA", "P")
        out = io.BytesIO()
        img.convert("RGBA" if has_alpha else "RGB").save(out, "PNG", optimize=True)
        if len(out.getvalue()) * 4 // 3 > CLAUDE_MAX_B64 or (not has_alpha and len(out.getvalue()) > 1_500_000):
            out = io.BytesIO()
            img.convert("RGB").save(out, "JPEG", quality=88)
            return "image/jpeg", base64.b64encode(out.getvalue()).decode()
        return "image/png", base64.b64encode(out.getvalue()).decode()


def for_claude(mission_id: int, start: int = 0) -> dict:
    """One page of images for the lead, and mark them seen. Not connected: no images at all."""
    data = load(mission_id)
    if not data["connected"]:
        return {
            "connected": False,
            "total": len(data["images"]),
            "start": 0,
            "images": [],
            "plan": bool(plan(mission_id)),
        }
    start = max(0, int(start))
    page = data["images"][start : start + PAGE]
    out = []
    for image in page:
        path = folder(mission_id) / f"{image['id']}.{image['ext']}"
        try:
            mime, b64 = _for_claude(path)
        except Exception:  # noqa: BLE001 — a file that went missing or broke is named, not fatal
            out.append({"id": image["id"], "name": image["name"], "error": "could not be read"})
            continue
        out.append(
            {"id": image["id"], "name": image["name"], "w": image["w"], "h": image["h"], "mime": mime, "data": b64}
        )
    with _lock:
        fresh = load(mission_id)
        fresh["seen"] = sorted(set(fresh["seen"]) | {image["id"] for image in page})
        _save(mission_id, fresh)
    return {
        "connected": True,
        "total": len(data["images"]),
        "start": start,
        "images": out,
        "plan": bool(plan(mission_id)),
    }


def lead_note(mission_id: int) -> str:
    """The line a lead turn starts with while the connected node holds images Claude has not seen; "" otherwise."""
    data = load(mission_id)
    if not data["connected"] or not data["images"]:
        return ""
    new = unseen(data)
    if new == 0:
        return ""
    total = len(data["images"])
    return (
        f"[Design node] The owner connected {total} reference image{'s' if total != 1 else ''} to you"
        f" ({new} you have not seen yet). Call design_refs to look at them before you plan or hand out UI work; only you"
        " can see them, so write what the builders need into the design plan (design_plan_save) and their tickets.\n\n"
    )
