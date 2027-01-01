"""The in-app browser: one real Chromium that agents drive and the dashboard watches, with tabs.

It runs in Docker (container.py: kernel-images' chromium-headful, a non-headless Chromium on a virtual display), so it is a
normal desktop browser to the sites it visits and never puts a window on the owner's screen. This module only attaches to
its DevTools port with Playwright; there is no other way in and no fallback browser.

Who may start it: only an agent tool call or an explicit Start. The dashboard's live view is passive: it looks at a
browser that is already running and never launches one.

Tabs: every page gets a short stable id (t1, t2…). The agent works in one tab (``agent_tab``); the dashboard views one
(``view_id``), normally the same. Pages opened by clicks and popups are registered and reported, never switched to
automatically. Playwright needs no focus to drive a background tab, so nothing here ever raises a window.
"""

import asyncio
import contextlib
import random
import re
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote, urlparse

from playwright.async_api import Browser, BrowserContext, Page, async_playwright

from app.features.browser import container
from app.features.browser import settings as browser_settings
from app.features.browser.page_js import FIND_JS, SCROLL_JS, SNAPSHOT_JS
from app.foundation.config import settings

VIEWPORT = {"width": 1920, "height": 937}  # replaced by the page's real size as soon as it is attached

# Don't let a dead CDP endpoint hang every action: fail fast, fall back, retry after a cooldown.
CDP_CONNECT_TIMEOUT = 3.0
CDP_RETRY_COOLDOWN = 5.0
PASSIVE_RETRY = 2.0
SPAWN_RETRY_COOLDOWN = 60.0  # after the container failed to start, do not pay the start timeout on every action

MAX_TABS = 6
# Tabs close by themselves (docs/44): a finished chat's extra tabs soon, any other tab after a while unused. A tab used by a
# chat that is still running is never closed.
TAB_GRACE = 120.0
TAB_IDLE = 15 * 60.0
TAB_REFRESH = 1.5  # seconds before a tab's title and icon are read again
INTERNAL = ("chrome://", "chrome-extension://", "devtools://", "edge://", "brave://", "chrome-untrusted://")


# Human cadence: people are erratic. Gaps between actions cluster short with the occasional long one, the pointer travels
def pause_s() -> float:
    """A human gap between actions: mostly 0.4-1.2 s, occasionally up to 2.5 s. Never a fixed sleep."""
    return random.triangular(0.4, 2.5, 0.7)


# The numbered listing and find-by-name scripts live in page_js.py (why they are more than a CSS selector is there).
SNAPSHOT_LIMIT = 150
FRAME_BOX_TIMEOUT = 1.2  # seconds to say where a frame sits; trackers that take longer are not what the agent wants

TAB_JS = """
() => ({
  title: document.title || "",
  ready: document.readyState,
  icon: (document.querySelector('link[rel~="icon"]') || {}).href || (location.protocol.startsWith("http") ? location.origin + "/favicon.ico" : ""),
})
"""


def _navigating(exc: Exception) -> bool:
    text = str(exc)
    return "Execution context was destroyed" in text or "navigation" in text.lower() or "Target closed" in text


