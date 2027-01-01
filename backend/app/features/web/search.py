"""Search many engines at once and merge the answers.

Each engine is a small async function returning ranked hits. They run in parallel with their own time limits; a slow or blocked
engine just drops out (and is rested for a while) instead of failing the search. The merged list uses reciprocal-rank fusion: a
page several engines agree on beats one that a single engine ranks first. Works with no keys; keys/URLs in settings add engines.
"""

import asyncio
import random
import re
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote_plus, urlencode, urlsplit

import httpx
from lxml import html as lhtml

from app.features.web import safety
from app.foundation.config import settings

RRF_K = 60
ENGINE_TIMEOUT = 9.0
RECENCY = {"day": "d", "week": "w", "month": "m", "year": "y"}
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


@dataclass
class Hit:
    title: str
    url: str
    snippet: str = ""
    engines: list[str] = field(default_factory=list)
    score: float = 0.0
    date: str = ""

    @property
    def domain(self) -> str:
        return safety.domain(self.url)


class EngineBlocked(Exception):
    pass


def _text(el) -> str:
    return re.sub(r"\s+", " ", el.text_content() if el is not None else "").strip()


def _headers() -> dict:
    return {
        "User-Agent": UA,
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    }


def _parse_ddg(html: str, n: int) -> list[tuple[str, str, str, str]]:
    doc = lhtml.fromstring(html)
    out = []
    seen: set[str] = set()
    for res in doc.xpath(
        '//div[contains(concat(" ", normalize-space(@class), " "), " result ") and not(contains(@class,"result--ad"))]'
    ):
        a = res.xpath('.//a[contains(@class,"result__a")]')
        if not a:
            continue
        href = a[0].get("href", "")
        if "uddg=" in href:
            href = parse_qs(urlsplit(href).query).get("uddg", [href])[0]
        if href.startswith("//"):
            href = "https:" + href
        if not href.startswith("http") or href in seen:
            continue
        seen.add(href)
        snip = res.xpath('.//*[contains(@class,"result__snippet")]')
        out.append((_text(a[0]), href, _text(snip[0]) if snip else "", ""))
        if len(out) >= n:
            break
    return out


async def duckduckgo(q: str, n: int, recency: str | None) -> list[tuple[str, str, str, str]]:
    """Plain HTTP: fast, but DuckDuckGo captchas scripted clients quickly. The browser version below is the main one."""
    data = {"q": q, "kl": "wt-wt"}
    if recency in RECENCY:
        data["df"] = RECENCY[recency]
    async with httpx.AsyncClient(timeout=ENGINE_TIMEOUT, headers=_headers(), follow_redirects=True) as c:
        r = await c.post("https://html.duckduckgo.com/html/", data=data)
    if r.status_code in (202, 403, 429) or "anomaly" in r.text[:4000].lower() or "unusual traffic" in r.text.lower():
        raise EngineBlocked(f"HTTP {r.status_code}, asked for a captcha")
    return _parse_ddg(r.text, n)


# ---- engines driven through the agent's real browser (hidden scratch tabs): real fingerprint, so no captcha walls ----

GOOGLE_JS = r"""() => {
  const out = [], seen = new Set();
  for (const h of document.querySelectorAll('a h3')) {
    const a = h.closest('a'); if (!a) continue;
    const href = a.href;
    if (!/^https?:/.test(href) || /google\.[a-z.]+\/(search|url\?)|\/aclk/.test(href) || seen.has(href)) continue;
    seen.add(href);
    const box = a.closest('div[data-hveid], div.g, div[jscontroller]') || a.parentElement.parentElement;
    const sn = box && box.querySelector('div[data-sncf], div.VwiC3b, span.aCOpRe, div[style*="line-clamp"]');
    let text = sn ? sn.innerText : '';
    if (!text && box) text = box.innerText.replace(h.innerText, '').slice(0, 260);
    out.push([h.innerText.trim(), href, (text || '').replace(/\s+/g, ' ').trim(), '']);
  }
  return out;
}"""

BRAVE_JS = r"""() => {
  const out = [], seen = new Set();
  for (const box of document.querySelectorAll('div.snippet[data-type="web"], #results .snippet')) {
    const a = box.querySelector('a[href^="http"]'); if (!a || seen.has(a.href)) continue;
    seen.add(a.href);
    const t = box.querySelector('.title, .snippet-title');
    const d = box.querySelector('.snippet-description, .content, .generic-snippet');
    out.push([(t || a).innerText.replace(/\s+/g, ' ').trim(), a.href, d ? d.innerText.replace(/\s+/g, ' ').trim() : '', '']);
  }
  return out;
}"""

CONSENT_JS = r"""() => {
  const words = /^(reject all|accept all|i agree|agree|accept|alles akzeptieren|tout accepter)$/i;
  const b = [...document.querySelectorAll('button, [role=button], input[type=submit]')].find(x => words.test((x.innerText || x.value || '').trim()));
  if (b) { b.click(); return true; } return false;
}"""


