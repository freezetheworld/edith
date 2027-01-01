"""Markdown → WhatsApp text (docs/53 §4.2 outbound).

WhatsApp's formatting is a subset of markdown: `*bold*`, `_italic_`, `~strikethrough~`, `` `code` `` and ```code blocks```,
but not `**bold**` and not tables. So we translate the common markdown EDITH emits: bold/italics/strikethrough become
WhatsApp's markers, links become "text (url)", code fences are kept, and a table becomes a monospace-aligned one when it
is narrow, otherwise a "table: open in Sanctuary" pointer. Long replies split at paragraph breaks.
"""

import re

LIMIT = 4_000
MAX_PARTS = 3


def plain(text: str, limit: int = 180) -> str:
    """Markdown flattened to one readable line (the "Stopped: …" reply, and any single-line fallback)."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`#>|~]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _links(text: str) -> str:
    return re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)


def _inline(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    text = re.sub(r"~~(.+?)~~", r"~\1~", text)
    return text


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _render_table(block: list[str]) -> str:
    """A markdown table block (lines that start with `|`) as aligned monospace, or a pointer when it is too wide."""
    rows = [_cells(line) for line in block if line.strip().startswith("|")]
    rows = [r for r in rows if r and not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]  # drop the |---| separator
    if not rows:
        return ""
    cols = max(len(r) for r in rows)
    width = cols * 6 + cols  # a rough "narrow" test: keep a monospace table that fits a phone
    if cols > 5 or width > 60:
        return "table: open in Sanctuary"
    widths = [max(len(r[i]) if i < len(r) else 0 for r in rows) for i in range(cols)]
    out = []
    for r in rows:
        padded = [r[i].ljust(widths[i]) if i < len(r) else " " * widths[i] for i in range(cols)]
        out.append(" ".join(padded).rstrip())
    return "\n".join(out)


def _tables(text: str) -> str:
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("|"):
            block = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                block.append(lines[i])
                i += 1
            out.append(_render_table(block))
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out)


def split(text: str) -> list[str]:
    """One reply into at most MAX_PARTS parts of at most LIMIT characters, cut at paragraph breaks. When something
    could not fit, the last part ends with "… rest in Sanctuary"."""
    text = text.strip()
    if len(text) <= LIMIT:
        return [text] if text else []
    paragraphs = re.split(r"\n\s*\n", text)
    parts: list[str] = []
    current = ""
    truncated = False
    for para in paragraphs:
        while para:
            candidate = (current + "\n\n" if current else "") + para
            if len(candidate) <= LIMIT:
                current = candidate
                break
            if len(parts) == MAX_PARTS - 1:
                truncated = True
                para = ""
                break
            if current:
                parts.append(current)
                current = ""
            else:
                # A single paragraph longer than LIMIT: cut it hard, then keep the rest for the next part.
                parts.append(para[:LIMIT])
                para = para[LIMIT:]
        if len(parts) == MAX_PARTS:
            truncated = True
            break
    if current:
        parts.append(current)
    parts = parts[:MAX_PARTS]
    if truncated and parts:
        parts[-1] = parts[-1].rstrip() + "\n\n… rest in Sanctuary"
    return parts


def for_whatsapp(text: str) -> list[str]:
    """The full pipeline: tables, links, inline markers, then split into sendable parts."""
    return split(_inline(_links(_tables(text))))
