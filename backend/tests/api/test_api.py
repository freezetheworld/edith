from fastapi.testclient import TestClient

from app.main import app


def test_health():
    with TestClient(app) as client:
        assert client.get("/api/v1/health").json()["data"]["status"] == "ok"


def test_providers_hide_key_and_keep_one_default():
    with TestClient(app) as client:
        a = client.post(
            "/api/v1/providers",
            json={"name": "t-a", "base_url": "https://x.test/v1/", "api_key": "sk-secret1234", "default_model": "m"},
        ).json()["data"]
        b = client.post("/api/v1/providers", json={"name": "t-b", "base_url": "http://localhost:11434/v1"}).json()[
            "data"
        ]
        try:
            assert "api_key_enc" not in a and "sk-secret" not in str(a)
            assert a["key_hint"] == "1234" and a["has_key"] and a["base_url"] == "https://x.test/v1"
            assert (
                client.post("/api/v1/providers", json={"name": "t-a", "base_url": "https://y.test"}).status_code == 409
            )
            assert client.post("/api/v1/providers", json={"name": "t-c", "base_url": "ftp://y"}).status_code == 422
            client.post(f"/api/v1/providers/{b['id']}/default")
            listed = client.get("/api/v1/providers").json()["data"]
            assert (
                sum(p["is_default"] for p in listed) == 1
                and next(p for p in listed if p["id"] == b["id"])["is_default"]
            )
        finally:
            for p in (a, b):
                client.delete(f"/api/v1/providers/{p['id']}")


def test_models_for_every_provider_come_in_one_call(monkeypatch):
    from app.providers import client as svc

    async def fake_list(p):
        if p.name == "t-broken":
            raise svc.ProviderError("nope")
        return ["b-model", "a-model"]

    monkeypatch.setattr(svc, "list_models", fake_list)
    svc._models_cache.clear()
    with TestClient(app) as client:
        good = client.post("/api/v1/providers", json={"name": "t-good", "base_url": "https://x.test/v1"}).json()["data"]
        bad = client.post("/api/v1/providers", json={"name": "t-broken", "base_url": "https://y.test/v1"}).json()[
            "data"
        ]
        try:
            data = client.get("/api/v1/providers/models").json()["data"]
            got = data[str(good["id"])]
            assert {k: got[k] for k in ("models", "error", "flagged")} == {"models": ["b-model", "a-model"], "error": None, "flagged": {}}
            assert got["prices"]["a-model"]["input"] > 0 and got["estimates"]["a-model"]  # unpriced: estimated, never blank
            assert data[str(bad["id"])]["models"] == [] and data[str(bad["id"])]["error"] == "nope"
            assert client.post("/api/v1/providers/probe-models", json={"base_url": "ftp://z"}).status_code == 422
        finally:
            for p in (good, bad):
                client.delete(f"/api/v1/providers/{p['id']}")


def test_a_site_without_an_icon_gets_a_lettered_tile_not_a_404(monkeypatch):
    from app.features.web import router as web

    async def none(_domain):
        return None

    monkeypatch.setattr(web, "_find", none)
    monkeypatch.setattr(web, "_cache", {})
    with TestClient(app) as client:
        r = client.get("/api/v1/web/favicon", params={"domain": "no-icon.example.org"})
    assert r.status_code == 200 and r.headers["content-type"] == "image/svg+xml" and b">N<" in r.content


def test_deleting_a_chat_removes_its_crew_unless_one_is_running():
    from sqlmodel import Session

    from app.foundation.db import engine
    from app.foundation.models import AgentSession

    with TestClient(app) as client:  # first: startup resets chats left running
        with Session(engine) as s:
            parent = AgentSession(title="parent")
            s.add(parent)
            s.commit()
            child = AgentSession(title="child", parent_id=parent.id, status="running")
            s.add(child)
            s.commit()
            grandchild = AgentSession(title="grandchild", parent_id=child.id)
            s.add(grandchild)
            s.commit()
            ids = parent.id, child.id, grandchild.id
        assert client.delete(f"/api/v1/agent/sessions/{ids[0]}").status_code == 409
        with Session(engine) as s:
            row = s.get(AgentSession, ids[1])
            row.status = "idle"
            s.add(row)
            s.commit()
        assert client.delete(f"/api/v1/agent/sessions/{ids[0]}").status_code == 204
    with Session(engine) as s:
        assert [s.get(AgentSession, i) for i in ids] == [None, None, None]


