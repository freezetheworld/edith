"""The iPhone facade: pairing, device auth, the narrow route set, and the filtered event stream.

Nothing here starts a chat turn: creating a chat, reading it, and opening a panel are all free. The one route that would
cost money (POST messages) is only ever called without credentials, so the dependency refuses it before any handler runs.
"""

import asyncio

import pytest
from fastapi.routing import APIWebSocketRoute
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from starlette.requests import Request
from starlette.websockets import WebSocketDisconnect

from app.agent import live_bus as bus
from app.features.mobile import auth as mobile_auth
from app.features.mobile import cli, tokens
from app.features.mobile import events as mobile_events
from app.features.mobile import push as mobile_push
from app.features.mobile.models import MobileDevice, MobilePairingCode
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession
from app.main import app

BASE = "/api/v1/mobile"


@pytest.fixture(scope="module")
def client():
    # The lifespan mounts the kernel, which is what the plugin's gate checks.
    with TestClient(app) as test_client:
        yield test_client


def wipe() -> None:
    with Session(engine) as session:
        for row in session.exec(select(MobileDevice)).all():
            session.delete(row)
        for row in session.exec(select(MobilePairingCode)).all():
            session.delete(row)
        session.commit()


@pytest.fixture(autouse=True)
def clean():
    mobile_auth.reset_limits()
    wipe()
    yield
    wipe()
    mobile_auth.reset_limits()


def a_code(ttl_s: int = tokens.CODE_TTL_S) -> str:
    with Session(engine) as session:
        code, _ = cli.create_pairing_code(session, ttl_s=ttl_s)
        return code


def pair(client, name: str = "iPhone") -> dict:
    response = client.post(f"{BASE}/pair", json={"code": tokens.display_code(a_code()), "device_name": name})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def headers(device: dict) -> dict:
    return {"Authorization": f"Bearer {device['token']}", "X-Edith-Device": device["device_id"]}


def a_chat(title: str = "phone", parent_id: int | None = None) -> int:
    with Session(engine) as session:
        chat = AgentSession(title=title, autonomy="yolo", parent_id=parent_id)
        session.add(chat)
        session.commit()
        session.refresh(chat)
        return chat.id


def forget_chats(*ids: int) -> None:
    with Session(engine) as session:
        for chat_id in ids:
            for model in (AgentMessage, AgentEvent):
                for row in session.exec(select(model).where(model.session_id == chat_id)).all():
                    session.delete(row)
            session.flush()
            row = session.get(AgentSession, chat_id)
            if row:
                session.delete(row)
        session.commit()


# --- pairing ---------------------------------------------------------------------------------------------------------


def test_a_pairing_code_works_once(client):
    code = tokens.display_code(a_code())
    first = client.post(f"{BASE}/pair", json={"code": code, "device_name": "iPhone 17 Pro"})
    assert first.status_code == 201
    body = first.json()["data"]
    assert body["name"] == "iPhone 17 Pro" and body["device_id"] and body["token"]
    assert client.post(f"{BASE}/pair", json={"code": code, "device_name": "again"}).status_code == 401


def test_the_code_is_accepted_as_typed_with_any_case_or_separator(client):
    raw = a_code()
    typed = tokens.display_code(raw).lower().replace("-", " ")
    assert client.post(f"{BASE}/pair", json={"code": typed, "device_name": "iPhone"}).status_code == 201


def test_an_expired_code_wrong_code_and_missing_code_are_refused(client):
    expired = tokens.display_code(a_code(ttl_s=-60))
    assert client.post(f"{BASE}/pair", json={"code": expired, "device_name": "x"}).status_code == 401
    assert client.post(f"{BASE}/pair", json={"code": "ZZZZ-ZZZZ", "device_name": "x"}).status_code == 401
    assert client.post(f"{BASE}/pair", json={"code": "", "device_name": "x"}).status_code == 401


def test_a_blank_device_name_becomes_a_usable_one(client):
    response = client.post(f"{BASE}/pair", json={"code": tokens.display_code(a_code()), "device_name": "   "})
    assert response.status_code == 201 and response.json()["data"]["name"] == "iPhone"


