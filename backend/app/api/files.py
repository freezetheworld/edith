"""Files the agent mentions or writes, shown in the chat: a card with a title and a preview, and a viewer for the whole file.

A path is looked up in the vault first (notes/people/x.md) and then in the code workspace (Settings → Agent workspace), with
the same protections the agent's own tools have: nothing outside those folders, no secrets folders or .env files, text only,
1 MB at most.
"""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.features.code import codekit
from app.features.vault import store as vault

router = APIRouter(prefix="/files", tags=["files"])

MAX_BYTES = 1_000_000
MAX_PATHS = 12
# extension -> (how the viewer shows it, language label)
KINDS = {
    ".md": ("markdown", "markdown"),
    ".markdown": ("markdown", "markdown"),
    ".txt": ("text", "text"),
    ".log": ("text", "text"),
    ".csv": ("text", "csv"),
    ".json": ("json", "json"),
    ".yaml": ("code", "yaml"),
    ".yml": ("code", "yaml"),
    ".toml": ("code", "toml"),
    ".py": ("code", "python"),
    ".js": ("code", "javascript"),
    ".mjs": ("code", "javascript"),
    ".ts": ("code", "typescript"),
    ".tsx": ("code", "tsx"),
    ".jsx": ("code", "jsx"),
    ".css": ("code", "css"),
    ".html": ("code", "html"),
    ".sh": ("code", "bash"),
    ".sql": ("code", "sql"),
}


class Paths(BaseModel):
    paths: list[str]


def locate(path: str) -> tuple[Path, str]:
    """Where a path is: (file, "vault" | "workspace"). Raises ValueError when it is outside both, protected, or not a text type."""
    raw = path.strip()
    if not raw or "\0" in raw or Path(raw).suffix.lower() not in KINDS:
        raise ValueError("Not a text file type that can be shown.")
    if not raw.startswith(("/", "~")):
        try:
            target = vault.resolve(raw)
            if target.is_file():
                return target, "vault"
        except ValueError:
            pass
    try:
        target = codekit.guard(raw)
    except codekit.CodeError as exc:
        raise ValueError(str(exc)) from exc
    if not target.is_file():
        raise ValueError("No such file.")
    return target, "workspace"


def read(target: Path) -> str:
    if target.stat().st_size > MAX_BYTES:
        raise ValueError("That file is larger than 1 MB.")
    raw = target.read_bytes()
    if b"\0" in raw[:8192]:
        raise ValueError("That looks like a binary file.")
    return raw.decode("utf-8", errors="replace")


def _strip_front_matter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            return text[end + 4 :].lstrip("\n")
    return text


def title_of(target: Path, text: str, kind: str) -> str:
    if kind == "markdown":
        body = _strip_front_matter(text)
        for line in body.splitlines():
            if line.startswith("# "):
                return line[2:].strip()[:100]
        for line in body.splitlines():
            if line.strip():
                return re.sub(r"^[#>*\-\s]+", "", line).strip()[:100] or target.name
    return target.name


def _plain(line: str) -> str:
    """One line of markdown as plain words: no list or heading marks, no **bold**, `code` or [links](url)."""
    line = re.sub(r"^[#>*\-\s`|]+", "", line)
    line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)
    return re.sub(r"[*_`]+", "", line).strip()


def preview_of(text: str, kind: str) -> str:
    """A few lines that say what is in the file."""
    if kind == "json":
        try:
            data = json.loads(text)
        except ValueError:
            return " ".join(text.split())[:240]
        if isinstance(data, dict):
            keys = list(data)
            return (
                f"{len(keys)} key{'s' if len(keys) != 1 else ''}: "
                + ", ".join(str(k) for k in keys[:8])
                + ("…" if len(keys) > 8 else "")
            )
        if isinstance(data, list):
            return f"{len(data)} item{'s' if len(data) != 1 else ''}"
        return str(data)[:240]
    body = _strip_front_matter(text) if kind == "markdown" else text
    lines = []
    for line in body.splitlines():
        clean = _plain(line) if kind == "markdown" else line.strip()
        if clean and not (kind == "markdown" and not lines and line.startswith("# ")):
            lines.append(clean)
        if len(lines) == 3:
            break
    return " ".join(lines)[:280]


def meta(path: str) -> dict:
    target, where = locate(path)
    text = read(target)
    kind, lang = KINDS[target.suffix.lower()]
    stat = target.stat()
    return {
        "path": path.strip(),
        "where": where,
        "kind": kind,
        "lang": lang,
        "name": target.name,
        "title": title_of(target, text, kind),
        "preview": preview_of(text, kind),
        "bytes": stat.st_size,
        "lines": text.count("\n") + (0 if text.endswith("\n") or not text else 1),
        "modified": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
        "_text": text,
    }


@router.post("/preview")
def preview(body: Paths) -> dict:
    """Cards for the paths that really are files we can show; the rest are simply left out (a path in a sentence is not always a file)."""
    out, seen = [], set()
    for path in body.paths[:MAX_PATHS]:
        if path in seen:
            continue
        seen.add(path)
        try:
            m = meta(path)
        except (ValueError, OSError):
            continue
        m.pop("_text")
        out.append(m)
    return {"data": out}


@router.get("/content")
def content(path: str) -> dict:
    try:
        m = meta(path)
    except (ValueError, OSError) as exc:
        raise HTTPException(404, str(exc) or "No such file.") from exc
    m["text"] = m.pop("_text")
    return {"data": m}