class BrowserManager:
    def __init__(self) -> None:
        self._frame_of: dict[int, object] = {}  # element number -> the child frame it was listed from (docs/37)
        self._pw = None
        self._browser: Browser | None = None  # CDP connection to a real browser (not owned: we only disconnect)
        self._ctx: BrowserContext | None = None
        self._cdp_dead_until = 0.0
        # True while the cooldown above was set by a passive look (the dashboard's viewer). An explicit agent
        # action ignores such a cooldown, otherwise the viewer's second-by-second refresh would starve it.
        self._cdp_passive = False
        self._spawn_dead_until = 0.0
        self._lock = asyncio.Lock()
        self._running = False  # the container, as last seen; status() must stay synchronous
        self._start_error = ""
        # While a person is driving, the agent waits instead of fighting for the page.
        self.human_in_control = False
        self.viewport = dict(VIEWPORT)
        self.cursor: dict | None = None  # where the agent last acted, so the dashboard can show it
        # Tabs
        self._pages: dict[str, Page] = {}
        self._ids: dict[Page, str] = {}
        self._meta: dict[str, dict] = {}
        self._next_tab = 1
        self.agent_tab: str | None = None
        self._view_pin: str | None = None
        self._recent: list[str] = []
        self._events: list[dict] = []
        self._chat_tab: dict[int, str] = {}
        self.session_id: int | None = None
        self._hooked: set[int] = set()
        self._creating = False
        # Scratch tabs: throwaway pages for background work (web search, scraping). Never listed as agent tabs.
        self._scratch: set[Page] = set()
        self._scratch_opening = 0
        self._scratch_slots = asyncio.Semaphore(3)
        # Idle shutdown
        self.last_activity = time.monotonic()
        self.busy: Callable[[], bool] = lambda: False
        self.running: Callable[[], set[int]] = set  # chats running or queued now (runner); their tabs are never swept

    # ---------- basics ----------

    @property
    def cdp(self) -> bool:
        """True while we're attached to a real browser over its debug port."""
        return bool(self._browser and self._browser.is_connected())

    @property
    def tab_count(self) -> int:
        return len(self._pages)

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    @staticmethod
    def _usable(page: Page | None) -> Page | None:
        try:
            return None if page is None or page.is_closed() else page
        except Exception:  # the whole browser can vanish under us
            return None

    def _agent_page(self) -> Page | None:
        return self._usable(self._pages.get(self.agent_tab)) if self.agent_tab else None

    @property
    def view_id(self) -> str | None:
        if self._view_pin and self._usable(self._pages.get(self._view_pin)):
            return self._view_pin
        return self.agent_tab

    def _view_page(self) -> Page | None:
        tab = self.view_id
        return self._usable(self._pages.get(tab)) if tab else None

    # ---------- tabs: registry ----------

    def _hook(self, ctx: BrowserContext) -> None:
        if id(ctx) in self._hooked:
            return
        self._hooked.add(id(ctx))
        ctx.on("page", lambda p: asyncio.ensure_future(self._register(p, announce=not self._creating)))

    async def _register(self, page: Page, announce: bool = False) -> str | None:
        if page in self._ids:
            return self._ids[page]
        if page in self._scratch or self._scratch_opening:  # a scratch tab is being opened: it is not an agent tab
            return None
        try:
            url = page.url
        except Exception:
            return None
        if url.startswith(INTERNAL):
            return None
        tab = f"t{self._next_tab}"
        self._next_tab += 1
        self._pages[tab], self._ids[page] = page, tab
        self._meta[tab] = {
            "opener": None,
            "chat": self.session_id,
            "title": "",
            "icon": "",
            "url": "",
            "checked": 0.0,
            "ready": "loading",
            "used": time.monotonic(),
        }
        page.on("close", lambda p=page: self._on_close(p))
        with contextlib.suppress(Exception):
            opener = await page.opener()
            self._meta[tab]["opener"] = self._ids.get(opener) if opener else None
        if announce:
            self._events.append({"kind": "opened", "tab": tab})
        self._enforce_cap(keep=tab)
        return tab

    def _on_close(self, page: Page) -> None:
        tab = self._ids.pop(page, None)
        if not tab:
            return
        meta = self._meta.pop(tab, {})
        self._pages.pop(tab, None)
        if tab in self._recent:
            self._recent.remove(tab)
        kind = meta.get("swept") or ("evicted" if meta.get("evicted") else "closed")
        self._events.append({"kind": kind, "tab": tab, "label": meta.get("title") or meta.get("url") or tab})
        if self.agent_tab == tab:
            self.agent_tab = next(
                (t for t in reversed(self._recent) if t in self._pages), next(iter(self._pages), None)
            )
        if self._view_pin == tab:
            self._view_pin = None
        for chat, last in list(self._chat_tab.items()):  # a chat that was in this tab resumes in the one that took over
            if last == tab:
                if self.agent_tab:
                    self._chat_tab[chat] = self.agent_tab
                else:
                    del self._chat_tab[chat]

    def _enforce_cap(self, keep: str | None = None) -> None:
        while len(self._pages) > MAX_TABS:
            others = [t for t in self._pages if t not in (self.agent_tab, self.view_id, keep)]
            if not others:
                return
            victim = min(others, key=lambda t: self._meta.get(t, {}).get("used", 0.0))  # the least recently used
            self._meta.get(victim, {})["evicted"] = True
            self._drop(victim)

    def _drop(self, tab: str) -> None:
        page = self._pages[tab]
        self._on_close(page)  # forget it now, then close the real page
        asyncio.ensure_future(self._close_quietly(page))

    def _used(self, tab: str | None) -> None:
        if tab and (m := self._meta.get(tab)) is not None:
            m["used"] = time.monotonic()

    def _chats_of(self, tab: str) -> set[int]:
        """Every chat that worked in this tab: the one that opened it and any whose last tab it is."""
        chats = {c for c, t in self._chat_tab.items() if t == tab}
        if (opener := self._meta.get(tab, {}).get("chat")) is not None:
            chats.add(opener)
        return chats

    def sweep_tabs(self, now: float | None = None) -> list[str]:
        """Close tabs nobody needs any more (docs/44). Never mid-run: a tab a running chat worked in, the tab a person is
        viewing or driving and the last tab are kept. A finished chat's extra tabs go after TAB_GRACE, others after TAB_IDLE.
        Returns the tabs closed."""
        if self.human_in_control or not self.cdp:
            return []
        now = time.monotonic() if now is None else now
        running = set(self.running())
        last_tabs = set(self._chat_tab.values())
        closed: list[str] = []
        for tab in list(self._pages):
            if len(self._pages) <= 1:
                break
            meta = self._meta.get(tab, {})
            chats = self._chats_of(tab)
            if chats & running or tab == self._view_pin:
                continue
            if tab == self.agent_tab and self.session_id in running:
                continue
            idle = now - meta.get("used", now)
            extra = meta.get("chat") is not None and tab not in last_tabs  # opened by a chat that has moved on
            limit = TAB_GRACE if extra else TAB_IDLE
            if idle < limit:
                continue
            meta["swept"] = "swept"
            self._drop(tab)
            closed.append(tab)
        return closed

    @staticmethod
    async def _close_quietly(page: Page) -> None:
        with contextlib.suppress(Exception):
            await page.close()

    async def _sync_tabs(self) -> None:
        """Re-read the browser's real tab list: tabs opened or closed outside the agent are picked up here."""
        if not self._ctx:
            return
        with contextlib.suppress(Exception):
            for p in list(self._ctx.pages):
                if p not in self._ids:
                    await self._register(p)
        for p in list(self._ids):
            if self._usable(p) is None:
                self._on_close(p)
        if self.agent_tab not in self._pages:
            self.agent_tab = next(reversed(self._pages), None) if self._pages else None

    async def tabs_info(self) -> list[dict]:
        await self._sync_tabs()
        now = time.monotonic()

        async def refresh(tab: str, page: Page) -> None:
            m = self._meta.get(tab)
            if m is None:
                return
            url = page.url
            if url != m["url"] or now - m["checked"] > TAB_REFRESH:
                with contextlib.suppress(Exception):
                    data = await asyncio.wait_for(page.evaluate(TAB_JS), 0.5)
                    m.update(title=data["title"], icon=data["icon"], ready=data["ready"])
                m["url"], m["checked"] = url, now

        await asyncio.gather(*(refresh(t, p) for t, p in list(self._pages.items())), return_exceptions=True)
        out = []
        for tab, page in list(self._pages.items()):
            m = self._meta.get(tab, {})
            out.append(
                {
                    "id": tab,
                    "url": page.url,
                    "title": m.get("title", ""),
                    "icon": m.get("icon", ""),
                    "loading": m.get("ready") == "loading",
                    "agent": tab == self.agent_tab,
                    "viewing": tab == self.view_id,
                    "opener": m.get("opener"),
                    "chat": m.get("chat"),
                }
            )
        return out

    def drain_events(self, tabs: list[dict] | None = None) -> list[str]:
        """Things that happened to tabs since the agent last looked, as plain sentences."""
        by_id = {t["id"]: t for t in tabs or []}
        lines = []
        for e in self._events:
            if e["kind"] == "opened":
                t = by_id.get(e["tab"], {})
                opener = f" by {t['opener']}" if t.get("opener") else ""
                lines.append(
                    f"New tab {e['tab']} opened{opener}: {t.get('title') or t.get('url') or 'loading'}. You were not switched to it; use browser_tab_switch to work in it."
                )
            elif e["kind"] == "closed":
                lines.append(f"Tab {e['tab']} ({e['label'][:50]}) was closed.")
            elif e["kind"] == "swept":
                lines.append(f"Tab {e['tab']} ({e['label'][:50]}) was closed because no running chat was using it.")
            else:
                lines.append(f"Tab {e['tab']} ({e['label'][:50]}) was closed to stay under {MAX_TABS} tabs.")
        self._events.clear()
        return lines

    async def tab_header(self) -> str:
        """What the agent is told about its tabs at the top of every browser result."""
        tabs = await self.tabs_info()
        rows = []
        for t in tabs:
            u = urlparse(t["url"])
            where = (u.netloc + u.path.rstrip("/"))[:46] if u.netloc else t["url"][:46]
            rows.append(f"{'→' if t['agent'] else ' '}{t['id']} {(t['title'] or where)[:44]} · {where}")
        header = f"Tabs ({len(tabs)}; you are working in {self.agent_tab or 'none'}):\n" + "\n".join(rows)
        events = self.drain_events(tabs)
        return header + ("\n" + "\n".join(events) if events else "")

    def bind_session(self, session_id: int | None) -> None:
        """A chat's tool call is starting: new tabs belong to it, and it resumes in the tab it last used."""
        if session_id is not None and session_id != self.session_id:
            wanted = self._chat_tab.get(session_id)
            if wanted in self._pages:
                self.agent_tab = wanted
        self.session_id = session_id

    def _set_agent(self, tab: str) -> None:
        self.agent_tab = tab
        self._used(tab)
        if tab in self._recent:
            self._recent.remove(tab)
        self._recent.append(tab)
        if self.session_id is not None:
            self._chat_tab[self.session_id] = tab

    def _need(self, tab: str) -> Page:
        page = self._usable(self._pages.get(tab))
        if page is None:
            raise ValueError(f"There is no tab {tab}. Open tabs: {', '.join(self._pages) or 'none'}.")
        return page

    async def tab_new(self, url: str | None = None) -> str:
        await self.page()
        self._creating = True
        try:
            page = await self._ctx.new_page()  # type: ignore[union-attr]
            tab = await self._register(page)
        finally:
            self._creating = False
        if tab is None:
            raise RuntimeError("Could not open a tab.")
        self._set_agent(tab)
        if url:
            await self.goto(url)
        return tab

    @contextlib.asynccontextmanager
    async def scratch(self):
        """A throwaway tab for background work (web search, scraping), in the same real browser: same fingerprint, same
        sign-ins, same aged profile. It is not listed as a tab, never becomes the agent's tab, produces no "new tab" notice and
        is closed afterwards. At most three at a time."""
        async with self._scratch_slots:
            await self.page()  # starts the browser if it is not running; the agent's own tab is left as it was
            self._scratch_opening += 1
            try:
                page = await self._ctx.new_page()  # type: ignore[union-attr]
                self._scratch.add(page)
            finally:
                self._scratch_opening -= 1
            try:
                yield page
            finally:
                self._scratch.discard(page)
                with contextlib.suppress(Exception):
                    await page.close()
                self.touch()

    async def tab_switch(self, tab: str) -> None:
        self._need(tab)
        self._set_agent(tab)
        self.touch()

    async def tab_close(self, tab: str) -> None:
        page = self._need(tab)
        if len(self._pages) <= 1:
            raise ValueError("That is the only tab. Navigate it, or open another tab first.")
        await page.close()
        await self._sync_tabs()

    def set_view(self, tab: str | None) -> None:
        """Choose which tab the dashboard shows. Picking the agent's own tab (or none) follows the agent again."""
        if tab is None or tab == self.agent_tab:
            self._view_pin = None
        else:
            self._need(tab)
            self._view_pin = tab

    # ---------- connecting ----------

    async def _connect_cdp(self) -> Page:
        """Attach to the real browser. Raises (caught by page()) when the endpoint is dead."""
        if self._browser is None or not self._browser.is_connected():
            if self._browser is not None:
                with contextlib.suppress(Exception):
                    await self._browser.close()  # disconnect only; the browser keeps running
            if self._pw is None:
                self._pw = await async_playwright().start()
            self._browser = await asyncio.wait_for(
                self._pw.chromium.connect_over_cdp(settings.browser_cdp_url), timeout=CDP_CONNECT_TIMEOUT
            )
            await container.ensure_screen()
            ctx = self._browser.contexts[0] if self._browser.contexts else await self._browser.new_context()
            self._reset_tabs()
            self._ctx = ctx
        self._hook(self._ctx)
        await self._sync_tabs()
        if self._agent_page() is None:
            self._creating = True
            try:
                page = await self._ctx.new_page()
                tab = await self._register(page)
            finally:
                self._creating = False
            if tab:
                self._set_agent(tab)
        page = self._agent_page()
        if page is None:
            raise RuntimeError("no usable tab")
        await self._sync_viewport(page)
        return page

    def _reset_tabs(self) -> None:
        self._pages.clear()
        self._ids.clear()
        self._meta.clear()
        self._recent.clear()
        self._hooked.clear()
        self.agent_tab = self._view_pin = None

    async def _sync_viewport(self, page: Page | None = None) -> None:
        """Over CDP the window size is the browser's own, not ours: track it so coordinates stay true."""
        page = page or self._view_page() or self._agent_page()
        if page is None:
            return
        size = page.viewport_size
        if not size:
            with contextlib.suppress(Exception):
                size = await page.evaluate("() => ({width: innerWidth, height: innerHeight})")
        if size:
            self.viewport = {"width": int(size["width"]), "height": int(size["height"])}

    async def _try_real(self, start: bool) -> Page | None:
        """Attach to the browser container, starting it when it is not running. None when that is not possible now.

        ``start`` means the agent is acting, which may start the container; a passive look never starts anything.
        """
        try:
            page = await self._connect_cdp()
            self._running = True
            return page
        except Exception:
            self._cdp_passive = not start
            self._cdp_dead_until = time.monotonic() + (CDP_RETRY_COOLDOWN if start else PASSIVE_RETRY)
        if not start:
            return None
        if time.monotonic() < self._spawn_dead_until:
            raise RuntimeError(f"The agent browser could not start a moment ago: {self._start_error}")
        try:
            await container.start()
            page = await self._connect_cdp()
            self._running = True
            return page
        except Exception as exc:
            # Docker down, image missing, port taken. Do not pay the start timeout on every action: retry once a minute.
            self._start_error = str(exc) or type(exc).__name__
            self._spawn_dead_until = time.monotonic() + SPAWN_RETRY_COOLDOWN
            raise RuntimeError(f"The agent browser could not start: {self._start_error}") from exc

    async def _acquire(self, start: bool) -> Page | None:
        # A cooldown set by the viewer never blocks an explicit start: that viewer refreshes every second and would
        # otherwise keep the agent locked out for ever.
        if not self.cdp and (start or not self._cdp_passive or time.monotonic() >= self._cdp_dead_until):
            page = await self._try_real(start)
            if page is not None:
                return page
        page = self._agent_page()
        if page:
            return page
        if self._ctx and self.cdp:
            await self._sync_tabs()  # the agent's tab may have been closed under us
            return self._agent_page()
        return None

    async def page(self, *, start: bool = True) -> Page | None:
        """The agent's page. With start=False this never launches anything and may return None."""
        async with self._lock:
            page = await self._acquire(start)
            if page is not None and start:
                self.touch()
                self._used(self.agent_tab)
                if self.session_id is not None and self.agent_tab:
                    self._chat_tab[self.session_id] = self.agent_tab  # a chat that inherited the tab now works in it
            return page

    # ---------- lifecycle for the dashboard ----------

    def status(self) -> dict:
        running = self.cdp or container.port_open()
        page = self._agent_page()
        return {
            "started": running,
            "running": running,
            "url": page.url if page else "",
            "human_in_control": self.human_in_control,
            "viewport": self.viewport,
            "where": "docker",
            "container": container.NAME,
            "mode": "cdp" if self.cdp else "idle",
            "tabs": len(self._pages),
            "agent_tab": self.agent_tab,
            "idle_for_s": int(time.monotonic() - self.last_activity),
            "idle_minutes": browser_settings.idle_minutes(),
        }

    async def start(self) -> dict:
        self._spawn_dead_until = 0.0  # an explicit Start always tries again
        await self.page(start=True)
        return self.status()

    async def stop(self) -> dict:
        """Remove the browser container (its profile and sign-ins stay on disk). The next agent action starts it again."""
        async with self._lock:
            if self._browser is not None:
                with contextlib.suppress(Exception):
                    await self._browser.close()
            if self._pw:
                with contextlib.suppress(Exception):
                    await self._pw.stop()
            self._browser = self._ctx = self._pw = None
            self._reset_tabs()
            await container.stop()
            self._running = False
            self.human_in_control = False
            self._cdp_dead_until = time.monotonic() + 1.0
        return self.status()

    async def restart(self) -> dict:
        await self.stop()
        self._cdp_dead_until = 0.0
        return await self.start()

    async def watchdog(self) -> None:
        """Remove the browser container after it has sat unused for the configured number of minutes."""
        while True:
            await asyncio.sleep(30)
            with contextlib.suppress(Exception):
                self.sweep_tabs()
            minutes = browser_settings.idle_minutes()
            if minutes <= 0 or self.human_in_control or self.busy():
                continue
            if (self._ctx or self._running) and time.monotonic() - self.last_activity >= minutes * 60:
                with contextlib.suppress(Exception):
                    await self.stop()

    # ---------- looking and acting ----------

    async def _target(self, view: bool) -> Page:
        page = await self.page()
        assert page is not None
        return (self._view_page() or page) if view else page

    async def set_viewport(self, width: int, height: int) -> None:
        """The dashboard's size never resizes the real browser (its window fills the container's screen); just keep
        our notion of the page's size current so clicks map correctly."""
        if self.cdp:
            await self._sync_viewport()

    _REF = re.compile(r'^\[data-sx="(\d+)"\]$')

    async def _locator(self, selector: str):
        """A locator in the frame the element number came from: numbers past the page's own belong to a child frame."""
        page = await self.page()
        m = self._REF.match(selector)
        frame = self._frame_of.get(int(m.group(1))) if m else None
        return (frame or page).locator(selector)

    async def _mark(self, selector: str, kind: str) -> None:
        with contextlib.suppress(Exception):
            box = await (await self._locator(selector)).first.bounding_box(timeout=1500)
            if box:
                self.cursor = {
                    "x": (box["x"] + box["width"] / 2) / self.viewport["width"],
                    "y": (box["y"] + box["height"] / 2) / self.viewport["height"],
                    "kind": kind,
                    "t": time.time(),
                }

    async def _travel(self, page: Page, x: float, y: float) -> None:
        """Move the pointer the way a hand would: interpolated steps and a short settle, so a click never teleports.

        Playwright's ``steps=`` emits real intermediate mouse events over CDP, which is the whole point: a jump from the
        last cursor position straight onto the target is a machine rhythm, however clean the fingerprint is.
        """
        with contextlib.suppress(Exception):
            await page.mouse.move(x, y, steps=random.randint(8, 22))
            await asyncio.sleep(random.uniform(0.04, 0.12))

    async def _box_center(self, page: Page, selector: str) -> tuple[float, float] | None:
        """A point inside the element's middle half (people rarely hit dead centre), or None if it has no box."""
        with contextlib.suppress(Exception):
            box = await (await self._locator(selector)).first.bounding_box(timeout=1500)
            if box:
                return (
                    box["x"] + box["width"] * random.uniform(0.35, 0.65),
                    box["y"] + box["height"] * random.uniform(0.35, 0.65),
                )
        return None

    async def frame(self, quality: int = 60) -> tuple[bytes, str, str] | None:
        """A screenshot of the tab being viewed, or None when no browser is running. Never starts one."""
        page = await self.page(start=False)
        if page is None:
            return None
        view = self._view_page() or page
        if self.cdp:
            with contextlib.suppress(Exception):
                await self._sync_viewport(view)  # the window may be resized at any time
        jpeg = await view.screenshot(type="jpeg", quality=quality)
        return jpeg, view.url, await view.title()

    async def snapshot(self) -> dict:
        page = await self.page()
        assert page is not None
        data = None
        for attempt in range(3):
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("domcontentloaded", timeout=5000)
            try:
                data = await page.evaluate(SNAPSHOT_JS, SNAPSHOT_LIMIT)
                break
            except Exception as exc:  # a click that navigated: the old page's context is gone mid-read (chat 6)
                if attempt == 2 or not _navigating(exc):
                    raise
                await asyncio.sleep(0.6)
        data["url"], data["title"], data["tab"] = page.url, await page.title(), self.agent_tab
        data["frames"] = await self._frames(page, len(data["elements"]))
        return data

    async def _frames(self, page: Page, base: int) -> list[dict]:
        """Visible child frames (an embedded sign-in, a captcha, an editor), listed after the page with numbers that carry
        on from the page's. Each number remembers its frame, so a click or typing goes there. Tiny frames (trackers) and
        frames off screen are skipped; a frame that will not answer is left out rather than failing the look."""
        self._frame_of = {}
        out: list[dict] = []
        frames = page.frames[1:]

        async def box_of(frame):
            handle = await frame.frame_element()
            return await handle.bounding_box()

        # Where each frame sits, all at once and briefly: LinkedIn's hidden tracker frames took up to 6.8 s each to
        # answer, one after another, on every look (docs/44). A frame that does not answer in time is skipped this time.
        boxes = await asyncio.gather(
            *(asyncio.wait_for(box_of(f), FRAME_BOX_TIMEOUT) for f in frames), return_exceptions=True
        )
        for frame, box in zip(frames, boxes, strict=True):
            if len(out) >= 4:
                break
            if isinstance(box, BaseException) or not box or box["width"] < 40 or box["height"] < 40:
                continue
            if box["y"] + box["height"] < 0 or box["y"] > self.viewport["height"]:
                continue
            try:
                data = await asyncio.wait_for(frame.evaluate(SNAPSHOT_JS, {"limit": 60, "base": base, "text": 1500}), 4)
            except Exception:  # noqa: BLE001 — detached, navigating or cross-process and slow: skip it this time
                continue
            if not data["elements"] and not data["text"].strip():
                continue
            for e in data["elements"]:
                self._frame_of[e["n"]] = frame
            base += len(data["elements"])
            host = urlparse(frame.url).netloc or frame.url[:60]
            out.append({"host": host, "url": frame.url, "elements": data["elements"], "text": data["text"]})
        return out

    async def goto(self, url: str, view: bool = False) -> None:
        page = await self._target(view)
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)

    async def find(self, name: str, role: str | None = None, nth: int | None = None, skip: str | None = None) -> dict:
        """The control named ``name`` (optionally of one role), marked for the next action. Never renumbers the listing,
        so refs from the last look stay valid: that is what lets one browser_act mix numbers and names.

        Returns {ok, label, role, how, n} or {ok: False, error, matches?}."""
        page = await self.page()
        return await page.evaluate(FIND_JS, {"name": name, "role": role or "", "nth": nth or 0, "skip": skip or ""})

    @staticmethod
    def selector(ref: int | None = None) -> str:
        return f'[data-sx="{ref}"]' if ref is not None else '[data-sxq="1"]'

    async def click_ref(self, ref: int) -> str:
        return await self.click_at_selector(self.selector(ref))

    async def click_at_selector(self, sel: str, timeout: float = 5000) -> str:
        page = await self.page()
        loc = await self._locator(sel)
        label = (await loc.first.inner_text(timeout=3000)).strip() if await loc.count() else ""
        await self._mark(sel, "click")
        # Approach the target, then let click() land it: locator.click keeps Playwright's actionability checks (visible,
        # stable, receives events), so realism never costs reliability.
        if (approach := await self._box_center(page, sel)) is not None:
            await self._travel(page, *approach)
        await loc.first.click(timeout=timeout)
        return label

    async def label_of(self, ref: int) -> str:
        await self.page()
        loc = await self._locator(self.selector(ref))
        if not await loc.count():
            return ""
        return await loc.first.evaluate("e => (e.getAttribute('aria-label') || e.innerText || e.value || '').trim()")

    async def type_ref(self, ref: int, text: str, submit: bool, append: bool = False) -> None:
        await self.type_at_selector(self.selector(ref), text, submit, append)

    async def type_at_selector(self, sel: str, text: str, submit: bool, append: bool = False) -> None:
        page = await self.page()
        loc = (await self._locator(sel)).first
        await self._mark(sel, "type")
        if await loc.evaluate(
            "e => e.tagName === 'SELECT'"
        ):  # a dropdown: choose the option whose text (or value) matches
            try:
                await loc.select_option(label=text, timeout=3000)
            except Exception:  # noqa: BLE001
                await loc.select_option(value=text, timeout=3000)
            return
        if await loc.evaluate("e => ['date','time','datetime-local','month','color','range'].includes(e.type)"):
            await loc.fill(text, timeout=3000)  # typing into these follows the locale's field order; fill takes ISO
            return
        if (approach := await self._box_center(page, sel)) is not None:
            await self._travel(page, *approach)  # reach the field like a hand before typing into it
        await loc.click(timeout=5000)
        if not append:
            # Typing a value means "this field should say X": a quantity box that starts at 1 must not become 14
            # (web benchmark, c-mail: a dozen calls spent fighting a prefilled field). Rich editors (contenteditable,
            # the composer on most social sites) have no value to fill, so select what is there and type over it.
            if await loc.evaluate("e => 'value' in e && e.tagName !== 'BUTTON'"):
                await loc.fill("", timeout=3000)
            elif await loc.evaluate("e => e.isContentEditable && e.innerText.trim() !== ''"):
                await page.keyboard.press("ControlOrMeta+a")
                await page.keyboard.press("Backspace")
        # Real keystrokes (trusted events over CDP) with a human-ish cadence, not an instant fill().
        await page.keyboard.type(text, delay=random.randint(25, 70))
        if submit:
            await page.keyboard.press("Enter")

    async def press(self, key: str, view: bool = False, times: int = 1) -> None:
        page = await self._target(view)
        for i in range(max(1, min(int(times), 20))):
            if i:
                await asyncio.sleep(random.uniform(0.06, 0.18))  # a finger tapping a key, not a burst
            await page.keyboard.press(key)

    async def scroll(self, dy: int, view: bool = False) -> dict:
        """Scroll in a few uneven flicks with pauses, not one exact jump of ``dy`` pixels.

        The wheel goes where the pointer is, so the pointer first moves over the thing that scrolls (an inner container on
        LinkedIn, the open dialog, else the page). If the position did not move and there is room, scroll it directly.
        Returns {before, pos, height, view, inner, moved}."""
        page = await self._target(view)
        if view:  # the owner in the live view: the wheel goes where their pointer is, as in any browser
            await page.mouse.wheel(0, int(dy))
            return {}
        start = await page.evaluate(SCROLL_JS, 0)
        await self._travel(page, start["x"], start["y"])
        sign = -1 if dy < 0 else 1
        left = abs(int(dy))
        while left:
            step = left if left <= 120 else min(left, random.randint(220, 620))  # a flick has a natural size
            await page.mouse.wheel(0, sign * step)
            left -= step
            if left:
                await asyncio.sleep(random.uniform(0.06, 0.2))
        await asyncio.sleep(0.15)
        end = await page.evaluate(SCROLL_JS, 0)
        room = start["pos"] > 0 if dy < 0 else start["pos"] + start["view"] < start["height"] - 2
        if end["pos"] == start["pos"] and room:
            end = await page.evaluate(SCROLL_JS, int(dy))
        return {**end, "before": start["pos"], "moved": end["pos"] != start["pos"]}

    async def link_of(self, selector: str) -> str:
        """The absolute address an element points at (a link's href, a frame's or image's src), or ""."""
        loc = (await self._locator(selector)).first
        return await loc.evaluate(
            "e => { const a = e.closest('a[href]'); return (a && a.href) || e.href || e.src || e.getAttribute('data-href') || ''; }"
        )

    async def fetch(self, url: str, limit: int) -> tuple[bytes, str, str]:
        """GET `url` with this browser's own cookies (so a file behind a sign-in comes down), as (body, content type,
        filename from Content-Disposition or "")."""
        page = await self.page()
        res = await page.context.request.get(url, timeout=60000, max_redirects=10)
        if not res.ok:
            raise ValueError(f"the site answered {res.status} {res.status_text}")
        size = int(res.headers.get("content-length") or 0)
        if size > limit:
            raise ValueError(f"the file is {size // 1_000_000} MB, over the {limit // 1_000_000} MB limit")
        body = await res.body()
        if len(body) > limit:
            raise ValueError(f"the file is over the {limit // 1_000_000} MB limit")
        disposition = res.headers.get("content-disposition", "")
        name = ""
        if m := re.search(r"filename\*=(?:UTF-8'')?([^;]+)|filename=\"?([^\";]+)", disposition, re.I):
            name = unquote((m.group(1) or m.group(2) or "").strip())
        return body, res.headers.get("content-type", "").split(";")[0], name

    async def click_for_download(self, selector: str, dest_dir: str) -> tuple[str, str]:
        """Click a control that starts a download (no link behind it) and save the file; (path, suggested name)."""
        page = await self.page()
        async with page.expect_download(timeout=30000) as info:
            await self.click_at_selector(selector)
        download = await info.value
        name = download.suggested_filename or "download"
        path = str(Path(dest_dir) / name)
        await download.save_as(path)
        return path, name

    async def screenshot(self) -> bytes:
        """The agent's tab as she would see it: the visible viewport, PNG."""
        return await (await self.page()).screenshot(type="png")

    async def exists(self, selector: str) -> bool:
        with contextlib.suppress(Exception):
            return await (await self._locator(selector)).count() > 0
        return False

    async def has_text(self, text: str) -> bool:
        """Whether the page's text contains ``text`` (any case), anywhere on the page, not only on screen: for waiting on
        a toast or a confirmation without reading the whole page each time (docs/40 option 3)."""
        page = await self.page()
        with contextlib.suppress(Exception):
            return bool(
                await page.evaluate(
                    "t => (document.body ? document.body.innerText : '').toLowerCase().includes(t.toLowerCase())", text
                )
            )
        return False

    async def settle(self, seconds: float = 1.5) -> None:
        """Let a page that is still loading finish drawing before trying a control again."""
        page = await self.page()
        with contextlib.suppress(Exception):
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
        await asyncio.sleep(seconds)

    async def click_at(self, x: float, y: float) -> None:
        page = await self._target(True)
        px, py = x * self.viewport["width"], y * self.viewport["height"]
        await self._travel(page, px, py)
        await page.mouse.click(px, py)

    async def type_text(self, text: str) -> None:
        await (await self._target(True)).keyboard.type(text)

    async def close(self) -> None:
        """The backend is shutting down: disconnect. The container keeps running; the next backend re-attaches."""
        if self._browser is not None:
            with contextlib.suppress(Exception):
                await self._browser.close()
        if self._pw:
            await self._pw.stop()


browser = BrowserManager()