def test_the_lockout_holds_after_five_failures_even_with_a_forged_forwarded_header(client):
    for _ in range(5):
        assert client.post(f"{BASE}/pair", json={"code": "ZZZZ-ZZZZ"}).status_code == 401
    # TestClient's peer is not loopback, so a forwarded header is ignored and cannot mint a fresh bucket.
    locked = client.post(f"{BASE}/pair", json={"code": "ZZZZ-ZZZZ"}, headers={"X-Forwarded-For": "203.0.113.9"})
    assert locked.status_code == 429
    # Even a valid code is refused while the address is locked out.
    assert client.post(f"{BASE}/pair", json={"code": tokens.display_code(a_code())}).status_code == 429


def test_forwarded_headers_are_believed_only_from_the_loopback_proxy():
    def request(peer: str, forwarded: str) -> Request:
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/",
            "client": (peer, 1234),
            "headers": [(b"x-forwarded-for", forwarded.encode())],
        }
        return Request(scope)

    assert mobile_auth.client_ip(request("127.0.0.1", "198.51.100.7, 10.0.0.2")) == "198.51.100.7"
    assert mobile_auth.client_ip(request("100.64.0.5", "198.51.100.7")) == "100.64.0.5"


def test_tokens_and_codes_are_never_stored_in_the_clear(client):
    code = tokens.display_code(a_code())
    device = client.post(f"{BASE}/pair", json={"code": code, "device_name": "iPhone"}).json()["data"]
    with Session(engine) as session:
        stored_device = session.get(MobileDevice, device["device_id"])
        stored_codes = session.exec(select(MobilePairingCode)).all()
    blobs = [stored_device.token_hash, stored_device.name, *[c.code_hash for c in stored_codes]]
    assert device["token"] not in blobs
    assert tokens.normalize_code(code) not in " ".join(blobs)
    assert stored_device.token_hash == tokens.token_hash(device["token"])
    assert any(c.code_hash == tokens.code_hash(code) for c in stored_codes)


# --- auth on everything else -------------------------------------------------------------------------------------------


PROTECTED = [
    ("GET", f"{BASE}/me", None),
    ("DELETE", f"{BASE}/me", None),
    ("GET", f"{BASE}/sessions", None),
    ("POST", f"{BASE}/sessions", {}),
    ("GET", f"{BASE}/sessions/1", None),
    ("POST", f"{BASE}/sessions/1/messages", {"text": "hello"}),
    ("POST", f"{BASE}/sessions/1/stop", None),
    ("POST", f"{BASE}/sessions/1/approvals/2", {"approve": True}),
    ("GET", f"{BASE}/sessions/1/activity", None),
    ("GET", f"{BASE}/sessions/1/panels", None),
    ("POST", f"{BASE}/sessions/1/panels", {"panel": "tools", "action": "open"}),
    ("GET", f"{BASE}/panels/custom/p-note", None),
    ("GET", f"{BASE}/sessions/1/terminals", None),
    ("GET", f"{BASE}/web/favicon?domain=example.com", None),
    ("GET", f"{BASE}/events", None),
    ("PUT", f"{BASE}/push", {"token": "ab" * 32, "environment": "sandbox"}),
    ("DELETE", f"{BASE}/push", None),
    ("GET", f"{BASE}/models", None),
    ("PUT", f"{BASE}/sessions/1/model", {"provider_id": None, "model": ""}),
    ("GET", f"{BASE}/commands", None),
    ("GET", f"{BASE}/schedules", None),
    ("GET", f"{BASE}/schedules/runs/1", None),
    ("PUT", f"{BASE}/browser/view", {"tab": "t1"}),
    ("DELETE", f"{BASE}/browser/tabs/t1", None),
]


@pytest.mark.parametrize(("method", "path", "body"), PROTECTED)
def test_every_route_but_pair_refuses_missing_wrong_mismatched_and_revoked_credentials(client, method, path, body):
    device = pair(client, "iPhone")
    other = pair(client, "iPad")
    revoked = pair(client, "old phone")
    assert client.delete(f"{BASE}/me", headers=headers(revoked)).status_code == 204

    attempts = {
        "no credentials": {},
        "wrong token": {"Authorization": "Bearer not-a-token", "X-Edith-Device": device["device_id"]},
        "mismatched device": {"Authorization": f"Bearer {device['token']}", "X-Edith-Device": other["device_id"]},
        "revoked device": headers(revoked),
        "no device header": {"Authorization": f"Bearer {device['token']}"},
    }
    for label, head in attempts.items():
        response = client.request(method, path, json=body, headers=head)
        assert response.status_code == 401, f"{label} on {method} {path} -> {response.status_code} {response.text}"


