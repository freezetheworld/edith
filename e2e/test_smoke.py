import httpx
import pytest
from conftest import WEB
from sqlmodel import Session, select

API = "http://127.0.0.1:4000/api/v1"

TABLE = """Here are the results:

| Name | Role | Pay | Link |
|:-----|:-----|----:|:-----|
| Alice | Dev | $120k | [Acme](https://acme.io) |
| Bob | Lead | $95,000 | [Beta](https://beta.io) |
| Cara | Dev | $9k | [Gamma](https://gamma.io) |

```json
{"ok": true, "items": [1, 2, {"deep": "value"}]}
```
"""


@pytest.fixture
def seeded_chat():
    """A chat with a table and a JSON block in it, written straight to the database (no model involved)."""
    from app.foundation.db import engine
    from app.foundation.models import AgentMessage, AgentSession

    with Session(engine) as s:
        chat = AgentSession(title="e2e table", title_set=True)
        s.add(chat)
        s.commit()
        s.refresh(chat)
        s.add(AgentMessage(session_id=chat.id, kind="user", content="show me a table"))
        s.add(AgentMessage(session_id=chat.id, kind="assistant", content=TABLE))
        s.commit()
        chat_id = chat.id
    yield chat_id
    with Session(engine) as s:
        for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == chat_id)).all():
            s.delete(m)
        s.flush()
        s.delete(s.get(AgentSession, chat_id))
        s.commit()


def test_root_opens_the_agent(page):
    page.goto(WEB + "/")
    page.wait_for_url("**/agent")
    assert page.get_by_role("link", name="Sanctuary").is_visible()
    assert "Agent" in page.title()


def test_slash_menu_completes_commands(page):
    page.goto(WEB + "/agent#new")
    box = page.get_by_label("Message the agent")
    box.fill("/")
    page.get_by_role("listbox", name="Commands").wait_for()
    box.fill("/goa")
    box.press("Tab")
    assert box.input_value() == "/goal "


def test_commands_without_a_model_remember_and_forget(page):
    page.goto(WEB + "/agent#new")
    box = page.get_by_label("Message the agent")
    box.fill("/remember e2e marker fact")
    box.press("Enter")
    page.get_by_text("Remembered: e2e marker fact").wait_for()
    mems = httpx.get(f"{API}/memories").json()["data"]
    mine = [m for m in mems if m["text"] == "e2e marker fact"]
    assert mine
    for m in mine:
        httpx.delete(f"{API}/memories/{m['id']}")
    chats = httpx.get(f"{API}/agent/sessions").json()["data"]
    for c in chats:
        if c["title"].startswith("/remember e2e"):
            httpx.delete(f"{API}/agent/sessions/{c['id']}")


def test_palette_navigates(page):
    page.goto(WEB + "/agent")
    page.get_by_role("button", name="Search…").wait_for()
    page.wait_for_timeout(800)  # the shortcut listener attaches after hydration
    page.keyboard.press("Control+k")
    page.get_by_label("Search everything").fill("providers")
    page.get_by_role("option", name="AI providers").first.wait_for()
    page.keyboard.press("Enter")
    page.wait_for_url("**/settings/ai-providers")


def test_theme_switch(page):
    page.goto(WEB + "/agent")
    page.get_by_role("button", name="Account menu").click()
    page.get_by_role("menuitemradio", name="Light").click()
    assert page.evaluate("!document.documentElement.classList.contains('dark')")
    page.get_by_role("button", name="Account menu").click()
    page.get_by_role("menuitemradio", name="Dark").click()
    assert page.evaluate("document.documentElement.classList.contains('dark')")


def test_table_view_modes_sort_filter_and_copy(page, seeded_chat):
    page.goto(f"{WEB}/agent#chat-{seeded_chat}")
    table = page.locator("table")
    table.wait_for()
    # numeric column sorts by value, not text: $9k < $95,000 < $120k
    page.get_by_role("button", name="Pay").click()
    names = [c.inner_text() for c in table.locator("tbody tr td:first-child").all()]
    assert names == ["Cara", "Bob", "Alice"]
    page.get_by_role("button", name="Pay").click()
    assert [c.inner_text() for c in table.locator("tbody tr td:first-child").all()] == ["Alice", "Bob", "Cara"]
    # cards and markdown views
    page.get_by_role("radio", name="Cards").click()
    assert page.locator("dl").first.is_visible() and not table.is_visible()
    page.get_by_role("radio", name="Markdown").click()
    assert "| Name | Role | Pay | Link |" in page.locator("pre").first.inner_text()
    page.get_by_role("radio", name="Table").click()
    # copy as CSV keeps the link address
    page.get_by_role("button", name="Copy as").click()
    page.get_by_role("menuitem", name="CSV").click()
    csv = page.evaluate("navigator.clipboard.readText()")
    assert csv.startswith("Name,Role,Pay,Link") and "Acme (https://acme.io)" in csv


