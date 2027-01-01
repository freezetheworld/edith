"""Match the owner's request to a saved vault skill (docs/35). Pure: reads the vault, no model, no database."""

import re

from app.features.vault import store

_WORD = re.compile(r"[a-z0-9]+")
# Common words that must not, on their own, make a skill look relevant.
_STOP = {
    "the", "a", "an", "to", "me", "my", "on", "in", "of", "and", "or", "for", "with", "please", "can", "could", "you",
    "your", "i", "do", "it", "that", "this", "send", "go", "open", "get", "make", "use", "want", "need", "about", "at",
    "is", "are", "be", "then", "now", "some", "something", "thing", "message", "text",
}


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall((text or "").lower()))


def _first_line(text: str) -> str:
    for line in text.splitlines():
        s = line.strip().lstrip("#").strip()
        if s and not s.startswith("<!--") and not s.startswith("---"):
            return s[:200]
    return ""


def summaries() -> list[tuple[str, str]]:
    """(name, one-line summary) for every vault skill. The name is what `use(name)` accepts."""
    out: list[tuple[str, str]] = []
    try:
        files = store.listing("skills")
    except Exception:  # noqa: BLE001 — a missing or unreadable vault is simply "no skills"
        return out
    for rel in files:
        if not rel.endswith(".md"):
            continue
        name = rel.split("/")[-1][:-3]
        try:
            summary = _first_line(store.read(rel))
        except Exception:  # noqa: BLE001
            continue
        if summary:
            out.append((name, summary))
    return out


def relevant(request: str, skills: list[tuple[str, str]] | None = None, limit: int = 3) -> list[tuple[str, str]]:
    """The skills whose name or summary the request clearly points at, best first. A match needs either the skill's
    own name in the request, or at least two meaningful shared words — so an unrelated request surfaces nothing."""
    skills = summaries() if skills is None else skills
    req = _tokens(request) - _STOP
    if not req:
        return []
    scored: list[tuple[int, str, str]] = []
    for name, summary in skills:
        name_toks = _tokens(name) - _STOP
        name_hit = bool(req & name_toks)
        overlap = (req & (_tokens(summary) - _STOP)) | (req & name_toks)
        if name_hit or len(overlap) >= 2:
            scored.append((len(overlap) + (3 if name_hit else 0), name, summary))
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [(name, summary) for _, name, summary in scored[:limit]]
