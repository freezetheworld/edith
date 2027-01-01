"""Tabs and the browser lifecycle, against a throwaway Chromium attached over CDP (as the Docker browser is) and local pages.
Never touches Docker or the user's Brave."""

import asyncio
import contextlib
import functools
import http.server
import socket
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from app.features.browser import tools
from app.features.browser.engine import MAX_TABS, BrowserManager
from app.foundation.config import settings

PAGES = {
    "index.html": '<title>Home</title><a id="blank" href="second.html" target="_blank">open</a>'
    '<button id="pop" onclick="window.open(\'third.html\')">pop</button><button id="b">Go</button>',
    "second.html": "<title>Second</title><button>Two</button>",
    "third.html": "<title>Third</title><button>Three</button>",
}


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "site"
    root.mkdir()
    for name, body in PAGES.items():
        (root / name).write_text(body)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None  # type: ignore[attr-defined]
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
def cdp_browser(monkeypatch, tmp_path):
    """A throwaway headless Chromium with a debug port, standing in for the Docker browser. Docker is never called."""
    from playwright.sync_api import sync_playwright

    from app.features.browser import container

    with sync_playwright() as pw:
        exe = pw.chromium.executable_path
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen(
        [exe, "--headless=new", "--no-sandbox", f"--remote-debugging-port={port}", f"--user-data-dir={tmp_path / 'profile'}", "--no-first-run", "about:blank"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(100):
        with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=0.2):
            break
        time.sleep(0.1)
    monkeypatch.setattr(settings, "browser_cdp_url", f"http://127.0.0.1:{port}")

    async def no_docker():
        raise AssertionError("tests must not start the Docker browser")

    monkeypatch.setattr(container, "start", no_docker)
    monkeypatch.setattr(container, "stop", lambda: asyncio.sleep(0))
    yield
    proc.kill()
    proc.wait()


def run(coro_fn):
    @functools.wraps(coro_fn)
    def wrapper(*args, **kwargs):
        return asyncio.run(coro_fn(*args, **kwargs))

    return wrapper


@run
async def test_tabs_get_stable_ids_and_a_new_tab_is_reported_not_followed(site, cdp_browser):
    m = BrowserManager()
    try:
        await m.page()
        assert m.agent_tab == "t1"
        await m.goto(site + "/index.html")
        await (await m.page()).click("#blank")  # target=_blank
        await asyncio.sleep(0.8)
        info = await m.tabs_info()
        assert [t["id"] for t in info] == ["t1", "t2"]
        assert info[1]["opener"] == "t1" and info[1]["title"] == "Second"
        assert m.agent_tab == "t1"  # the agent is never moved without asking
        head = await m.tab_header()
        assert "New tab t2 opened by t1" in head and "not switched" in head
        assert "New tab" not in await m.tab_header()  # each event is told once
        await (await m.page()).click("#pop")  # window.open popup
        await asyncio.sleep(0.8)
        assert "New tab t3 opened" in await m.tab_header()
    finally:
        await m.close()


@run
async def test_switch_close_cap_and_the_last_tab(site, cdp_browser):
    m = BrowserManager()
    try:
        await m.page()
        t2 = await m.tab_new(site + "/second.html")
        assert m.agent_tab == t2 and (await m.snapshot())["title"] == "Second"
        await m.tab_switch("t1")
        assert m.agent_tab == "t1"
        await m.tab_close(t2)
        assert [t["id"] for t in await m.tabs_info()] == ["t1"]
        with pytest.raises(ValueError, match="only tab"):
            await m.tab_close("t1")
        with pytest.raises(ValueError, match="no tab t99"):
            await m.tab_switch("t99")
        for _ in range(MAX_TABS + 2):
            await m.tab_new(site + "/index.html")
        assert len(await m.tabs_info()) <= MAX_TABS
        assert "to stay under" in await m.tab_header()
        assert m.agent_tab in m._pages
        # closing the tab you are in moves you to the one you were in before
        before = m.agent_tab
        await m.tab_new(site + "/third.html")
        newest = m.agent_tab
        await m.tab_close(newest)
        assert m.agent_tab == before
    finally:
        await m.close()


@run
async def test_view_follows_the_agent_until_you_pick_another_tab(site, cdp_browser):
    m = BrowserManager()
    try:
        await m.page()
        t2 = await m.tab_new(site + "/second.html")
        assert m.view_id == t2
        m.set_view("t1")  # the person looks at another tab; the agent stays where it is
        assert m.view_id == "t1" and m.agent_tab == t2
        _, url, title = await m.frame()  # type: ignore[misc]
        assert title == "Home" or url.endswith("about:blank") or "index" in url or title == ""
        m.set_view(t2)  # picking the agent's own tab follows it again
        assert m._view_pin is None
    finally:
        await m.close()


@run
async def test_tools_start_with_the_tab_list_and_refuse_a_wrong_tab(site, cdp_browser, monkeypatch):
    m = BrowserManager()
    monkeypatch.setattr(tools, "browser", m)
    ctx = SimpleNamespace(session=SimpleNamespace(id=1))
    try:
        await m.page()
        await m.goto(site + "/index.html")
        read = await tools.read({}, ctx)
        assert read.text.startswith("Tabs (1; you are working in t1)") and read.tab == "t1"
        refused = await tools.click({"ref": 1, "tab": "t7"}, ctx)
        assert not refused.ok and "belongs to tab t7" in refused.text
        opened = await tools.tab_new({"url": site + "/second.html"}, ctx)
        assert "Tabs (2" in opened.text and opened.tab == "t2" and opened.summary.startswith("t2 · ")
        missing = await tools.tab_switch({"tab": "t9"}, ctx)
        assert not missing.ok and "no tab t9" in missing.text
        last = await tools.tab_close({"tab": "t2"}, ctx)
        assert last.ok and last.tab == "t1"
        # a chat resumes in the tab it last used
        m.bind_session(2)
        await m.tab_new(site + "/third.html")
        m.bind_session(1)
        assert m.agent_tab == "t1"
    finally:
        await m.close()


@run
async def test_the_viewer_never_starts_a_browser(monkeypatch):
    from app.features.browser import container

    monkeypatch.setattr(settings, "browser_cdp_url", "http://127.0.0.1:1")  # nothing listens here
    m = BrowserManager()

    async def forbidden():
        raise AssertionError("the passive view tried to start the browser container")

    monkeypatch.setattr(container, "start", forbidden)
    assert await m.page(start=False) is None
    assert await m.frame() is None
    assert m.status()["running"] is False and m.status()["mode"] == "idle"


@run
async def test_tabs_close_by_themselves_but_never_under_a_running_chat(site, cdp_browser):
    """docs/44: a finished chat's extra tab goes after the grace, a running chat's tabs and the last tab stay."""
    from app.features.browser.engine import TAB_GRACE, TAB_IDLE

    m = BrowserManager()
    running: set[int] = {1}
    m.running = lambda: running
    try:
        m.bind_session(1)
        await m.page()  # t1, chat 1's
        extra = await m.tab_new(site + "/second.html")  # t2, opened by chat 1
        await m.tab_switch("t1")  # chat 1 ends up back in t1, so t2 is its extra tab
        later = time.monotonic() + TAB_IDLE + 5
        assert m.sweep_tabs(later) == []  # chat 1 is running: nothing is touched mid-run
        running.clear()
        assert m.sweep_tabs(time.monotonic() + TAB_GRACE + 5) == [extra]
        assert "no running chat" in await m.tab_header()
        assert m.sweep_tabs(later) == []  # the last tab is always kept
        assert list(m._pages) == ["t1"]
    finally:
        await m.close()