def test_crew_agents_are_ready_after_a_restart():
    from app.agent.registry import PROFILES

    PROFILES.pop("agent-argonaut", None)
    with TestClient(app):  # the regression: messaging a crew chat crashed with KeyError until something delegated
        assert "agent-argonaut" in PROFILES


def test_clear_taint_ungates_a_chat_and_says_so():
    from sqlmodel import Session, select

    from app.features.safety import injection
    from app.foundation.db import engine
    from app.foundation.models import AgentMessage, AgentSession

    with TestClient(app) as client:
        with Session(engine) as s:
            chat = AgentSession(title="taint-test")
            s.add(chat)
            s.commit()
            chat_id = chat.id
        injection.taint(chat_id, "shell_run", injection.scan('{"tool": "shell_run", "args": {}}'))
        try:
            assert injection.taint_of(chat_id) is not None
            out = client.post(f"/api/v1/agent/sessions/{chat_id}/clear-taint").json()["data"]
            assert out == {"ok": True, "was_tainted": True}
            assert injection.taint_of(chat_id) is None
            with Session(engine) as s:
                notes = s.exec(
                    select(AgentMessage).where(AgentMessage.session_id == chat_id, AgentMessage.kind == "notice")
                ).all()
                assert any("cleared" in (n.content or "") for n in notes)
            again = client.post(f"/api/v1/agent/sessions/{chat_id}/clear-taint").json()["data"]
            assert again == {"ok": True, "was_tainted": False}  # idempotent: nothing was gated
            assert client.post("/api/v1/agent/sessions/999999/clear-taint").status_code == 404
        finally:
            with Session(engine) as s:
                for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == chat_id)).all():
                    s.delete(m)
                s.delete(s.get(AgentSession, chat_id))
                s.commit()


def test_commands_are_listed_with_group_running_and_alias():
    with TestClient(app) as client:
        data = client.get("/api/v1/agent/commands").json()["data"]
        by_name = {c["name"]: c for c in data}
        assert by_name["btw"]["group"] == "Chat" and by_name["btw"]["running"] is True
        assert "steer" in by_name["btw"]["aliases"]
        assert by_name["compact"]["running"] is False
        assert by_name["status"]["running"] is True
        assert by_name["learn"]["group"] == "Learning"
        assert by_name["model"]["action"] == "model_picker"
        assert by_name["provider"]["action"] == "model_picker"


def test_btw_while_running_is_stored_as_a_side_note(monkeypatch):
    from sqlmodel import Session

    from app.api import agent as agent_api
    from app.foundation.db import engine
    from app.foundation.models import AgentMessage, AgentSession

    monkeypatch.setattr(agent_api.runner, "mail", lambda *_: None)
    with TestClient(app) as client:  # startup resets stale running chats; make ours after it
        chat = client.post("/api/v1/agent/sessions", json={"title": "btw test"}).json()["data"]
        with Session(engine) as s:
            row = s.get(AgentSession, chat["id"])
            row.status = "running"
            s.add(row)
            s.commit()
        try:
            out = client.post(f"/api/v1/agent/sessions/{chat['id']}/messages", json={"text": "/btw check the logs too"}).json()["data"]
            assert out["content"] == "check the logs too"
            assert out["data"]["lane"] == "steer" and out["data"]["state"] == "pending"
            with Session(engine) as s:
                row = s.get(AgentMessage, out["id"])
                assert row.kind == "user" and row.data["state"] == "pending"
        finally:
            with Session(engine) as s:
                row = s.get(AgentSession, chat["id"])
                row.status = "idle"
                s.add(row)
                s.commit()
            client.delete(f"/api/v1/agent/sessions/{chat['id']}")


