"""Panels the agent publishes itself, with no code and one approved call: markdown (a note, read live from the
vault), a table of rows, an embedded page from a short allowlist, or an HTML artifact rendered sandboxed.

They are stored as JSON under vault/panels/ and loaded into PANELS at startup, so they survive restarts and can be
taken away again with panel_remove. Owned by the `panels` plugin; the ids are p-<slug>.
"""

import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from app.agent.registry import tool
from app.agent.types import ACT, ToolContext, ToolResult
from app.features.panels.registry import PANELS, Panel
from app.features.vault import store as vault

KINDS = ("markdown", "table", "iframe", "artifact")
IFRAME_HOSTS = ("youtube-nocookie.com", "docs.google.com", "maps.google.com", "wikipedia.org", "github.com")
FOLDER = "panels"
PREFIX = "p-"
ORDER = 80  # the built-ins end at 70; custom panels sit before the browser, which is always last
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")


def root() -> Path:
    d = vault.root() / FOLDER
    d.mkdir(exist_ok=True)
    return d


def panel_id(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", str(raw).strip().lower()).strip("-")[:32]
    return slug if slug.startswith(PREFIX) else PREFIX + slug


def _check(kind: str, content: str) -> str:
    """Why this content will not do, or ""."""
    if not content.strip():
        return "The content is empty."
    if kind == "markdown" and content.startswith("vault:"):
        try:
            vault.read(content.removeprefix("vault:"))
        except ValueError as exc:
            return str(exc)
    if kind == "table":
        try:
            rows = json.loads(content)
        except ValueError:
            rows = None
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            return "A table's content must be a JSON list of row objects."
    if kind == "iframe":
        url = urlparse(content)
        if url.scheme != "https" or not any(url.netloc == h or url.netloc.endswith(f".{h}") for h in IFRAME_HOSTS):
            return "An embedded page must be an https URL on " + ", ".join(IFRAME_HOSTS) + "."
    return ""


def _spec(pid: str, kind: str, title: str, summary: str, content: str) -> dict:
    return {
        "id": pid,
        "kind": kind,
        "title": title,
        "summary": summary,
        "content": content,
        "order": ORDER,
        "icon": "panel",
        "wide": False,
        "auto_open_on": ["panel_publish"],
        "source": "panels",
        "at": time.time(),
    }


def _add(spec: dict) -> None:
    PANELS[spec["id"]] = Panel(
        spec["title"], spec["summary"], spec["order"], spec["icon"], spec["kind"], spec["wide"],
        tuple(spec["auto_open_on"]), spec["source"],
    )


def load() -> None:
    """Put every stored panel back into the registry at startup."""
    for path in sorted(root().glob(f"{PREFIX}*.json")):
        try:
            spec = json.loads(path.read_text())
        except ValueError:
            continue
        if spec.get("kind") in KINDS:
            _add(spec)


def stored(pid: str) -> dict | None:
    path = root() / f"{pid}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except ValueError:
        return None


@tool(
    "panel_publish",
    "Publish a panel beside the chat for the person, with no code: markdown (or vault:<path> to show one of your notes live), "
    "a table (a JSON list of row objects), an embedded page (an https URL on youtube-nocookie.com, docs.google.com, "
    "maps.google.com, wikipedia.org or github.com; nowhere else) or an artifact (HTML, rendered sandboxed). "
    "Give it a short id (the panel is p-<id>); it opens by itself and stays until removed with panel_remove.",
    {
        "type": "object",
        "properties": {
            "id": {"type": "string", "description": "Short slug; the panel's id becomes p-<id>."},
            "kind": {"type": "string", "enum": list(KINDS)},
            "title": {"type": "string", "description": "The heading on the panel."},
            "summary": {"type": "string", "description": "One line saying what it shows."},
            "content": {"type": "string", "description": "markdown or vault:<path> | JSON rows | an https URL | HTML"},
        },
        "required": ["id", "kind", "title", "summary", "content"],
    },
    risk=ACT,
)
async def panel_publish(args: dict, ctx: ToolContext) -> ToolResult:
    pid = panel_id(str(args.get("id", "")))
    kind = str(args.get("kind", ""))
    title = " ".join(str(args.get("title", "")).split())[:60]
    summary = " ".join(str(args.get("summary", "")).split())[:120]
    content = str(args.get("content", ""))
    if not SLUG.fullmatch(pid.removeprefix(PREFIX)):
        return ToolResult(text="Panel ids are lowercase letters, digits and dashes.", ok=False)
    if kind not in KINDS:
        return ToolResult(text=f"The kind must be one of: {', '.join(KINDS)}.", ok=False)
    if not title or not summary:
        return ToolResult(text="Give the panel a title and a one-line summary.", ok=False)
    if why := _check(kind, content):
        return ToolResult(text=why, ok=False)
    spec = _spec(pid, kind, title, summary, content)
    (root() / f"{pid}.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1))
    _add(spec)
    return ToolResult(
        text=f"Published panel {pid} ({kind}). It opens beside the chat and stays until removed.",
        summary=f"Published panel {title}",
    )


@tool(
    "panel_remove",
    "Remove a panel published with panel_publish, by its id.",
    {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    risk=ACT,
)
async def panel_remove(args: dict, ctx: ToolContext) -> ToolResult:
    pid = panel_id(str(args.get("id", "")))
    path = root() / f"{pid}.json"
    if not path.is_file():
        return ToolResult(text=f"{pid} is not a published panel.", ok=False)
    path.unlink()
    PANELS.pop(pid, None)
    return ToolResult(text=f"Removed panel {pid}.", summary=f"Removed panel {pid}")
