"""The bug that really happened (2026-11-14): on Facebook, items of an open "⋯" menu had no number in the listing, so
EDITH counted ArrowDown presses one round trip at a time. A page built the same way: a long feed of role=button divs, a
menu of role=menuitem divs added at the end of <body>, and a role=dialog confirm. Against a throwaway Chromium over
CDP (as the Docker browser is); never touches Docker."""

import asyncio
import functools
import http.server
import threading
from types import SimpleNamespace

import pytest

from app.agent.types import ACT, READ
from app.features.browser import tools
from app.features.browser.engine import BrowserManager
from tests.features.browser.test_browser_tabs import cdp_browser, run  # noqa: F401 — fixtures

FEED = (
    "<title>Feed</title><style>.b{display:inline-block;padding:4px;margin:2px;border:1px solid}</style>"
    '<div id="photo">PHOTO-1 <div class="b" role="button" aria-label="Actions for this photo" aria-haspopup="menu" '
    'onclick="openMenu()">⋯</div></div>'
    + "".join(f'<div class="b" role="button">Like</div><div class="b" role="button">Comment {i}</div>' for i in range(150))
    + """<script>
function openMenu() {
  const m = document.createElement('div');
  m.setAttribute('role', 'menu'); m.style = 'position:fixed;top:40px;left:40px;background:#fff;z-index:9';
  for (const t of ['Edit audience', 'Share to story', 'Delete photo']) {
    const i = document.createElement('div'); i.setAttribute('role', 'menuitem'); i.textContent = t;
    i.onclick = () => { m.remove(); if (t === 'Delete photo') confirmBox(); };
    m.appendChild(i);
  }
  setTimeout(() => document.body.appendChild(m), 300);  // menus draw a moment after the click
}
function confirmBox() {
  const d = document.createElement('div');
  d.setAttribute('role', 'dialog'); d.setAttribute('aria-label', 'Delete photo?');
  d.style = 'position:fixed;inset:0;background:#fff;z-index:10';
  d.innerHTML = '<p>Delete this photo?</p><div role="button" id="c">Cancel</div><div role="button" id="d">Delete</div>';
  d.querySelector('#d').onclick = () => { document.getElementById('photo').remove(); d.remove(); };
  document.body.appendChild(d);
}
</script>"""
)


@pytest.fixture
def feed(tmp_path):
    (tmp_path / "feed.html").write_text(FEED)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a, **k: None  # type: ignore[attr-defined]
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/feed.html"
    server.shutdown()


@run
async def test_menu_items_get_numbers_and_one_act_deletes_through_menu_and_dialog(feed, cdp_browser, monkeypatch):  # noqa: F811
    m = BrowserManager()
    monkeypatch.setattr(tools, "browser", m)
    monkeypatch.setattr(tools, "pause_s", lambda: 0)
    ctx = SimpleNamespace(session=SimpleNamespace(id=1))
    try:
        await m.page()
        await m.goto(feed)
        await tools.click({"name": "Actions for this photo"}, ctx)
        await asyncio.sleep(0.5)
        page = await tools.read({}, ctx)
        # The open menu is listed first and numbered, though 300 feed buttons come before it in the page.
        listing = page.text.split("Elements")[1]
        assert listing.index("Open menu") < listing.index("Page:")
        assert '] menuitem "Delete photo"' in listing

        # A name that matches loosely must not reach a control that needs approval.
        loose = await tools.click({"name": "story"}, ctx)
        assert not loose.ok and "needs approval" in loose.text
        assert await tools._act_risk({"steps": [{"do": "click", "name": "Share to story"}]}, ctx) == ACT
        # Twenty identical names are refused, not guessed.
        many = await tools.click({"name": "Like"}, ctx)
        assert not many.ok and "match" in many.text

        await m.press("Escape")
        await m.goto(feed)
        steps = [
            {"do": "click", "name": "Actions for this photo"},
            {"do": "click", "name": "Delete photo"},  # appears only after the first step
            {"do": "click", "role": "button", "name": "Delete"},  # inside the dialog, which covers the page
        ]
        assert await tools._act_risk({"steps": steps}, ctx) == READ
        done = await tools.act({"steps": steps}, ctx)
        assert done.ok, done.text
        assert "PHOTO-1" not in done.text
        # docs/51: only the dialog's Delete is the removal, and the browser checks it on the page itself.
        assert len(done.extra["ledger"]) == 1 and done.extra["ledger"][0]["status"] == "verified", done.extra
    finally:
        await m.close()


