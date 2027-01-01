"""Web research: web_search (many engines at once, optionally reading the best hits) and web_fetch (any page, robustly).

Every page and result becomes a numbered source for the chat, announced to the dashboard the moment it is found (so the Sources
panel fills in live) and stored with the step so it survives a reload. The agent cites them as [n].
"""

import asyncio
import time

from app.agent.registry import tool
from app.agent.types import ToolContext, ToolResult
from app.features.web import fetcher, focus, safety, search, sources

RECENCY = ("day", "week", "month", "year")


def _clamp(value, low: int, high: int, default: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def _apply(item: dict, pg: fetcher.Page) -> None:
    """Fold what reading a page revealed into its source entry."""
    item["kind"] = "page"
    item["status"] = "read" if pg.ok else "failed"
    item["via"] = pg.strategy or item.get("via", "")
    if pg.title:
        item["title"] = pg.title
    item["chars"] = len(pg.text)
    for key in ("byline", "date", "site", "image"):
        if getattr(pg, key):
            item[key] = getattr(pg, key)
    if pg.url and pg.url != item["url"]:
        item["final_url"] = pg.url
    if not pg.ok:
        item["error"] = (pg.error or "Could not read it.")[:200]


@tool(
    "web_search",
    "Search the web with several engines at once (Google, Brave Search, DuckDuckGo and more, merged). Returns numbered results "
    "with snippets. Set read=2..5 to also read the best results in the same call. Use this first for facts, news, docs, prices and "
    "anything you are not sure of; then cite sources as [n].",
    {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to search for. Specific beats long. Operators like quotes and -word work.",
            },
            "count": {"type": "integer", "description": "Results wanted, 1-15 (default 8)."},
            "recency": {
                "type": "string",
                "enum": list(RECENCY),
                "description": "Only results from the last day/week/month/year.",
            },
            "site": {"type": "string", "description": "Restrict to one site, e.g. github.com."},
            "read": {
                "type": "integer",
                "description": "Also fetch and excerpt the top N results (0-5, default 0). Saves a round trip.",
            },
        },
        "required": ["query"],
    },
)
async def web_search(args: dict, ctx: ToolContext) -> ToolResult:
    query = str(args.get("query", "")).strip()
    if not query:
        return ToolResult(text="Give a search query.", ok=False, summary="No query")
    count, read = _clamp(args.get("count"), 1, 15, 8), _clamp(args.get("read"), 0, 5, 0)
    recency = args.get("recency") if args.get("recency") in RECENCY else None
    site = str(args.get("site") or "").strip() or None
    started = time.monotonic()
    ctx.web(phase="search", query=query)
    hits, status = await search.search(query, count, recency, site)
    problems = "; ".join(f"{k}: {v}" for k, v in status.items() if v != "ok")
    if not hits:
        ctx.web(phase="done")
        return ToolResult(
            text=f"No results for {query!r}{' (last ' + recency + ')' if recency else ''}. Engines: {problems or 'all answered but found nothing'}. "
            "Try different words, drop the filters, or open the search page in the browser.",
            ok=False,
            summary=f'No results for "{query[:50]}"',
        )
    items = sources.assign(
        ctx.session.id,
        [
            {
                "url": h.url,
                "title": h.title,
                "snippet": h.snippet,
                "kind": "result",
                "status": "found",
                "engines": sorted(set(h.engines)),
                "date": h.date,
            }
            for h in hits
        ],
    )
    ctx.web(phase="sources", query=query, sources=items)

    excerpts: dict[int, str] = {}
    if read:
        targets = items[:read]
        for t in targets:
            t["status"] = "reading"
        ctx.web(phase="sources", query=query, sources=targets)
        gate = asyncio.Semaphore(3)

        async def one(item: dict) -> None:
            async with gate:
                pg = await fetcher.fetch(item["url"])
            _apply(item, pg)
            ctx.web(phase="sources", query=query, sources=[item])
            if pg.ok:
                excerpts[item["n"]] = focus.best_parts(pg.text, query, 1600)

        await asyncio.gather(*(one(i) for i in targets))
    ctx.web(phase="done")

    engines = sorted({e for h in hits for e in h.engines})
    lines = [
        f'Search "{query}"'
        + (f" (last {recency})" if recency else "")
        + (f" on {site}" if site else "")
        + f": {len(hits)} results from {', '.join(engines)} in {time.monotonic() - started:.1f}s."
    ]
    if problems:
        lines.append(f"(engines with trouble: {problems})")
    for it in items:
        lines.append(f"\n[{it['n']}] {it['title']} - {it['domain']}" + (f" - {it['date']}" if it.get("date") else ""))
        if it.get("snippet"):
            lines.append(f"    {it['snippet'][:300]}")
    if excerpts:
        lines.append("\nWhat the top pages say:")
        for n, text in excerpts.items():
            lines.append(f"\n[{n}] {text}")
    failed = [it for it in items if it.get("status") == "failed"]
    if failed:
        lines.append("\nCould not read: " + "; ".join(f"[{f['n']}] {f.get('error', '')[:80]}" for f in failed))
    lines.append("\nCite with [n]. For a full page use web_fetch(url, query=...).")
    done = sum(1 for it in items if it.get("status") == "read")
    return ToolResult(
        text="\n".join(lines),
        summary=f'Searched "{query[:48]}" · {len(hits)} results' + (f", read {done}" if read else ""),
        sources=items,
    )