async def _via_browser(url: str, js: str, wait_for: str, label: str) -> list:
    from app.features.browser.engine import (
        browser,  # imported here: the plain-HTTP engines must work even if the browser layer does not
    )

    async with browser.scratch() as page:
        await page.goto(url, wait_until="domcontentloaded", timeout=15000)
        if "consent." in page.url:
            await page.evaluate(CONSENT_JS)
            await page.wait_for_load_state("domcontentloaded", timeout=8000)
        if "/sorry/" in page.url or "captcha" in (await page.title()).lower():
            raise EngineBlocked(f"{label} asked for a captcha")
        try:
            await page.wait_for_selector(wait_for, timeout=7000)
        except Exception:  # noqa: BLE001 - no results, or a layout change: extract whatever is there
            pass
        await page.wait_for_timeout(random.randint(150, 450))
        return await page.evaluate(js)


async def google_browser(q: str, n: int, recency: str | None) -> list[tuple[str, str, str, str]]:
    params = {
        "q": q,
        "hl": "en",
        "num": min(n, 20),
        "pws": 0,
        "udm": 14,
    }  # udm=14: the plain "Web" results, with direct links
    if recency in RECENCY:
        params["tbs"] = "qdr:" + RECENCY[recency]
    rows = await _via_browser("https://www.google.com/search?" + urlencode(params), GOOGLE_JS, "a h3", "Google")
    rows = rows[:n]
    # Google wraps every result in /goto?url=<token>, which is a plain 302 to the real page: resolve them all at once.
    sem = asyncio.Semaphore(8)

    async def real(c: httpx.AsyncClient, href: str) -> str:
        if "google." not in href or "/goto?" not in href:
            return href
        try:
            async with sem:
                r = await c.get(href)
            return r.headers.get("location", "") if r.status_code in (301, 302, 303, 307, 308) else ""
        except httpx.HTTPError:
            return ""

    async with httpx.AsyncClient(follow_redirects=False, timeout=6.0, headers={"User-Agent": UA}) as c:
        urls = await asyncio.gather(*(real(c, r[1]) for r in rows))
    return [(r[0], u, r[2], r[3]) for r, u in zip(rows, urls, strict=True) if u.startswith("http")]


async def brave_browser(q: str, n: int, recency: str | None) -> list[tuple[str, str, str, str]]:
    params = {"q": q, "source": "web"}
    if recency in RECENCY:
        params["tf"] = "p" + RECENCY[recency]
    rows = await _via_browser(
        "https://search.brave.com/search?" + urlencode(params), BRAVE_JS, "div.snippet", "Brave Search"
    )
    return [tuple(r) for r in rows[:n]]  # type: ignore[misc]


async def duckduckgo_browser(q: str, n: int, recency: str | None) -> list[tuple[str, str, str, str]]:
    from app.features.browser.engine import browser

    params = {"q": q, "kl": "wt-wt"}
    if recency in RECENCY:
        params["df"] = RECENCY[recency]
    async with browser.scratch() as page:
        await page.goto(
            "https://html.duckduckgo.com/html/?" + urlencode(params), wait_until="domcontentloaded", timeout=15000
        )
        html = await page.content()
    if "anomaly" in html[:4000].lower():
        raise EngineBlocked("DuckDuckGo asked for a captcha")
    return _parse_ddg(html, n)


async def wikipedia(q: str, n: int, recency: str | None) -> list[tuple[str, str, str, str]]:
    async with httpx.AsyncClient(timeout=ENGINE_TIMEOUT, headers=_headers()) as c:
        r = await c.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": q,
                "format": "json",
                "srlimit": min(n, 3),
                "utf8": 1,
            },
        )
    return [
        (
            h["title"] + " - Wikipedia",
            "https://en.wikipedia.org/wiki/" + quote_plus(h["title"].replace(" ", "_"), safe="_()"),
            re.sub(r"<[^>]+>", "", h.get("snippet", "")),
            "",
        )
        for h in r.json().get("query", {}).get("search", [])
    ]


async def brave_api(q: str, n: int, recency: str | None) -> list[tuple[str, str, str, str]]:
    params = {"q": q, "count": min(n, 20)}
    if recency in RECENCY:
        params["freshness"] = "p" + RECENCY[recency]
    async with httpx.AsyncClient(timeout=ENGINE_TIMEOUT) as c:
        r = await c.get(
            "https://api.search.brave.com/res/v1/web/search",
            params=params,
            headers={"X-Subscription-Token": settings.brave_search_api_key, "Accept": "application/json"},
        )
    if r.status_code in (401, 403, 429):
        raise EngineBlocked(f"HTTP {r.status_code}")
    return [
        (h.get("title", ""), h.get("url", ""), re.sub(r"<[^>]+>", "", h.get("description", "")), h.get("age", ""))
        for h in r.json().get("web", {}).get("results", [])
    ]