# --- the route set is the contract ------------------------------------------------------------------------------------


def test_the_facade_is_exactly_the_agreed_route_set():
    """A later edit that widens the phone's surface has to change this test, on purpose."""
    expected = {
        ("POST", f"{BASE}/pair"),
        ("GET", f"{BASE}/me"),
        ("DELETE", f"{BASE}/me"),
        ("GET", f"{BASE}/sessions"),
        ("POST", f"{BASE}/sessions"),
        ("GET", f"{BASE}/sessions/{{session_id}}"),
        ("POST", f"{BASE}/sessions/{{session_id}}/messages"),
        ("POST", f"{BASE}/sessions/{{session_id}}/stop"),
        ("POST", f"{BASE}/sessions/{{session_id}}/approvals/{{message_id}}"),
        ("GET", f"{BASE}/sessions/{{session_id}}/activity"),
        ("GET", f"{BASE}/sessions/{{session_id}}/panels"),
        ("POST", f"{BASE}/sessions/{{session_id}}/panels"),
        ("GET", f"{BASE}/panels/custom/{{panel_id}}"),
        ("GET", f"{BASE}/sessions/{{session_id}}/terminals"),
        ("GET", f"{BASE}/web/favicon"),
        ("GET", f"{BASE}/events"),
        ("PUT", f"{BASE}/push"),
        ("DELETE", f"{BASE}/push"),
        ("GET", f"{BASE}/models"),
        ("PUT", f"{BASE}/sessions/{{session_id}}/model"),
        ("GET", f"{BASE}/commands"),
        ("GET", f"{BASE}/schedules"),
        ("GET", f"{BASE}/schedules/runs/{{session_id}}"),
        ("PUT", f"{BASE}/browser/view"),
        ("DELETE", f"{BASE}/browser/tabs/{{tab}}"),
    }
    found = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(BASE)
        for method in operations
    }
    assert found == expected

    # OpenAPI leaves WebSockets out, so they are listed here: the watch-only browser view, and nothing else.
    def sockets(routes) -> set[str]:
        found: set[str] = set()
        for route in routes:
            inner = getattr(route, "original_router", None) or getattr(route, "app", None)
            if isinstance(route, APIWebSocketRoute) and route.endpoint.__module__.startswith("app.features.mobile"):
                found.add(route.endpoint.__name__)
            elif hasattr(inner, "routes"):
                found |= sockets(inner.routes)
        return found

    assert sockets(app.routes) == {"browser_view"}


def test_the_browser_view_refuses_a_socket_without_a_good_device_token(client):
    """It shows a signed-in browser, so it is held to the same check as every other facade route."""
    device = pair(client, "iPhone")
    revoked = pair(client, "old phone")
    assert client.delete(f"{BASE}/me", headers=headers(revoked)).status_code == 204
    for label, head in {
        "no credentials": {},
        "wrong token": {"Authorization": "Bearer not-a-token", "X-Edith-Device": device["device_id"]},
        "revoked device": headers(revoked),
    }.items():
        with (
            pytest.raises(WebSocketDisconnect) as closed,
            client.websocket_connect(f"{BASE}/browser", headers=head) as ws,
        ):
            ws.receive_json()
        assert closed.value.code == 4401, label


def test_browser_tabs_need_a_running_browser(client, monkeypatch):
    """Switching and closing tabs never start a browser: with none running, both say so."""
    from app.features.browser.engine import browser

    async def nothing(*, start: bool = True):
        return None

    monkeypatch.setattr(browser, "page", nothing)
    device = pair(client, "iPhone")
    assert client.put(f"{BASE}/browser/view", json={"tab": "t1"}, headers=headers(device)).status_code == 409
    assert client.delete(f"{BASE}/browser/tabs/t1", headers=headers(device)).status_code == 409