@tool(
    "web_fetch",
    "Read one web page, PDF, JSON or RSS feed and return its text as markdown (no login, no clicking). Falls back through a real "
    "browser render and archive copies when a site blocks plain requests. Give `query` to get the parts that answer it from a long "
    "page, or `start` to read on. A sign-in wall is reported as such: open pages that need an account with browser_open.",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "query": {
                "type": "string",
                "description": "What you are looking for in the page; returns the most relevant parts.",
            },
            "max_chars": {"type": "integer", "description": "How much text to return, 1000-30000 (default 9000)."},
            "start": {
                "type": "integer",
                "description": "Character offset to continue a long page from (the previous result says where).",
            },
            "links": {"type": "boolean", "description": "Also list the page's outgoing links."},
        },
        "required": ["url"],
    },
)
async def web_fetch(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        url = safety.normalize(str(args.get("url", "")))
    except safety.UnsafeURL as exc:
        return ToolResult(text=str(exc), ok=False, summary="Can't read that address")
    query = str(args.get("query") or "").strip()
    size, start = _clamp(args.get("max_chars"), 1000, 30000, 9000), _clamp(args.get("start"), 0, 10_000_000, 0)
    item = sources.assign(
        ctx.session.id, [{"url": url, "title": safety.domain(url), "snippet": "", "kind": "page", "status": "reading"}]
    )[0]
    ctx.web(phase="reading", query=safety.domain(url))
    ctx.web(phase="sources", sources=[item])
    started = time.monotonic()
    pg = await fetcher.fetch(url, want_links=bool(args.get("links")))
    _apply(item, pg)
    ctx.web(phase="sources", sources=[item])
    ctx.web(phase="done")
    if not pg.ok:
        tried = " | ".join(pg.notes)
        return ToolResult(
            text=f"[{item['n']}] Could not read {url}\n{pg.error}\nTried: {tried}",
            ok=False,
            summary=f"Couldn't read {safety.domain(url)}",
            sources=[item],
        )

    if query and start == 0:
        body, nxt = focus.best_parts(pg.text, query, size), None
        note = (
            f"Showing the parts most relevant to {query!r} ({len(body):,} of {len(pg.text):,} characters)."
            if len(pg.text) > size
            else ""
        )
    else:
        body, nxt = focus.window(pg.text, start, size)
        note = (
            f"Showing characters {start:,}-{start + len(body):,} of {len(pg.text):,}."
            + (f" Continue with start={nxt}." if nxt else "")
            if (nxt or start)
            else ""
        )
    meta = " · ".join(
        x
        for x in (
            pg.site or safety.domain(pg.url),
            pg.byline,
            pg.date,
            f"{len(pg.text):,} chars",
            pg.kind,
            f"via {pg.strategy}" if pg.strategy not in ("direct", "") else "",
        )
        if x
    )
    parts = [f"[{item['n']}] {pg.title or safety.domain(pg.url)}", f"{pg.url}\n{meta}"]
    parts += (
        [f"({'; '.join(n for n in pg.notes if not n.endswith(': ok'))})"]
        if any(not n.endswith(": ok") for n in pg.notes)
        else []
    )
    if note:
        parts.append(note)
    parts += ["", body]
    if args.get("links") and pg.links:
        parts += ["", "Links on the page:"] + [f"- {link['text'][:80]} -> {link['url']}" for link in pg.links[:40]]
    return ToolResult(
        text="\n".join(parts),
        summary=f"Read {pg.title[:50] or safety.domain(pg.url)} ({time.monotonic() - started:.1f}s)",
        sources=[item],
    )