def test_json_block_has_tree_view(page, seeded_chat):
    page.goto(f"{WEB}/agent#chat-{seeded_chat}")
    page.get_by_role("radio", name="Tree").click()
    assert page.get_by_text("items").first.is_visible()


def test_vault_create_edit_history_delete(page):
    path = "notes/e2e-check.md"
    page.goto(WEB + "/settings/vault")
    page.get_by_role("button", name="New file").click()
    page.get_by_label("New file path").fill(path)
    page.get_by_role("button", name="Add", exact=True).click()
    page.get_by_label("File contents").wait_for()
    page.get_by_label("File contents").fill("# E2E\n\nhello vault")
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_text("Saved", exact=True).first.wait_for()
    page.get_by_role("radio", name="History").click()
    assert page.get_by_text("Update " + path).first.is_visible()
    assert httpx.get(f"{API}/vault/file", params={"path": path}).json()["data"]["content"].endswith("hello vault")
    httpx.delete(f"{API}/vault/file", params={"path": path})


def test_no_horizontal_scroll_on_a_phone(browser):
    ctx = browser.new_context(viewport={"width": 390, "height": 800})
    pg = ctx.new_page()
    pg.goto(WEB + "/agent")
    pg.wait_for_timeout(1500)
    assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    ctx.close()


def test_chat_menu_projects_pin_drag_and_delete(page):
    """Right-click menus (no buttons), projects with instructions, drag a chat onto a project, delete with confirmation."""
    ids = [httpx.post(f"{API}/agent/sessions", json={}).json()["data"]["id"] for _ in range(2)]
    for i, title in zip(ids, ["E2E first", "E2E second"], strict=True):
        httpx.patch(f"{API}/agent/sessions/{i}", json={"title": title})
    projects: list[int] = []
    try:
        page.goto(WEB + "/agent#new")
        row = page.get_by_role("button", name="E2E first")
        row.wait_for()
        assert page.get_by_role("button", name="Chat options").count() == 0  # right-click only
        row.click(button="right")
        assert [e.inner_text() for e in page.get_by_role("menuitem").all()] == ["Pin to top", "Rename", "Move to project", "Delete chat"]
        page.get_by_role("menuitem", name="Pin to top").click()
        page.get_by_role("region", name="Pinned").wait_for()
        # create a project from the menu; the chat moves into it
        page.get_by_role("button", name="E2E second").click(button="right")
        page.get_by_role("menuitem", name="Move to project").hover()
        page.get_by_role("menuitem", name="New project…").click()
        page.get_by_placeholder("e.g. Job hunt").fill("E2E project")
        page.get_by_role("button", name="Create project").click()
        project_row = page.get_by_role("button", name="E2E project")
        project_row.wait_for()
        projects = [p["id"] for p in httpx.get(f"{API}/projects").json()["data"] if p["name"] == "E2E project"]
        page.wait_for_timeout(600)
        assert httpx.get(f"{API}/agent/sessions/{ids[1]}").json()["data"]["project_id"] == projects[0]
        # drag the other chat onto the project
        page.get_by_role("button", name="E2E first").drag_to(project_row)
        page.wait_for_timeout(800)
        assert httpx.get(f"{API}/agent/sessions/{ids[0]}").json()["data"]["project_id"] == projects[0]
        # delete one through the menu and its confirmation
        page.get_by_role("button", name="E2E second").click(button="right")
        page.get_by_role("menuitem", name="Delete chat").click()
        page.get_by_role("button", name="Delete chat").last.click()
        page.wait_for_timeout(800)
        assert httpx.get(f"{API}/agent/sessions/{ids[1]}").status_code == 404
    finally:
        for i in ids:
            httpx.delete(f"{API}/agent/sessions/{i}")
        for p in projects:
            httpx.delete(f"{API}/projects/{p}")


