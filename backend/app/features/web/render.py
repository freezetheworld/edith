"""Render a page in the agent's own real browser, in a hidden scratch tab.

This is the same Docker Chromium the agent browses with (non-headless, real screen, its saved profile), just in a throwaway tab
that is not listed and is closed afterwards. A private headless browser of our own would be the "headless Chromium" that sites
flag on sight (docs/01), so there isn't one. Sub-requests to private addresses are refused.
"""

import contextlib
import random
from urllib.parse import urlsplit

from app.features.browser.engine import browser
from app.features.web import safety


async def render(url: str, timeout: float = 25.0) -> tuple[str, str, int]:
    """(final url, rendered HTML, HTTP status). Raises on failure."""
    async with browser.scratch() as page:

        async def gate(route):
            req = route.request
            host = urlsplit(req.url).hostname or ""
            if req.resource_type in ("image", "media", "font") or (
                req.url.startswith(("http://", "https://")) and safety.host_looks_internal(host)
            ):
                await route.abort()
            else:
                await route.continue_()

        await page.route("**/*", gate)
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
        with contextlib.suppress(Exception):  # many sites never go idle; what has loaded by then is what we read
            await page.wait_for_load_state("networkidle", timeout=4500)
        with contextlib.suppress(Exception):  # nudge lazy-loaded content, at a human pace
            await page.mouse.wheel(0, random.randint(500, 900))
            await page.wait_for_timeout(random.randint(300, 700))
        return page.url, await page.content(), resp.status if resp else 0


async def shutdown() -> None:  # kept for callers; nothing of our own to close any more
    return None