def test_browser_tabs_switch_the_view_and_close_through_the_engine(client, monkeypatch):
    from app.features.browser.engine import browser

    calls: list = []

    async def running(*, start: bool = True):
        return object()

    async def tabs_info():
        return [{"id": "t1"}, {"id": "t2"}]

    async def tab_close(tab: str):
        if tab == "t9":
            raise ValueError("There is no tab t9.")
        calls.append(("close", tab))

    monkeypatch.setattr(browser, "page", running)
    monkeypatch.setattr(browser, "tabs_info", tabs_info)
    monkeypatch.setattr(browser, "tab_close", tab_close)
    monkeypatch.setattr(browser, "set_view", lambda tab: calls.append(("view", tab)))
    device = pair(client, "iPhone")

    viewed = client.put(f"{BASE}/browser/view", json={"tab": "t2"}, headers=headers(device))
    assert viewed.status_code == 200, viewed.text
    assert [t["id"] for t in viewed.json()["data"]["tabs"]] == ["t1", "t2"]
    assert client.delete(f"{BASE}/browser/tabs/t2", headers=headers(device)).status_code == 200
    assert client.delete(f"{BASE}/browser/tabs/t9", headers=headers(device)).status_code == 409
    assert calls == [("view", "t2"), ("close", "t2")]


# --- the facade reads the same functions the dashboard does ------------------------------------------------------------


def test_me_describes_this_device(client):
    device = pair(client, "iPhone")
    body = client.get(f"{BASE}/me", headers=headers(device)).json()["data"]
    assert body["device_id"] == device["device_id"] and body["name"] == "iPhone" and body["created_at"]


def test_unpairing_revokes_the_device_and_ends_its_streams(client):
    device = pair(client, "iPhone")
    queue = bus.subscribe()
    mobile_events._register(device["device_id"], queue)
    assert client.delete(f"{BASE}/me", headers=headers(device)).status_code == 204
    assert queue.get_nowait() is bus.CLOSED
    mobile_events._forget(device["device_id"], queue)
    bus.unsubscribe(queue)
    assert client.get(f"{BASE}/me", headers=headers(device)).status_code == 401


def test_last_seen_is_written_once_a_minute_not_once_a_request(client):
    device = pair(client, "iPhone")
    assert client.get(f"{BASE}/me", headers=headers(device)).status_code == 200
    with Session(engine) as session:
        first = session.get(MobileDevice, device["device_id"]).last_seen_at
    assert client.get(f"{BASE}/me", headers=headers(device)).status_code == 200
    with Session(engine) as session:
        second = session.get(MobileDevice, device["device_id"]).last_seen_at
    assert first == second


def test_sessions_lists_top_level_chats_only(client):
    device = pair(client)
    parent = a_chat("parent")
    child = a_chat("crew member", parent_id=parent)
    try:
        listed = client.get(f"{BASE}/sessions", headers=headers(device)).json()["data"]
        ids = {row["id"] for row in listed}
        assert parent in ids and child not in ids
    finally:
        forget_chats(child, parent)


def test_sessions_leaves_scheduled_runs_to_schedule(client):
    device = pair(client)
    mine = a_chat("Plan the week")
    run = a_chat("Scheduled: check jobs")
    with Session(engine) as session:
        session.add(AgentMessage(session_id=run, kind="notice", content="Scheduled run of job 1.", data={"job_id": 1}))
        session.commit()
    try:
        ids = {row["id"] for row in client.get(f"{BASE}/sessions", headers=headers(device)).json()["data"]}
        assert mine in ids and run not in ids
        detail = client.get(f"{BASE}/schedules/runs/{run}", headers=headers(device))
        assert detail.status_code == 200 and detail.json()["data"]["job_id"] == 1
        assert client.get(f"{BASE}/schedules", headers=headers(device)).status_code == 200
    finally:
        forget_chats(run, mine)


def test_a_new_chat_uses_the_dashboard_defaults(client):
    device = pair(client)
    response = client.post(f"{BASE}/sessions", json={}, headers=headers(device))
    assert response.status_code == 201, response.text
    chat = response.json()["data"]
    try:
        assert chat["title"] == "New chat" and chat["status"] == "idle"
    finally:
        forget_chats(chat["id"])


