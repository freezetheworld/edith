"""Site icons for the Sources panel.

Fetched from the site itself (never a third-party icon service, which would learn what the agent reads) and cached, so a page
that is already open costs nothing. Anything that is not a small image is refused.
"""

import re
import time

import httpx
from fastapi import APIRouter, HTTPException, Response
from lxml import html as lhtml

from app.features.web import safety

router = APIRouter(prefix="/web", tags=["web"])

_cache: dict[str, tuple[float, bytes, str]] = {}  # domain -> (when, bytes, content type); empty bytes = no icon
HIT_TTL, MISS_TTL, MAX_BYTES = 7 * 86400, 86400, 120_000
DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?)+$")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}


async def _image(client: httpx.AsyncClient, url: str) -> tuple[bytes, str] | None:
    try:
        url = await safety.check(url)
        r = await client.get(url)
    except (httpx.HTTPError, safety.UnsafeURL):
        return None
    ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
    if r.status_code != 200 or not r.content or len(r.content) > MAX_BYTES:
        return None
    if (
        ctype.startswith("image/")
        or url.endswith((".ico", ".png", ".svg"))
        and ctype in ("", "application/octet-stream")
    ):
        return r.content, ctype if ctype.startswith("image/") else "image/x-icon"
    return None


async def _find(domain: str) -> tuple[bytes, str] | None:
    async with httpx.AsyncClient(follow_redirects=True, timeout=5.0, headers=HEADERS) as c:
        got = await _image(c, f"https://{domain}/favicon.ico")
        if got:
            return got
        try:  # no /favicon.ico: read the home page for <link rel=icon>
            r = await c.get(f"https://{domain}/")
            doc = lhtml.fromstring(r.text[:200_000])
        except Exception:  # noqa: BLE001
            return None
        for link in doc.xpath('//link[contains(translate(@rel,"ICON","icon"),"icon")]/@href'):
            target = safety.absolute(str(r.url), link)
            if target and (got := await _image(c, target)):
                return got
    return None


def _tile(domain: str) -> bytes:
    """A coloured letter for a site with no icon (same colour rule as the dashboard's own fallback). Served as an image,
    not a 404, so the browser console is not flooded with errors for every site that has no favicon."""
    bare = domain.removeprefix("www.")
    hue = 7
    for ch in bare:
        hue = (hue * 31 + ord(ch)) % 360
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="6" '
        f'fill="hsl({hue} 45% 38%)"/><text x="16" y="22" font-family="sans-serif" font-size="18" font-weight="700" '
        f'fill="#fff" text-anchor="middle">{bare[:1].upper() or "?"}</text></svg>'
    )
    return svg.encode()


@router.get("/favicon")
async def favicon(domain: str) -> Response:
    domain = domain.strip().lower().rstrip(".")
    if not DOMAIN.match(domain) or safety.host_looks_internal(domain):
        raise HTTPException(422, "Not a public domain.")
    hit = _cache.get(domain)
    if not hit or time.time() - hit[0] > (HIT_TTL if hit[1] else MISS_TTL):
        found = await _find(domain)
        hit = _cache[domain] = (time.time(), found[0] if found else b"", found[1] if found else "")
        if len(_cache) > 800:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:200]:
                _cache.pop(k, None)
    if not hit[1]:  # no icon: a lettered tile; kept short so a site that gains an icon shows it soon
        return Response(_tile(domain), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})
    return Response(hit[1], media_type=hit[2], headers={"Cache-Control": "public, max-age=604800"})