TOAST = """<title>Order</title><div role="button" onclick="setTimeout(()=>{const t=document.createElement('p');
t.textContent='Order placed: ORD-7';document.body.appendChild(t)},1200)">Place order</div>"""


@run
async def test_wait_for_text_ends_when_the_toast_appears_and_fails_when_it_never_does(feed, cdp_browser, monkeypatch, tmp_path):  # noqa: F811
    """docs/40 option 3: one call waits on the page instead of repeated reads (chat 92 polled for six minutes)."""
    m = BrowserManager()
    monkeypatch.setattr(tools, "browser", m)
    monkeypatch.setattr(tools, "pause_s", lambda: 0)
    ctx = SimpleNamespace(session=SimpleNamespace(id=1))
    try:
        await m.page()
        (tmp_path / "toast.html").write_text(TOAST)
        await m.goto(feed.replace("feed.html", "toast.html"))
        done = await tools.act(
            {"steps": [{"do": "click", "name": "Place order"}, {"do": "wait", "for_text": "order placed", "seconds": 10}]}, ctx
        )
        assert done.ok and "until “order placed” appeared" in done.text and "ORD-7" in done.text, done.text
        missing = await tools.wait({"for_text": "Payment failed", "seconds": 1}, ctx)
        assert not missing.ok and "did not appear" in missing.text
        assert 3 <= tools._wait_s(3, 5) <= 5 and tools._wait_s(90) == tools.MAX_WAIT_S
    finally:
        await m.close()


REACTIONS = (
    "<title>Reactions</title>"
    + "".join(f'<p>cleared {i}</p><button aria-label="Reaction button state: no reaction">React</button>' for i in range(40))
    + '<div style="height:3000px"></div><p>POST-LIVE</p><button aria-label="Reaction button state: Love" '
    "onclick=\"this.setAttribute('aria-label','Reaction button state: no reaction')\">Love</button>"
)


@run
async def test_skip_jumps_past_cleared_reactions_to_the_first_one_still_on(feed, cdp_browser, monkeypatch, tmp_path):  # noqa: F811
    """Chat 161 (23 Nov): ~6,000 px of "no reaction" cards were scrolled past by hand before the first live one."""
    m = BrowserManager()
    monkeypatch.setattr(tools, "browser", m)
    monkeypatch.setattr(tools, "pause_s", lambda: 0)
    ctx = SimpleNamespace(session=SimpleNamespace(id=1))
    try:
        await m.page()
        (tmp_path / "reactions.html").write_text(REACTIONS)
        await m.goto(feed.replace("feed.html", "reactions.html"))
        done = await tools.click({"name": "Reaction button state", "skip": "no reaction", "nth": 1}, ctx)
        assert done.ok and "Reaction button state: Love (scrolled to it)" in done.summary, done.summary
        assert done.extra["ledger"][0]["status"] == "verified", done.extra
    finally:
        await m.close()


FORM = """<title>Contact</title><form onsubmit="event.preventDefault();
const e=document.getElementById('email');
if(!e.value){document.getElementById('err').textContent='Email is required';return;}
document.body.innerHTML='<h1>Thank you, we got your message</h1>';">
<label>Email <input id="email" name="email"></label><label>Name <input name="name"></label>
<p id="err"></p><button type="submit">Submit</button></form>"""


@run
async def test_a_submit_is_failed_on_an_error_and_verified_on_the_thank_you(feed, cdp_browser, monkeypatch, tmp_path):  # noqa: F811
    """Build 3 G1 (docs/53): a form submit is checked on the real page, both ways."""
    m = BrowserManager()
    monkeypatch.setattr(tools, "browser", m)
    monkeypatch.setattr(tools, "pause_s", lambda: 0)
    ctx = SimpleNamespace(session=SimpleNamespace(id=1))
    try:
        await m.page()
        (tmp_path / "form.html").write_text(FORM)
        await m.goto(feed.replace("feed.html", "form.html"))
        empty = await tools.click({"role": "button", "name": "Submit"}, ctx)
        assert empty.extra["ledger"][0]["status"] == "failed", empty.extra
        assert "FAILED" in empty.extra["checked"]
        await tools.type_text({"name": "Email", "text": "ada@example.com"}, ctx)
        sent = await tools.click({"role": "button", "name": "Submit"}, ctx)
        assert sent.extra["ledger"][0]["status"] == "verified", sent.extra
    finally:
        await m.close()