def test_models_lists_providers_without_any_secret(client, monkeypatch):
    from app.features.mobile import router as mobile_router
    from app.foundation.models import Provider

    async def no_network(providers, refresh=False):
        return {p.id: {"models": ["m-1", "m-2"], "error": None, "flagged": {}} for p in providers}

    monkeypatch.setattr(mobile_router.providers_client, "models_for_all", no_network)
    device = pair(client)
    with Session(engine) as session:
        provider = Provider(name="phone-test-provider", base_url="https://example.invalid/v1", key_hint="WXYZ")
        session.add(provider)
        session.commit()
        session.refresh(provider)
        provider_id = provider.id
    try:
        response = client.get(f"{BASE}/models", headers=headers(device))
        assert response.status_code == 200, response.text
        row = next(r for r in response.json()["data"] if r["id"] == provider_id)
        assert row["models"] == ["m-1", "m-2"] and row["name"] == "phone-test-provider"
        assert "WXYZ" not in response.text and "example.invalid" not in response.text
        assert not {"api_key_enc", "key_hint", "base_url", "keys", "extra_keys"} & set(row)
    finally:
        with Session(engine) as session:
            session.delete(session.get(Provider, provider_id))
            session.commit()


def test_set_model_pins_a_provider_and_auto_releases_it(client):
    from app.foundation.models import Provider

    device = pair(client)
    chat = a_chat("model pick")
    with Session(engine) as session:
        provider = Provider(name="phone-pick-provider", base_url="https://example.invalid/v1")
        session.add(provider)
        session.commit()
        session.refresh(provider)
        provider_id = provider.id
    try:
        url = f"{BASE}/sessions/{chat}/model"
        picked = client.put(url, json={"provider_id": provider_id, "model": "m-2"}, headers=headers(device))
        assert picked.status_code == 200, picked.text
        assert picked.json()["data"]["provider_id"] == provider_id and picked.json()["data"]["model"] == "m-2"
        auto = client.put(url, json={"provider_id": None, "model": ""}, headers=headers(device)).json()["data"]
        assert auto["provider_id"] is None and auto["model"] == ""
        missing = client.put(url, json={"provider_id": 987654, "model": "x"}, headers=headers(device))
        assert missing.status_code == 422
    finally:
        forget_chats(chat)
        with Session(engine) as session:
            session.delete(session.get(Provider, provider_id))
            session.commit()


def test_commands_lists_the_slash_commands(client):
    device = pair(client)
    listed = client.get(f"{BASE}/commands", headers=headers(device)).json()["data"]
    names = {c["name"] for c in listed}
    assert "model" in names and "stop" in names or "help" in names


def test_opening_a_chat_returns_one_page_oldest_first(client):
    device = pair(client)
    chat = a_chat()
    try:
        with Session(engine) as session:
            for text in ("one", "two", "three"):
                session.add(AgentMessage(session_id=chat, kind="user", content=text))
            session.commit()
        page = client.get(f"{BASE}/sessions/{chat}?limit=2", headers=headers(device)).json()["data"]
        assert [m["content"] for m in page["messages"]] == ["two", "three"]
        assert page["has_more"] is True
        assert page["id"] == chat
        oldest_shown = page["messages"][0]["id"]
        earlier = client.get(f"{BASE}/sessions/{chat}?limit=2&before={oldest_shown}", headers=headers(device)).json()[
            "data"
        ]
        assert [m["content"] for m in earlier["messages"]] == ["one"] and earlier["has_more"] is False
    finally:
        forget_chats(chat)


def test_stop_on_an_idle_chat_is_a_no_op_that_still_returns_the_chat(client):
    device = pair(client)
    chat = a_chat()
    try:
        body = client.post(f"{BASE}/sessions/{chat}/stop", headers=headers(device)).json()["data"]
        assert body["id"] == chat and body["status"] == "idle"
    finally:
        forget_chats(chat)


def test_deciding_an_approval_that_does_not_exist_is_a_404(client):
    device = pair(client)
    chat = a_chat()
    try:
        response = client.post(
            f"{BASE}/sessions/{chat}/approvals/999999", json={"approve": True}, headers=headers(device)
        )
        assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"
    finally:
        forget_chats(chat)


def test_activity_and_terminals_are_empty_for_a_fresh_chat(client):
    device = pair(client)
    chat = a_chat()
    try:
        activity = client.get(f"{BASE}/sessions/{chat}/activity", headers=headers(device)).json()["data"]
        assert activity["calls"] == [] and activity["totals"]["calls"] == 0
        terminals = client.get(f"{BASE}/sessions/{chat}/terminals", headers=headers(device)).json()["data"]
        assert terminals["runs"] == []
    finally:
        forget_chats(chat)


