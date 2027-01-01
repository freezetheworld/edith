"""Collected items: what EDITH found on list pages, kept outside the chat history so a receipt can never lose it (docs/42).

Chat 98 (Facebook Marketplace, 18 Nov) is why: the listings were links, the receipt of every older page dropped its links,
and she went back to re-read the same results for 60 steps until the 100-step cap. Now every page result names the new
cards on it once ([i17] 8,500 EUR · Apartamento Alfama · Lisbon -> /marketplace/item/902.../), the card links leave the
element list, and `browser_items` gives the whole list back at any time. Detection is by shape, for any site (page_js).

One working set per chat, kept across turns and Continue (item numbers stay valid). After a restart it is rebuilt from
the chat's own stored results, which carry every [iN] line, so the numbers never change under her.
"""

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit

MAX_ITEMS = 1000  # per chat; past it the oldest are kept and new ones still listed on the page, just not collected
_LINE = re.compile(r"^\[i(\d+)\] (.*?)(?: -> (\S+))?$", re.MULTILINE)


@dataclass
class Item:
    n: int
    key: str
    text: str
    href: str = ""
    site: str = ""
    note: bool = False

    def line(self) -> str:
        return f"[i{self.n}] {self.text}" + (f" -> {self.href}" if self.href else "")


@dataclass
class _Set:
    by_key: dict[str, Item] = field(default_factory=dict)
    order: list[Item] = field(default_factory=list)


_sets: dict[int, _Set] = {}


def _seed(session: int) -> _Set:
    """The working set of a chat, rebuilt from its stored tool results the first time it is needed in this process."""
    s = _Set()
    try:
        from sqlmodel import Session, col, select

        from app.foundation.db import engine
        from app.foundation.models import AgentEvent

        with Session(engine) as db:
            rows = db.exec(
                select(AgentEvent)
                .where(AgentEvent.session_id == session, AgentEvent.type == "tool.result")
                .order_by(col(AgentEvent.id))
            ).all()
        for r in rows:
            data = r.data or {}
            if not str(data.get("name", "")).startswith("browser_"):
                continue
            for m in _LINE.finditer(str(data.get("text") or "")):
                n, text, href = int(m.group(1)), m.group(2), m.group(3) or ""
                key = href or f"text:{text[:80]}"
                if key not in s.by_key:
                    it = Item(n, key, text, href, note=not href and data.get("name") == "browser_note")
                    s.by_key[key] = it
                    s.order.append(it)
        s.order.sort(key=lambda it: it.n)
    except Exception:  # noqa: BLE001 — no database (tests) or an unreadable row: start empty, numbers start at 1
        pass
    return s


def _get(session: int) -> _Set:
    if session not in _sets:
        _sets[session] = _seed(session)
    return _sets[session]


def _next(s: _Set) -> int:
    return (s.order[-1].n if s.order else 0) + 1


def merge(session: int | None, site: str, found: list[dict]) -> tuple[list[Item], list[Item]]:
    """Add the cards of one snapshot. Returns (new ones, ones already collected), each in page order."""
    if session is None:
        return [], []
    s = _get(session)
    new, old = [], []
    for f in found:
        key = str(f.get("key") or "")
        text = " ".join(str(f.get("name") or "").split())
        if not key or not text:
            continue
        if key in s.by_key:
            old.append(s.by_key[key])
            continue
        if len(s.order) >= MAX_ITEMS:
            continue
        href = "" if key.startswith("text:") else key
        it = Item(_next(s), key, text, href, site)
        s.by_key[key] = it
        s.order.append(it)
        new.append(it)
    return new, old


def note(session: int, text: str) -> Item:
    s = _get(session)
    text = " ".join(text.split())[:400]
    key = f"text:note:{_next(s)}"
    it = Item(_next(s), key, text, note=True)
    s.by_key[key] = it
    s.order.append(it)
    return it


def listing(session: int, contains: str = "", limit: int = 0) -> list[Item]:
    out = list(_get(session).order)
    if contains:
        words = contains.lower().split()
        out = [it for it in out if all(w in it.text.lower() or w in it.href.lower() for w in words)]
    return out[-limit:] if limit else out


def count(session: int | None) -> int:
    return len(_get(session).order) if session is not None else 0


def ranges(ns: list[int]) -> str:
    """[1, 2, 3, 7, 9, 10] -> 'i1–i3, i7, i9–i10'."""
    out, ns = [], sorted(set(ns))
    i = 0
    while i < len(ns):
        j = i
        while j + 1 < len(ns) and ns[j + 1] == ns[j] + 1:
            j += 1
        out.append(f"i{ns[i]}" if i == j else f"i{ns[i]}–i{ns[j]}")
        i = j + 1
    return ", ".join(out)


TRACK = re.compile(
    r"^(utm_|ref$|ref_|refid$|referr|fbclid$|gclid$|dclid$|msclkid$|igshid$|mc_|__cft__|__tn__|trk|tracking|_encoding$|"
    r"si$|spm$|ved$|ei$|sca_|_hs|mkt_|ncid$|cmpid$|campaign)",
    re.I,
)
SORTING = re.compile(r"^(sort|sortby|order|orderby|exact|view|page|p|offset|start|radius|distance)$", re.I)


def page_key(url: str) -> str:
    """One page whatever its sorting and tracking: host + path + the query that picks content (a search's `query` stays).
    Chat 98 opened one search through 8 address variants (sortBy, exact, ...), 19 times for one of them."""
    try:
        u = urlsplit(url.strip())
    except ValueError:
        return url
    keep = [(k, v) for k, v in parse_qsl(u.query) if not TRACK.match(k) and not SORTING.match(k)]
    host = u.netloc.lower().removeprefix("www.").removeprefix("web.").removeprefix("m.")
    return f"{host}{u.path.rstrip('/') or '/'}" + (f"?{urlencode(sorted(keep))}" if keep else "")


def clear(session: int) -> None:
    _sets.pop(session, None)