@pytest.mark.parametrize("height", [760, 900, 1300])
def test_message_box_stays_pinned_to_the_bottom(browser, height):
    """A short or empty chat must not leave the message box floating mid-page."""
    chat_id = httpx.post(f"{API}/agent/sessions", json={}).json()["data"]["id"]
    ctx = browser.new_context(viewport={"width": 1500, "height": height})
    pg = ctx.new_page()
    try:
        for hash_ in (f"#chat-{chat_id}", "#new"):
            pg.goto(WEB + "/agent" + hash_)
            pg.get_by_label("Message the agent").wait_for()
            pg.wait_for_timeout(700)
            form = pg.get_by_label("Message the agent").locator("xpath=ancestor::form").bounding_box()
            panel = pg.get_by_role("complementary", name="Chats").bounding_box()
            gap = (panel["y"] + panel["height"]) - (form["y"] + form["height"])
            assert 0 <= gap <= 24, f"message box is {gap:.0f}px above the bottom on {hash_} at height {height}"
    finally:
        ctx.close()
        httpx.delete(f"{API}/agent/sessions/{chat_id}")


def test_menu_replaces_the_navbar_and_closes_every_way(page):
    page.goto(WEB + "/agent")
    page.get_by_role("button", name="Open menu").wait_for()
    page.wait_for_timeout(800)
    bar = page.locator("header").first.locator("xpath=./div")
    panel = page.locator("#mega-menu")
    opacity = lambda loc: loc.evaluate("e => getComputedStyle(e).opacity")  # noqa: E731
    assert opacity(bar) == "1" and opacity(panel) == "0"
    page.get_by_role("button", name="Open menu").click()
    page.wait_for_timeout(900)
    assert opacity(bar) == "0" and opacity(panel) == "1"  # the navbar is hidden while the menu is open
    assert page.locator("header").first.evaluate("e => e.inert")
    assert panel.get_by_role("link", name="Vault").is_visible()
    page.keyboard.press("Escape")
    page.wait_for_timeout(900)
    assert opacity(bar) == "1" and opacity(panel) == "0"
    page.get_by_role("button", name="Open menu").click()
    page.wait_for_timeout(800)
    page.get_by_role("link", name="Vault").click()
    page.wait_for_url("**/settings/vault")
    page.wait_for_timeout(700)
    assert opacity(panel) == "0"


def test_monitor_rail_opens_each_report_in_a_modal_and_greys_out_the_rest(page):
    page.goto(WEB + "/agent")
    rail = page.get_by_role("complementary", name="Monitoring")
    rail.wait_for()
    assert rail.bounding_box()["x"] == 0 and rail.bounding_box()["width"] < 70  # icons only, left of everything
    for label in ("System status", "Agent report", "Tool calls", "AI usage", "AI cost", "Approvals", "Errors"):
        rail.get_by_role("button", name=label, exact=True).click()
        dialog = page.get_by_role("dialog").last
        dialog.wait_for()
        assert label in dialog.inner_text()
        page.keyboard.press("Escape")
        page.wait_for_timeout(450)
    for label in ("Schedules", "Alerts", "Budgets", "Server logs"):
        grey = rail.get_by_role("button", name=f"{label} (not available yet)", exact=True)
        assert grey.get_attribute("aria-disabled") == "true"
        grey.click(force=True)
    page.wait_for_timeout(400)
    assert page.locator('[data-slot="dialog-popup"]').count() == 0  # greyed items never open anything (the closed menu panel is not a dialog popup)


def test_model_picker_lists_every_providers_models(page):
    page.goto(WEB + "/agent#new")
    page.get_by_role("button", name="Model:", exact=False).click()
    search = page.get_by_label("Search models")
    search.wait_for()
    providers = httpx.get(f"{API}/providers").json()["data"]
    for p in providers:
        assert page.get_by_role("region", name=p["name"]).count() == 1  # a section per provider, not one field to type in
    assert page.get_by_label("Use another model name").is_visible()


def test_provider_form_offers_a_model_list_and_price_fields(page):
    page.goto(WEB + "/settings/ai-providers")
    page.get_by_role("button", name="Edit").first.click()
    assert page.get_by_label("Default model").is_visible()
    assert page.get_by_placeholder("USD per 1M tokens").count() == 2