def test_switching_a_parent_mode_moves_the_squad_but_keeps_their_profiles():
    from uuid import uuid4

    from sqlmodel import Session, select

    from app.agent import modes
    from app.foundation.db import engine
    from app.foundation.models import AgentEvent, AgentMessage, AgentSession

    modes.sync()
    a = modes.create(
        {
            "slug": f"squad-a-{uuid4().hex[:6]}",
            "name": "Squad A",
            "packs_start": [],
            "packs_allowed": [],
            "core_tools": ["vault_list"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    b = modes.create(
        {
            "slug": f"squad-b-{uuid4().hex[:6]}",
            "name": "Squad B",
            "packs_start": [],
            "packs_allowed": [],
            "core_tools": ["vault_list"],
            "autonomy_default": "ask",
            "autonomy_ceiling": "ask",
            "crew_default": 2,
            "crew_max": 2,
        }
    )
    with TestClient(app) as client:
        with Session(engine) as s:
            parent = AgentSession(title="squad parent", profile=a.profile_id, mode_id=a.id, autonomy="ask")
            s.add(parent)
            s.commit()
            s.refresh(parent)
            child = AgentSession(
                title="worker", profile="worker", mode_id=a.id, parent_id=parent.id, autonomy="yolo"
            )
            s.add(child)
            s.commit()
            s.refresh(child)
            pid, cid = parent.id, child.id
        try:
            # A crew member cannot be switched on its own: that would overwrite its agent profile.
            assert client.patch(f"/api/v1/agent/sessions/{cid}", json={"mode_id": b.id}).status_code == 409
            with Session(engine) as s:
                kid = s.get(AgentSession, cid)
                assert kid.mode_id == a.id and kid.profile == "worker"

            assert client.patch(f"/api/v1/agent/sessions/{pid}", json={"mode_id": b.id}).status_code == 200
            with Session(engine) as s:
                kid = s.get(AgentSession, cid)
                assert kid.mode_id == b.id and kid.profile == "worker"  # the mode moved, the identity did not
                assert kid.autonomy == "ask"  # clamped to B's ceiling
                assert s.get(AgentSession, pid).profile == b.profile_id
                note = [m for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == pid)).all() if m.content.startswith("[Mode changed]")]
                assert note and note[-1].data.get("auto") is True
            from app.agent.adapters.store_sql import SqlStore
            from app.core.messages import build_messages

            msgs = build_messages(SqlStore().read(pid))
            assert any(m["role"] == "user" and "[Mode changed]" in (m["content"] or "") for m in msgs)  # the model sees it
        finally:
            with Session(engine) as s:
                for session_id in (pid, cid):
                    for message in s.exec(select(AgentMessage).where(AgentMessage.session_id == session_id)).all():
                        s.delete(message)
                    for event in s.exec(select(AgentEvent).where(AgentEvent.session_id == session_id)).all():
                        s.delete(event)
                s.flush()
                s.delete(s.get(AgentSession, cid))
                s.delete(s.get(AgentSession, pid))
                s.commit()
    modes.remove(a.id)
    modes.remove(b.id)


def test_quick_command_is_stored_as_a_quick_turn(monkeypatch):
    from sqlmodel import Session, select

    from app.api import agent as agent_api
    from app.foundation.db import engine
    from app.foundation.models import AgentMessage, AgentSession

    monkeypatch.setattr(agent_api.runner, "submit", lambda *_: None)
    with TestClient(app) as client:
        chat = client.post("/api/v1/agent/sessions", json={"title": "quick test"}).json()["data"]
        try:
            out = client.post(
                f"/api/v1/agent/sessions/{chat['id']}/messages", json={"text": "/quick rename the file"}
            ).json()["data"]
            assert out["data"]["quick"] is True
            assert out["data"]["display"] == "/quick rename the file"
            assert "Quick rules" in out["content"]
        finally:
            with Session(engine) as s:
                for m in s.exec(select(AgentMessage).where(AgentMessage.session_id == chat["id"])).all():
                    s.delete(m)
                s.delete(s.get(AgentSession, chat["id"]))
                s.commit()


def test_a_cross_site_page_cannot_change_state():
    with TestClient(app) as client:
        bad = client.post("/api/v1/agent/plugins/guardrails/unload", headers={"Origin": "https://evil.example"})
        assert bad.status_code == 403
        assert client.get("/api/v1/health", headers={"Origin": "https://evil.example"}).status_code == 200