def test_the_phone_closes_and_opens_panels_as_the_person(client):
    device = pair(client)
    chat = a_chat()
    try:
        view = client.get(f"{BASE}/sessions/{chat}/panels", headers=headers(device)).json()["data"]
        assert "panels" in view and any(p["id"] == "chat" for p in view["panels"])
        closed = client.post(
            f"{BASE}/sessions/{chat}/panels", json={"panel": "tools", "action": "close"}, headers=headers(device)
        ).json()["data"]
        entry = next(p for p in closed["panels"] if p["id"] == "tools")
        assert entry["open"] is False and entry["open_by"] == "person"
        opened = client.post(
            f"{BASE}/sessions/{chat}/panels", json={"panel": "tools", "action": "open"}, headers=headers(device)
        ).json()["data"]
        entry = next(p for p in opened["panels"] if p["id"] == "tools")
        assert entry["open"] is True and entry["open_by"] == "person"
    finally:
        forget_chats(chat)


@pytest.mark.parametrize("action", ["move", "arrange", "reset", "wobble"])
def test_only_open_and_close_are_allowed_from_the_phone(client, action):
    device = pair(client)
    chat = a_chat()
    try:
        response = client.post(
            f"{BASE}/sessions/{chat}/panels", json={"panel": "tools", "action": action}, headers=headers(device)
        )
        assert response.status_code == 422
        assert response.json()["error"]["message"] == "action must be open or close."
    finally:
        forget_chats(chat)


def test_a_panel_that_does_not_exist_is_refused_as_the_person(client):
    device = pair(client)
    chat = a_chat()
    try:
        response = client.post(
            f"{BASE}/sessions/{chat}/panels", json={"panel": "nope", "action": "open"}, headers=headers(device)
        )
        assert response.status_code == 422
    finally:
        forget_chats(chat)


def test_a_custom_panel_that_was_never_published_is_a_404(client):
    device = pair(client)
    response = client.get(f"{BASE}/panels/custom/p-missing", headers=headers(device))
    assert response.status_code == 404


def test_favicon_refuses_a_domain_that_is_not_a_domain(client):
    device = pair(client)
    response = client.get(f"{BASE}/web/favicon?domain=not%20a%20domain", headers=headers(device))
    assert response.status_code == 422


# --- the event stream --------------------------------------------------------------------------------------------------


def test_the_stream_forwards_the_phone_types_and_drops_the_desktop_ones():
    async def run() -> str:
        queue = bus.subscribe()
        generator = mobile_events.frames(queue, "device-test", active=lambda _: True)
        assert await generator.__anext__() == "retry: 1500\n\n"
        queue.put_nowait({"type": "orchestra", "kind": "mission", "mission": {"id": 1}})
        queue.put_nowait({"type": "claude", "session_id": 1, "phase": "text", "text": "secret"})
        queue.put_nowait({"type": "delta", "session_id": 4, "message_id": 9, "text": "hi"})
        frame = await generator.__anext__()
        await generator.aclose()
        return frame

    frame = asyncio.run(run())
    assert frame.startswith("data: ") and frame.endswith("\n\n")
    assert '"delta"' in frame and "orchestra" not in frame and "claude" not in frame


def test_the_stream_does_not_announce_a_scheduled_run_as_a_chat():
    async def run() -> str:
        queue = bus.subscribe()
        generator = mobile_events.frames(queue, "device-test", active=lambda _: True)
        await generator.__anext__()
        queue.put_nowait({"type": "session", "session": {"id": 9, "title": "Scheduled: check jobs", "parent_id": None}})
        queue.put_nowait({"type": "session", "session": {"id": 10, "title": "Plan the week", "parent_id": None}})
        frame = await generator.__anext__()
        await generator.aclose()
        return frame

    frame = asyncio.run(run())
    assert "Plan the week" in frame and "Scheduled:" not in frame


def test_the_stream_ends_when_the_server_closes_it():
    async def run() -> bool:
        queue = bus.subscribe()
        generator = mobile_events.frames(queue, "device-test", active=lambda _: True)
        await generator.__anext__()
        queue.put_nowait(bus.CLOSED)
        try:
            await generator.__anext__()
        except StopAsyncIteration:
            return True
        return False

    assert asyncio.run(run()) is True