TABS = {
    "tabs": [
        {"id": "t1", "url": "https://www.google.com/search?q=x", "title": "x - Google Search", "icon": "", "loading": False, "agent": False, "viewing": False, "opener": None, "chat": None},
        {"id": "t2", "url": "https://www.linkedin.com/jobs", "title": "Jobs | LinkedIn", "icon": "", "loading": True, "agent": True, "viewing": True, "opener": "t1", "chat": None},
        {"id": "t3", "url": "https://acme.io/careers", "title": "Acme careers", "icon": "", "loading": False, "agent": False, "viewing": False, "opener": "t2", "chat": None},
    ],
    "agent": "t2",
    "view": "t2",
}
META = {"url": "https://www.linkedin.com/jobs", "title": "Jobs | LinkedIn", "tab": "t2", "control": False, "mode": "cdp", "window": "visible", "window_wanted": "hidden", "window_mismatch": True, "cursor": None, "w": 800, "h": 600}


@pytest.fixture
def stage(page):
    """A chat with the browser panel open, talking to a pretend browser stream (so no real browser is needed)."""
    import json

    chat_id = httpx.post(f"{API}/agent/sessions", json={}).json()["data"]["id"]
    sent: list[dict] = []
    fake: dict = {}

    def handle(ws):
        fake["ws"] = ws
        ws.on_message(lambda m: sent.append(json.loads(m)))

    page.route_web_socket("**/api/v1/browser/stream", handle)
    page.goto(f"{WEB}/agent#chat-{chat_id}")
    page.get_by_role("button", name="Show browser").click()
    page.wait_for_function("true")
    for _ in range(50):
        if "ws" in fake:
            break
        page.wait_for_timeout(100)
    fake["send"] = lambda payload: fake["ws"].send(json.dumps(payload))
    yield page, fake, sent
    httpx.delete(f"{API}/agent/sessions/{chat_id}")


def test_tab_strip_shows_every_tab_and_sends_the_right_commands(stage):
    page, fake, sent = stage
    fake["send"](META)
    fake["send"](TABS)
    strip = page.get_by_role("tablist", name="Browser tabs")
    strip.wait_for()
    tabs = strip.get_by_role("tab")
    assert tabs.count() == 3
    assert tabs.nth(1).get_attribute("aria-selected") == "true"  # the tab being viewed
    assert strip.get_by_label("The agent is working in this tab").count() == 1  # exactly one agent marker
    tabs.nth(2).click()
    page.get_by_role("button", name="Let the agent use Acme careers").click(force=True)
    page.get_by_role("button", name="Close Acme careers").click(force=True)
    page.get_by_role("button", name="New tab").click()
    page.wait_for_timeout(300)
    commands = [(m["type"], m.get("tab")) for m in sent if m["type"] in ("view", "agent_tab", "close_tab", "new_tab")]
    assert commands == [("view", "t3"), ("agent_tab", "t3"), ("close_tab", "t3"), ("new_tab", None)]


def test_the_stage_offers_to_hide_a_visible_window_and_can_start_an_idle_browser(stage):
    page, fake, sent = stage
    fake["send"](META)  # a browser with a visible window while "hidden" is wanted
    fake["send"](TABS)
    page.get_by_text("This browser has a window open on your desktop.").wait_for()
    assert page.get_by_role("button", name="Restart hidden").is_visible()
    fake["send"]({"idle": True, "window": None, "window_wanted": "hidden", "window_mismatch": False})
    fake["send"]({"tabs": [], "agent": None, "view": None})
    page.get_by_text("The agent browser is off").wait_for()
    assert page.get_by_role("tablist").count() == 0  # no tab strip when nothing is running
    page.get_by_role("button", name="Start browser").click()
    page.wait_for_timeout(300)
    assert {"type": "start"} in sent


def test_a_hidden_dashboard_tab_pauses_the_stream_and_looking_never_starts_the_browser(stage):
    page, fake, sent = stage
    page.evaluate("Object.defineProperty(document, 'visibilityState', {value: 'hidden', configurable: true}); document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(300)
    assert {"type": "pause"} in sent
    page.evaluate("Object.defineProperty(document, 'visibilityState', {value: 'visible', configurable: true}); document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(300)
    assert {"type": "resume"} in sent
    assert not any(m["type"] == "start" for m in sent)  # opening the panel is not a request to launch anything


def test_browser_settings_page(page):
    page.goto(WEB + "/settings/browser")
    page.get_by_role("heading", name="Agent browser").wait_for()
    window = page.get_by_role("radiogroup", name="Browser window")
    assert [b.inner_text() for b in window.get_by_role("radio").all()] == ["Hidden", "Visible"]
    assert page.get_by_label("Idle minutes").is_visible()
    assert page.get_by_text("Close when idle").is_visible()
