"""Read any page: plain request first, then a private headless render, then the Wayback copy, then a hosted reader.

Every step is checked for safety (no private addresses, redirects included), bounded in size and time, and honest about what
happened: the result says which strategy produced the text and why the others did not.
"""

import asyncio
import random
import re
import time
from dataclasses import dataclass, field
from urllib.parse import quote, urljoin, urlsplit

import httpx

from app.features.web import extract, render, safety
from app.foundation.config import settings

MAX_BYTES = 6_000_000
HOP_LIMIT = 6
CACHE_TTL = 900
UAS = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
)


def _headers() -> dict:
    return {
        "User-Agent": random.choice(UAS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
    }


@dataclass
class Page:
    url: str  # final address
    requested: str
    status: int = 0
    ok: bool = False
    title: str = ""
    byline: str = ""
    date: str = ""
    site: str = ""
    description: str = ""
    image: str = ""
    lang: str = ""
    text: str = ""
    kind: str = "html"  # html | pdf | json | text | feed | other
    strategy: str = ""  # direct | render | archive | reader
    links: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # what was tried, in order
    error: str = ""
    fetched_at: float = field(default_factory=time.time)


_cache: dict[tuple[str, bool], tuple[float, Page]] = {}
_gates: dict[str, asyncio.Semaphore] = {}


def _gate(host: str) -> asyncio.Semaphore:
    return _gates.setdefault(host, asyncio.Semaphore(3))  # be a polite guest: three requests at a time per site


@dataclass
class _Raw:
    status: int
    url: str
    content_type: str
    body: bytes
    charset: str | None


async def _direct(url: str, timeout: float = 20.0) -> _Raw:
    """One address, redirects followed by hand so every hop is vetted, with retries on throttling and server errors."""
    last: Exception | None = None
    for attempt in range(3):
        try:
            cur = url
            async with httpx.AsyncClient(
                follow_redirects=False, timeout=httpx.Timeout(timeout, connect=8.0), headers=_headers()
            ) as client:
                for _ in range(HOP_LIMIT):
                    cur = await safety.check(cur)
                    async with _gate(urlsplit(cur).hostname or ""), client.stream("GET", cur) as r:
                        if r.is_redirect and r.headers.get("location"):
                            cur = urljoin(cur, r.headers["location"])
                            continue
                        retry_after = r.headers.get("retry-after", "")
                        if r.status_code in (429, 502, 503, 504) and attempt < 2:
                            await asyncio.sleep(
                                min(float(retry_after) if retry_after.isdigit() else 0.8 * (attempt + 1) ** 2, 6.0)
                            )
                            break
                        chunks, size = [], 0
                        async for chunk in r.aiter_bytes():
                            chunks.append(chunk)
                            size += len(chunk)
                            if size > MAX_BYTES:
                                break
                        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                        return _Raw(r.status_code, str(r.url), ctype, b"".join(chunks)[:MAX_BYTES], r.charset_encoding)
                else:
                    raise httpx.TooManyRedirects("Too many redirects.")
        except safety.UnsafeURL:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last = exc
            await asyncio.sleep(0.6 * (attempt + 1))
    raise last or httpx.HTTPError("Could not reach the site.")


def _from_raw(raw: _Raw, want_links: bool) -> Page:
    pg = Page(url=raw.url, requested=raw.url, status=raw.status, strategy="direct")
    ctype, url = raw.content_type, raw.url
    if ctype == "application/pdf" or url.lower().split("?")[0].endswith(".pdf") or raw.body[:5] == b"%PDF-":
        info = extract.pdf(raw.body)
        pg.kind = "pdf"
    elif "html" in ctype or (not ctype and b"<html" in raw.body[:2000].lower()):
        info = extract.html_page(extract.decode(raw.body, raw.charset), url, want_links)
        pg.kind = "html"
    elif "json" in ctype:
        info = {"text": extract.json_text(extract.decode(raw.body, raw.charset)), "title": url.rsplit("/", 1)[-1]}
        pg.kind = "json"
    elif "xml" in ctype or "rss" in ctype or "atom" in ctype:
        info = extract.feed_text(extract.decode(raw.body, raw.charset))
        pg.kind = "feed"
    elif ctype.startswith("text/") or not ctype:
        info = {"text": extract.decode(raw.body, raw.charset)[:300_000], "title": url.rsplit("/", 1)[-1]}
        pg.kind = "text"
    else:
        pg.kind = "other"
        pg.error = f"This is a {ctype or 'binary'} file, not a readable page."
        return pg
    for k in ("title", "byline", "date", "site", "description", "image", "lang", "text", "links"):
        if k in info:
            setattr(pg, k, info[k])
    pg.ok = pg.status < 400 and bool(pg.text.strip())
    pg._shell = bool(info.get("js_shell"))  # type: ignore[attr-defined]
    return pg


def _worth_more(pg: Page) -> str:
    """Why this result should not be trusted yet ('' = it is fine)."""
    if pg.status >= 400 and not pg.text:
        return f"HTTP {pg.status}"
    if extract.looks_login_wall(pg.text, pg.title):
        return "a sign-in wall"
    if extract.looks_blocked(pg.status, pg.text, pg.title):
        return "a bot wall or error page"
    if pg.kind == "html" and (getattr(pg, "_shell", False) or len(pg.text.strip()) < 90):
        return "almost no text (the page probably needs JavaScript)"
    return ""


async def _render(url: str, want_links: bool) -> Page:
    final, html, status = await render.render(url)
    info = extract.html_page(html, final, want_links)
    pg = Page(url=final, requested=url, status=status, strategy="render", kind="html")
    for k in ("title", "byline", "date", "site", "description", "image", "lang", "text", "links"):
        setattr(pg, k, info[k])
    pg.ok = status < 400 and bool(pg.text.strip()) and not extract.looks_blocked(status, pg.text, pg.title)
    return pg


async def _archive(url: str, want_links: bool) -> Page:
    async with httpx.AsyncClient(timeout=15, headers=_headers()) as client:
        r = await client.get("https://archive.org/wayback/available", params={"url": url})
        snap = (r.json().get("archived_snapshots") or {}).get("closest") or {}
    if not snap.get("url"):
        raise httpx.HTTPError("No archived copy.")
    raw_url = re.sub(r"/web/(\d+)/", r"/web/\1id_/", snap["url"], count=1).replace("http://", "https://", 1)
    pg = _from_raw(await _direct(raw_url), want_links)
    pg.strategy, pg.requested, pg.url = "archive", url, url
    pg.notes.append(f"copy from the Wayback Machine, saved {snap.get('timestamp', '')[:8]}")
    return pg


async def _reader(url: str) -> Page:
    async with httpx.AsyncClient(
        timeout=35, headers={"Accept": "text/plain", "X-Return-Format": "markdown", "User-Agent": random.choice(UAS)}
    ) as client:
        r = await client.get("https://r.jina.ai/" + quote(url, safe=":/?&=%#"))
    body = r.text
    if r.status_code >= 400 or len(body.strip()) < 80:
        raise httpx.HTTPError(f"reader returned HTTP {r.status_code}")
    title = (re.search(r"^Title:\s*(.+)$", body, re.M) or [None, ""])[1].strip()
    published = (re.search(r"^Published Time:\s*(.+)$", body, re.M) or [None, ""])[1].strip()
    text = body.split("Markdown Content:", 1)[-1].strip()
    pg = Page(
        url=url,
        requested=url,
        status=r.status_code,
        ok=True,
        title=title,
        date=published,
        text=extract._clean(text),
        kind="html",
        strategy="reader",
    )
    pg.ok = not extract.looks_blocked(200, pg.text, pg.title)
    return pg


async def fetch(url: str, *, want_links: bool = False, use_cache: bool = True) -> Page:
    """The page's text and metadata, by the most private strategy that works. Never raises: failures come back in .error/.notes."""
    try:
        url = safety.normalize(url)
    except safety.UnsafeURL as exc:
        return Page(url=url, requested=url, error=str(exc), notes=["rejected: " + str(exc)])
    key = (safety.canonical(url), want_links)
    hit = _cache.get(key)
    if use_cache and hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]

    notes: list[str] = []
    best: Page | None = None

    async def attempt(name: str, coro) -> Page | None:
        nonlocal best
        try:
            pg = await asyncio.wait_for(coro, timeout=50)
        except safety.UnsafeURL as exc:
            notes.append(f"{name}: refused ({exc})")
            return None
        except Exception as exc:  # noqa: BLE001 - a strategy failing is information, not a crash
            notes.append(f"{name}: failed ({type(exc).__name__}: {str(exc)[:80]})")
            return None
        why = "" if pg.kind == "other" and pg.error else _worth_more(pg)
        if pg.error:
            notes.append(f"{name}: {pg.error}")
        elif why:
            notes.append(f"{name}: {why}")
        else:
            notes.append(f"{name}: ok")
        if not best or len(pg.text) > len(best.text):
            best = pg
        return None if why or pg.error else pg

    good = await attempt("direct", _wrap_direct(url, want_links))
    first = best
    terminal = bool(first and first.kind == "other" and first.error) or (
        notes and notes[-1].startswith("direct: refused")
    )
    if first and not good and not terminal and extract.looks_login_wall(first.text, first.title):
        first.error = "This page needs a sign-in. Open it in your browser (browser_open), where your accounts are signed in; no search or scraper can read it."
        terminal = True
    if not good and not terminal:
        gone = bool(first and first.status in (404, 410))
        if settings.web_render and not gone:
            good = await attempt("render", _render(url, want_links))
        if not good and settings.web_fallback_archive:
            good = await attempt("archive", _archive(url, want_links))
        if not good and settings.web_fallback_reader and not gone:
            good = await attempt("reader", _reader(url))

    pg = good or best or Page(url=url, requested=url)
    pg.notes = notes
    if not good:
        pg.ok = False
        pg.error = pg.error or ("Could not read this page: " + "; ".join(notes))
    pg.requested = url
    if pg.ok:
        _cache[key] = (time.time(), pg)
        if len(_cache) > 300:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:60]:
                _cache.pop(k, None)
    return pg


async def _wrap_direct(url: str, want_links: bool) -> Page:
    return _from_raw(await _direct(url), want_links)
