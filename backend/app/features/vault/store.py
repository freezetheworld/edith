"""The vault: plain markdown files that are the agent's long-term memory and identity. Sandboxed to one directory."""

import subprocess
from pathlib import Path

from app.foundation.config import settings

CHARTER = "CHARTER.md"
ALLOWED = {".md", ".txt"}
MAX_BYTES = 200_000

DEFAULT_CHARTER = """# Charter

This is the agent's standing instructions. It is read at the start of every conversation. The owner edits it; the agent
proposes changes but never rewrites it without approval.

## Who this agent serves
Its owner. Write here who that is, what they do, what matters to them, and how they like to work.

## Purpose
Be a capable, honest, long-lived assistant: research, browse, write, organise, remember, and get things done.

## Principles
- Tell the truth, including when the answer is "I don't know" or "that didn't work".
- Ask before anything that affects other people, spends money, or can't be undone.
- Prefer small reversible steps. Say what you are about to do and then do it.
- Write down what is worth keeping (memory for facts, the vault for notes and playbooks) so nothing is lost.
- Keep the vault tidy: one topic per file, plain markdown, clear names.

## Succession
This agent is meant to outlive any single session and to be passed on within the family. Whoever inherits it should read
this charter, the notes in `notes/` and the playbooks in `skills/` first, then update the section above about who it
serves. Memory entries about the previous owner stay unless the new owner removes them.
"""


def _git(*args: str, check: bool = True) -> str:
    """Every change to the vault is a commit, so nothing the agent (or you) writes is ever lost."""
    cmd = ["git", "-c", "user.name=Sanctuary", "-c", "user.email=sanctuary@localhost", *args]
    try:
        out = subprocess.run(cmd, cwd=Path(settings.vault_dir), capture_output=True, text=True, timeout=20, check=check)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout


def _commit(message: str) -> None:
    _git("add", "-A", check=False)
    if _git("status", "--porcelain", check=False).strip():
        _git("commit", "-q", "-m", message, check=False)


def root() -> Path:
    path = Path(settings.vault_dir)
    path.mkdir(parents=True, exist_ok=True)
    (path / "notes").mkdir(exist_ok=True)
    (path / "skills").mkdir(exist_ok=True)
    charter = path / CHARTER
    if not charter.exists():
        charter.write_text(DEFAULT_CHARTER)
    if not (path / ".git").exists():
        _git("init", "-q", check=False)
        _commit("Create the vault")
    return path


def resolve(relative: str) -> Path:
    """A path inside the vault, or ValueError. No escaping with .. or absolute paths; only text files."""
    base = root().resolve()
    target = (base / relative.strip().lstrip("/")).resolve()
    if base != target and base not in target.parents:
        raise ValueError("That path is outside the vault.")
    if target.suffix.lower() not in ALLOWED:
        raise ValueError("Only .md and .txt files are allowed in the vault.")
    return target


def listing(sub: str = "") -> list[str]:
    base = root().resolve()
    start = (base / sub.strip().lstrip("/")).resolve()
    if base != start and base not in start.parents:
        raise ValueError("That path is outside the vault.")
    return sorted(
        str(p.relative_to(base))
        for p in start.rglob("*")
        if p.is_file() and p.suffix.lower() in ALLOWED and ".git" not in p.relative_to(base).parts
    )


def read(relative: str) -> str:
    target = resolve(relative)
    if not target.exists():
        raise ValueError(f"{relative} does not exist.")
    return target.read_text()[:MAX_BYTES]


def write(relative: str, content: str, append: bool = False) -> None:
    target = resolve(relative)
    if len(content.encode()) > MAX_BYTES:
        raise ValueError("That file is too large.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if append and target.exists():
        content = target.read_text().rstrip("\n") + "\n\n" + content
    target.write_text(content)
    _commit(f"Update {relative}")


def delete(relative: str) -> None:
    target = resolve(relative)
    if target.name == CHARTER:
        raise ValueError("The charter can't be deleted.")
    if not target.exists():
        raise ValueError(f"{relative} does not exist.")
    target.unlink()
    _commit(f"Delete {relative}")


def history(relative: str, limit: int = 30) -> list[dict]:
    target = resolve(relative)
    rel = str(target.relative_to(root().resolve()))
    out = _git("log", f"-{limit}", "--format=%H|%aI|%s", "--", rel, check=False)
    return [
        dict(zip(("rev", "date", "message"), line.split("|", 2), strict=True))
        for line in out.splitlines()
        if line.count("|") >= 2
    ]


def version(relative: str, rev: str) -> str:
    target = resolve(relative)
    if not rev.isalnum():
        raise ValueError("Bad revision.")
    return _git("show", f"{rev}:{target.relative_to(root().resolve())}", check=False)[:MAX_BYTES]


def charter() -> str:
    return (root() / CHARTER).read_text()
