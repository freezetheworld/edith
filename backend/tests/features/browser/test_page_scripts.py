"""The page scripts against a page built like LinkedIn, in a real Chromium. Bugs that happened on Station (docs/36, docs/37):

- the window never scrolls there, an inner panel does: the readout said 0/937 forever and EDITH thought the page hung (chat 50);
- the page text was the first 5,000 characters of the body, header and footer included, never what was on screen;
- controls below the fold needed a scroll, a look and a click;
- the profile's sticky mini-header holds an inert, aria-hidden copy of "Invite X to connect"; listed first, it took both
  Connect clicks and timed out (chat 61);
- a control under a fixed bar (cookie banner, chat bubble) cannot take a click.

Skipped where Playwright has no Chromium (Station's backend image drives the separate browser container instead).
"""

import asyncio

import pytest

from app.features.browser.page_js import FIND_JS, SCROLL_JS, SNAPSHOT_JS

PAGE = """<!doctype html><html><body style="margin:0;height:100vh;overflow:hidden">
<div inert aria-hidden="true" style="position:fixed;top:0;left:400px"><a href="/" aria-label="Invite Badr HALOUA to connect">Connect</a></div>
<header><nav><a href="/feed">Home</a></nav></header>
<div id="scroller" style="height:calc(100vh - 60px);overflow-y:auto">
 <main>
  <p>Post one by Tom Reyes​ ​ 486 ​ reactions</p>
  <a href="/" aria-label="Invite Badr HALOUA to connect">Connect</a>
  <div style="height:300px"></div><button id="hidden-by-bar">Accept offer</button>
  <div style="height:2500px"><p>filler</p></div>
  <button aria-label="Reaction button state: Love">Love</button>
  <div style="height:1500px"></div>
 </main>
 <footer><p>Select language العربية Čeština Dansk</p></footer>
</div>
<div style="position:fixed;left:0;right:0;top:330px;height:120px;background:#eee">Cookie banner <button>OK</button></div>
</body></html>"""


async def _run():
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch()
        except Exception as exc:  # noqa: BLE001 — no browser installed here
            pytest.skip(f"no local Chromium: {exc}")
        page = await browser.new_page(viewport={"width": 1280, "height": 900})
        await page.set_content(PAGE)
        snap = await page.evaluate(SNAPSHOT_JS, 150)
        start = await page.evaluate(SCROLL_JS, 0)
        await page.mouse.move(start["x"], start["y"])
        await page.mouse.wheel(0, 700)
        await asyncio.sleep(0.3)
        after = await page.evaluate(SCROLL_JS, 0)
        await page.evaluate("document.getElementById('scroller').scrollTop = 0")
        far = await page.evaluate(FIND_JS, {"name": "Reaction button state: Love", "role": "", "nth": 0})
        far_clickable = await page.locator('[data-sxq="1"]').is_visible()
        connect = await page.evaluate(FIND_JS, {"name": "Invite Badr HALOUA to connect", "role": "", "nth": 0})
        await page.locator('[data-sxq="1"]').click(timeout=3000)
        await browser.close()
        return snap, start, after, far, far_clickable, connect


def test_page_scripts_on_a_linkedin_shaped_page():
    snap, start, after, far, far_clickable, connect = asyncio.run(_run())
    labels = [e["label"] for e in snap["elements"]]
    # the inner panel is the scroller, and the wheel aimed at it moves it
    assert snap["inner"] and snap["height"] > 4000 and start["pos"] == 0 and after["pos"] > 0
    # on-screen text only, without the site chrome or zero-width spaces
    assert "Tom Reyes" in snap["text"] and "Select language" not in snap["text"] and "​" not in snap["text"]
    # one Connect: the inert sticky copy is left out, and the real one takes the click
    assert labels.count("Invite Badr HALOUA to connect") == 1 and connect["ok"]
    # a button under the fixed banner is not offered as clickable
    assert "Accept offer" not in labels
    # a control far below is found by name and scrolled into view
    assert far["ok"] and far["how"] == "scrolled" and far_clickable


LISTINGS = """<!doctype html><html><body>
<nav><a href="/marketplace/">Marketplace</a><a href="/groups/">Groups</a><a href="/marketplace/lisbon/propertyrentals/">Rentals</a></nav>
<div class="grid">""" + "".join(
    f'<div class="card"><a href="/marketplace/item/90283378248{k}/?ref=search&referral_code=null&__cft__[0]=AZX&tracking=b">'
    f'<img alt=""><span>EUR{k},500</span><span>Apartamento {k} quartos Alfama</span><span>Lisbon, Portugal</span></a></div>'
    for k in range(1, 6)
) + """</div></body></html>"""

FEED = """<!doctype html><html><body><main>""" + "".join(
    f'<article><h3>Author {k}</h3><p>Post {k} about agents</p><button>Like</button></article>' for k in range(1, 4)
) + """</main></body></html>"""


async def _items():
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch()
        except Exception as exc:  # noqa: BLE001 — no browser installed here
            pytest.skip(f"no local Chromium: {exc}")
        page = await browser.new_page(viewport={"width": 1280, "height": 900})
        await page.goto("about:blank")
        await page.set_content(LISTINGS)
        listings = await page.evaluate(SNAPSHOT_JS, 150)
        await page.set_content(FEED)
        feed = await page.evaluate(SNAPSHOT_JS, 150)
        await browser.close()
        return listings, feed


def test_repeated_cards_become_items_on_any_site():
    """Chat 98 (docs/42): Marketplace listings were links, the receipt dropped links, she re-read the results for 60 steps.
    Cards are found by shape (an id in the same place of the path), not by site; tracking leaves the address; a feed
    without such links falls back to its articles; nav links are never items."""
    listings, feed = asyncio.run(_items())
    found = listings["items"]
    assert len(found) == 5
    first = found[0]
    assert first["key"].endswith("/marketplace/item/902833782481/") and "ref=" not in first["key"]
    assert "EUR1,500" in first["name"] and "Alfama" in first["name"] and "Lisbon" in first["name"]
    assert first["n"] and all("__cft__" not in e["href"] for e in listings["elements"])
    assert not any("groups" in f["key"] for f in found)
    assert [f["name"].split(" Post")[0] for f in feed["items"]] == ["Author 1", "Author 2", "Author 3"]
