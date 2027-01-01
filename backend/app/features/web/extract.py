"""Turn raw bytes into readable text: articles (HTML), PDFs, JSON, plain text, feeds. Also spot bot walls and empty JS shells."""

import io
import json
import re
from datetime import date, datetime

import trafilatura
from charset_normalizer import from_bytes
from lxml import html as lhtml

from app.features.web import safety

BOT_WALL = (
    "just a moment",
    "checking your browser",
    "attention required",
    "access denied",
    "are you a robot",
    "verify you are human",
    "verify you are a human",
    "captcha",
    "enable javascript and cookies",
    "unusual traffic",
    "request blocked",
    "pardon our interruption",
    "please enable javascript",
    "you have been blocked",
    "security check",
    "bot detection",
    "403 forbidden",
    "error 1020",
)


def decode(body: bytes, header_charset: str | None = None) -> str:
    if header_charset:
        try:
            return body.decode(header_charset, errors="replace")
        except LookupError:
            pass
    best = from_bytes(body[:200_000]).best()
    return body.decode(best.encoding if best else "utf-8", errors="replace")


def _clean(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _links(doc, base: str, limit: int = 80) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for a in doc.iter("a"):
        href = safety.absolute(base, a.get("href", ""))
        label = re.sub(r"\s+", " ", a.text_content() or "").strip()[:120]
        if not href or not label:
            continue
        key = safety.canonical(href)
        if key in seen:
            continue
        seen.add(key)
        out.append({"text": label, "url": href})
        if len(out) >= limit:
            break
    return out


def _fallback_text(doc) -> str:
    """No article found (a landing page, a listing): keep headings, paragraphs and list items, drop the chrome."""
    for bad in doc.xpath("//script|//style|//noscript|//nav|//footer|//header|//aside|//form|//svg|//iframe"):
        bad.drop_tree()
    blocks = []
    for el in doc.xpath("//h1|//h2|//h3|//h4|//p|//li|//pre|//blockquote|//td"):
        t = re.sub(r"\s+", " ", el.text_content() or "").strip()
        if len(t) > 25 or el.tag.startswith("h") and t:
            blocks.append(("#" * int(el.tag[1]) + " " if el.tag.startswith("h") and el.tag[1:].isdigit() else "") + t)
    return "\n\n".join(dict.fromkeys(blocks))


def html_page(html: str, url: str, want_links: bool = False) -> dict:
    """Main content as markdown plus metadata. trafilatura first; a structural fallback when it finds no article."""
    text = (
        trafilatura.extract(
            html,
            url=url,
            output_format="markdown",
            include_links=True,
            include_tables=True,
            include_comments=False,
            include_images=False,
            favor_recall=True,
            deduplicate=True,
        )
        or ""
    )
    meta = None
    try:
        meta = trafilatura.extract_metadata(html, default_url=url)
    except Exception:  # noqa: BLE001 - metadata is a bonus
        meta = None
    doc = None
    try:
        doc = lhtml.fromstring(html)
    except Exception:  # noqa: BLE001
        pass
    title = (meta.title if meta and meta.title else "") or (
        (doc.findtext(".//title") or "").strip() if doc is not None else ""
    )
    if len(text) < 250 and doc is not None:
        alt = _fallback_text(lhtml.fromstring(html))
        if len(alt) > len(text):
            text = alt
    out = {
        "title": re.sub(r"\s+", " ", title or "").strip()[:200],
        "byline": (meta.author if meta and meta.author else "") or "",
        "date": (meta.date if meta and meta.date else "") or "",
        "site": (meta.sitename if meta and meta.sitename else "") or "",
        "description": (meta.description if meta and meta.description else "") or "",
        "image": (meta.image if meta and meta.image else "") or "",
        "lang": (meta.language if meta and meta.language else "") or "",
        "text": _clean(text),
        "links": _links(doc, url) if (want_links and doc is not None) else [],
    }
    out["js_shell"] = bool(
        doc is not None
        and len(out["text"]) < 300
        and (len(doc.xpath("//script")) > 4 or "enable javascript" in html.lower())
    )
    return out


def pdf(data: bytes, max_pages: int = 80) -> dict:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    info = reader.metadata or {}
    pages = []
    for i, page in enumerate(reader.pages):
        if i >= max_pages:
            pages.append(f"\n[… {len(reader.pages) - max_pages} more pages not read]")
            break
        try:
            pages.append(f"[page {i + 1}]\n" + (page.extract_text() or "").strip())
        except Exception:  # noqa: BLE001 - one bad page should not lose the document
            pages.append(f"[page {i + 1}: could not read]")
    created = ""
    if getattr(info, "creation_date", None):
        d = info.creation_date
        created = d.date().isoformat() if isinstance(d, datetime) else str(d)
    return {
        "title": (getattr(info, "title", "") or "").strip(),
        "byline": (getattr(info, "author", "") or "").strip(),
        "date": created,
        "site": "",
        "description": "",
        "image": "",
        "lang": "",
        "text": _clean("\n\n".join(pages)),
        "links": [],
        "js_shell": False,
        "pages": len(reader.pages),
    }


def json_text(body: str, limit: int = 200_000) -> str:
    try:
        return json.dumps(json.loads(body), indent=2, ensure_ascii=False, default=str)[:limit]
    except ValueError:
        return body[:limit]


def feed_text(body: str) -> dict:
    """RSS/Atom as a readable list of entries."""
    try:
        from lxml import etree

        root = etree.fromstring(
            body.encode("utf-8", errors="replace"),
            parser=etree.XMLParser(recover=True, resolve_entities=False, no_network=True),
        )
        ns = {"a": "http://www.w3.org/2005/Atom"}
        items = root.xpath("//item") or root.xpath("//a:entry", namespaces=ns)
        lines = []
        for it in items[:40]:
            t = (it.findtext("title") or it.findtext("a:title", namespaces=ns) or "").strip()
            link = (it.findtext("link") or "").strip() or (
                it.find("a:link", ns).get("href") if it.find("a:link", ns) is not None else ""
            )
            when = (it.findtext("pubDate") or it.findtext("a:updated", namespaces=ns) or "").strip()
            desc = re.sub(
                r"<[^>]+>", " ", (it.findtext("description") or it.findtext("a:summary", namespaces=ns) or "")
            ).strip()
            lines.append(f"- {t} ({when})\n  {link}\n  {re.sub(r'\\s+', ' ', desc)[:240]}")
        title = (root.findtext(".//title") or "").strip()
        return {"title": title, "text": "\n".join(lines) or body[:20000]}
    except Exception:  # noqa: BLE001
        return {"title": "", "text": body[:20000]}


def looks_blocked(status: int, text: str, title: str = "") -> bool:
    """A bot wall or error page rather than the page that was asked for."""
    if status in (401, 403, 407, 429, 451, 503) and len(text) < 3000:
        return True
    head = (title + " " + text[:1500]).lower()
    return len(text) < 1800 and any(m in head for m in BOT_WALL)


def looks_login_wall(text: str, title: str = "") -> bool:
    """A sign-in page: the real content is behind the owner's account, so only their own browser can read it."""
    head = (title + " " + text[:1500]).lower()
    return (
        len(text) < 2500
        and bool(re.search(r"\b(sign in|log in|login|sign up to|join now)\b", head))
        and any(
            w in head
            for w in (
                "password",
                "email",
                "continue with",
                "forgot",
                "by continuing",
                "new to ",
                "join now",
                "create account",
                "sign up",
            )
        )
    )


def parse_date(value: str) -> date | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except (ValueError, AttributeError):
        return None