async def tavily(q: str, n: int, recency: str | None) -> list[tuple[str, str, str, str]]:
    body = {"query": q, "max_results": min(n, 20), "search_depth": "basic"}
    if recency in RECENCY:
        body["days"] = {"day": 1, "week": 7, "month": 30, "year": 365}[recency]
        body["topic"] = "news"
    async with httpx.AsyncClient(timeout=ENGINE_TIMEOUT) as c:
        r = await c.post(
            "https://api.tavily.com/search", json=body, headers={"Authorization": f"Bearer {settings.tavily_api_key}"}
        )
    if r.status_code in (401, 403, 429):
        raise EngineBlocked(f"HTTP {r.status_code}")
    return [
        (h.get("title", ""), h.get("url", ""), h.get("content", ""), h.get("published_date", "") or "")
        for h in r.json().get("results", [])
    ]


async def searxng(q: str, n: int, recency: str | None) -> list[tuple[str, str, str, str]]:
    params = {"q": q, "format": "json"}
    if recency in RECENCY:
        params["time_range"] = recency
    async with httpx.AsyncClient(timeout=ENGINE_TIMEOUT) as c:
        r = await c.get(
            settings.searxng_url.rstrip("/") + "/search", params=params
        )  # your own instance: deliberately allowed to be local
    return [
        (h.get("title", ""), h.get("url", ""), h.get("content", ""), h.get("publishedDate", "") or "")
        for h in r.json().get("results", [])[:n]
    ]


# (name, function, weight, time limit in seconds, enabled?). Weights nudge the merge toward engines whose ranking is better.
# The browser engines get longer: the first one may have to start the browser.
ENGINES = (
    ("google", google_browser, 1.4, 18.0, lambda: True),
    ("brave-api", brave_api, 1.3, ENGINE_TIMEOUT, lambda: bool(settings.brave_search_api_key)),
    ("tavily", tavily, 1.2, ENGINE_TIMEOUT, lambda: bool(settings.tavily_api_key)),
    ("brave", brave_browser, 1.15, 18.0, lambda: True),
    ("searxng", searxng, 1.1, ENGINE_TIMEOUT, lambda: bool(settings.searxng_url)),
    ("duckduckgo", duckduckgo_browser, 1.0, 18.0, lambda: True),
    ("duckduckgo-http", duckduckgo, 0.9, ENGINE_TIMEOUT, lambda: True),
    ("wikipedia", wikipedia, 0.7, ENGINE_TIMEOUT, lambda: True),
)
_rest: dict[str, float] = {}  # engine -> time it may be tried again
_strikes: dict[str, int] = {}


def available() -> list[str]:
    return [name for name, _, _, _, on in ENGINES if on()]


async def _run(name, fn, limit, q, n, recency) -> tuple[str, list | None, str]:
    if _rest.get(name, 0) > time.time():
        return name, None, "resting after a recent failure"
    try:
        hits = await asyncio.wait_for(fn(q, n, recency), timeout=limit)
        _strikes[name] = 0
        return name, hits, "ok"
    except EngineBlocked as exc:
        _strikes[name] = _strikes.get(name, 0) + 1
        _rest[name] = time.time() + min(120 * _strikes[name], 900)
        return name, None, f"blocked ({exc})"
    except Exception as exc:  # noqa: BLE001 - one engine down must not sink the search
        _strikes[name] = _strikes.get(name, 0) + 1
        _rest[name] = time.time() + min(30 * _strikes[name], 300)
        return name, None, f"failed ({type(exc).__name__})"


async def search(
    query: str, count: int = 8, recency: str | None = None, site: str | None = None
) -> tuple[list[Hit], dict[str, str]]:
    """Merged, de-duplicated results plus a status line per engine. Never raises."""
    q = query.strip()
    if site:
        q = f"site:{site.strip()} {q}"
    count = max(1, min(count, 20))
    per_engine = min(count + 6, 20)
    # Wikipedia's search has no site: operator, so it would only add noise to a site-restricted query.
    jobs = [
        _run(name, fn, limit, q, per_engine, recency)
        for name, fn, _, limit, on in ENGINES
        if on() and not (site and name == "wikipedia" and "wikipedia" not in site)
    ]
    results = await asyncio.gather(*jobs)
    weights = {name: w for name, _, w, _, _ in ENGINES}
    status = {name: state for name, _, state in results}
    merged: dict[str, Hit] = {}
    for name, hits, _ in results:
        for rank, (title, url, snippet, date) in enumerate(hits or []):
            try:
                url = safety.normalize(url)
            except safety.UnsafeURL:
                continue
            key = safety.canonical(url)
            h = merged.get(key)
            if not h:
                h = merged[key] = Hit(
                    title=title.strip() or safety.domain(url), url=url, snippet=snippet.strip(), date=date
                )
            h.engines.append(name)
            h.score += weights[name] / (RRF_K + rank + 1)
            if len(snippet) > len(h.snippet):
                h.snippet = snippet.strip()
            if not h.date and date:
                h.date = date
    ranked = sorted(merged.values(), key=lambda h: (-h.score, -len(h.engines)))
    # Don't let one site fill the page: at most 2 results per domain, in order, then top up if there is room.
    out, per_domain, spill = [], {}, []
    for h in ranked:
        per_domain[h.domain] = per_domain.get(h.domain, 0) + 1
        (out if per_domain[h.domain] <= 2 else spill).append(h)
    out = (out + spill)[:count]
    return out, status


def jitter() -> float:
    return random.uniform(0.05, 0.25)
