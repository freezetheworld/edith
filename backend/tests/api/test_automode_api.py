"""A task can switch the chat's mode before the first model call, at no token cost."""

from uuid import uuid4

from fastapi.testclient import TestClient

from app.agent import modes
from app.main import app


def _coding_mode():
    return modes.create(
        {
            "slug": f"coding-auto-{uuid4().hex[:6]}",
            "name": "Coding auto test",
            "description": "code reads patches tests workspace",
            "packs_start": ["code"],
            "packs_allowed": ["web"],
            "core_tools": ["ask_user"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "yolo",
            "crew_default": 4,
            "crew_max": 4,
        }
    )


def test_a_coding_message_switches_the_chat_and_says_so(monkeypatch):
    from app.api import agent as agent_api

    modes.sync()
    mode = _coding_mode()
    monkeypatch.setattr(agent_api.runner, "submit", lambda _sid: None)
    try:
        with TestClient(app) as client:
            edith = modes.default()
            chat = client.post(
                "/api/v1/agent/sessions", json={"mode_id": edith.id, "auto_mode": True}
            ).json()["data"]
            sid = chat["id"]
            try:
                assert (
                    client.post(
                        f"/api/v1/agent/sessions/{sid}/messages",
                        json={"text": "fix the bug in the panel code and run the tests"},
                    ).status_code
                    == 201
                )
                got = client.get(f"/api/v1/agent/sessions/{sid}").json()["data"]
                assert got["mode_id"] == mode.id
                assert got["auto_mode"] is True
                assert any("Auto-switched" in (m["content"] or "") for m in got["messages"])
            finally:
                client.delete(f"/api/v1/agent/sessions/{sid}")
    finally:
        modes.remove(mode.id)


def test_picking_a_mode_pins_it_and_auto_can_be_released():
    modes.sync()
    edith = modes.default()
    with TestClient(app) as client:
        chat = client.post("/api/v1/agent/sessions", json={"mode_id": edith.id}).json()["data"]
        sid = chat["id"]
        try:
            pinned = client.patch(f"/api/v1/agent/sessions/{sid}", json={"mode_id": edith.id}).json()["data"]
            assert pinned["auto_mode"] is False
            released = client.patch(f"/api/v1/agent/sessions/{sid}", json={"auto_mode": True}).json()["data"]
            assert released["auto_mode"] is True
        finally:
            client.delete(f"/api/v1/agent/sessions/{sid}")