def test_a_revoked_device_is_not_active(client):
    device = pair(client)
    assert mobile_auth.device_active(device["device_id"]) is True
    client.delete(f"{BASE}/me", headers=headers(device))
    assert mobile_auth.device_active(device["device_id"]) is False


# --- mounting: the phone works with SANCTUARY_API_TOKEN set ------------------------------------------------------------


def test_the_facade_authenticates_itself_when_the_dashboard_token_is_set(client, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "dashboard-only-token")
    device = pair(client)
    assert client.get(f"{BASE}/me", headers=headers(device)).status_code == 200
    assert client.get(f"{BASE}/me").status_code == 401
    # A dashboard route still wants the dashboard's token, not this phone's.
    assert client.get("/api/v1/agent/sessions", headers=headers(device)).status_code == 401
    assert (
        client.get("/api/v1/agent/sessions", headers={"Authorization": "Bearer dashboard-only-token"}).status_code
        == 200
    )


# --- the CLI's payload --------------------------------------------------------------------------------------------------


def test_the_qr_payload_is_what_the_app_expects():
    import json

    body = json.loads(cli.payload("abcd2345"))
    assert body == {"v": 1, "u": settings.mobile_public_url, "c": "ABCD2345"}


# --- push --------------------------------------------------------------------------------------------------------------


def test_a_push_goes_only_to_a_phone_that_is_not_watching_and_unpairing_stops_it(client):
    """The phone shows everything live while it is open, so a push is only for a phone with no open stream."""
    watching, away = pair(client, "watching"), pair(client, "away")
    for device in (watching, away):
        assert (
            client.put(
                f"{BASE}/push", json={"token": "ab" * 32, "environment": "sandbox"}, headers=headers(device)
            ).status_code
            == 204
        )
    assert client.put(f"{BASE}/push", json={"token": "not hex"}, headers=headers(away)).status_code == 422

    queue = bus.subscribe()
    mobile_events._register(watching["device_id"], queue)
    try:
        assert [t.device_id for t in mobile_push.recipients()] == [away["device_id"]]
    finally:
        mobile_events._forget(watching["device_id"], queue)
        bus.unsubscribe(queue)

    # The stream just closed: the phone was in hand moments ago, so it still hears nothing. After the grace it does.
    assert watching["device_id"] not in [t.device_id for t in mobile_push.recipients()]
    assert watching["device_id"] in [t.device_id for t in mobile_push.recipients(grace_s=0)]

    assert client.delete(f"{BASE}/me", headers=headers(away)).status_code == 204
    assert away["device_id"] not in [t.device_id for t in mobile_push.recipients()]


def test_only_a_finished_top_level_chat_or_a_pending_approval_is_worth_a_push():
    """A chat that settles from working to idle is "done"; a crew member's chat, a chat that was idle anyway, and an
    answered approval are not."""
    chat, crew = a_chat("Trip plan"), None
    crew = a_chat("crew", parent_id=chat)
    with Session(engine) as session:
        session.add(
            AgentMessage(session_id=chat, kind="assistant", content="**Booked** the 9:40 train. [link](https://x)")
        )
        session.commit()
    watcher = mobile_push.Watcher()

    def status(chat_id, value, parent=None):
        event = {
            "type": "session",
            "session": {"id": chat_id, "title": "Trip plan", "status": value, "parent_id": parent},
        }
        return asyncio.run(watcher.notification(event))

    try:
        assert status(chat, "idle") is None  # never seen working: nothing finished
        assert status(chat, "running") is None
        title, body, data, _ = status(chat, "idle")
        assert (title, body, data) == (
            "Trip plan",
            "Booked the 9:40 train. link",
            {"session_id": chat, "kind": "finished"},
        )
        assert status(crew, "running", parent=chat) is None and status(crew, "idle", parent=chat) is None

        def card(chat_id, state):
            event = {
                "type": "message",
                "session_id": chat_id,
                "message": {"id": 9, "kind": "approval", "content": "Run `rm -rf build`?", "data": {"state": state}},
            }
            return asyncio.run(watcher.notification(event))

        assert card(chat, "pending")[:3] == (
            "EDITH needs your OK",
            "Run rm -rf build?",
            {"session_id": chat, "kind": "approval", "message_id": 9},
        )
        assert card(chat, "approved") is None
        assert card(crew, "pending") is None  # its mirror in the parent chat is the one that pushes
    finally:
        forget_chats(crew, chat)
