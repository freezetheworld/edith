"""Pick the parts of a long page that answer a question, instead of just the first N characters."""

import math
import re
from collections import Counter

STOP = set(
    "a an the and or of to in on for with is are was were be by as at it this that from how what when why who which do does can i you we".split()
)


def _terms(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9'\-]+", text.lower()) if w not in STOP and len(w) > 1]


def window(text: str, start: int, size: int) -> tuple[str, int | None]:
    """size characters from `start`, cut at a paragraph edge. Returns the text and where the next window starts (None = the end)."""
    chunk = text[start : start + size]
    if start + size >= len(text):
        return chunk, None
    cut = chunk.rfind("\n\n")
    if cut > size * 0.6:
        chunk = chunk[:cut]
    return chunk, start + len(chunk)


def best_parts(text: str, query: str, size: int) -> str:
    """The lead of the page plus its most relevant paragraphs for `query` (BM25-style), in their original order, with gaps marked."""
    if len(text) <= size:
        return text
    paras = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    q = set(_terms(query))
    if not q or len(paras) < 4:
        return window(text, 0, size)[0]
    docs = [Counter(_terms(p)) for p in paras]
    n = len(docs)
    avg = sum(sum(d.values()) for d in docs) / n or 1
    df = Counter(t for d in docs for t in set(d) if t in q)
    scores = []
    for i, d in enumerate(docs):
        length = sum(d.values()) or 1
        s = 0.0
        for t in q:
            f = d.get(t, 0)
            if f:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * (f * 2.2) / (f + 1.2 * (0.25 + 0.75 * length / avg))
        scores.append(s * (1.15 if paras[i].lstrip().startswith("#") else 1.0))
    keep: set[int] = set()
    used = 0
    lead = 0
    while lead < len(paras) and used < size * 0.25:  # always keep the opening: it usually says what the page is
        keep.add(lead)
        used += len(paras[lead])
        lead += 1
    for i in sorted(range(n), key=lambda i: -scores[i]):
        if scores[i] <= 0 or used + len(paras[i]) > size:
            continue
        keep.add(i)
        used += len(paras[i])
    out, last = [], -1
    for i in sorted(keep):
        if i != last + 1 and out:
            out.append("[…]")
        out.append(paras[i])
        last = i
    return "\n\n".join(out)
