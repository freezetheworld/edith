"""Self-growing skills (docs/35): a successful browser turn becomes a skill, the owner's skill is never overwritten,
secrets are not captured, and a matching request surfaces the skill. Encodes the Facebook scenario so it stays working."""

from datetime import date

import pytest
from sqlmodel import Session

from app.features.skills import distill, match
from app.features.vault import store
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage


@pytest.fixture
def chat():
    with Session(engine) as s:
        from app.foundation.models import AgentSession

        row = AgentSession(title="skills test", profile="edith", autonomy="yolo")
        s.add(row)
        s.commit()
        s.refresh(row)
        return row.id


def _msg(session_id: int, kind: str, name: str = "", args: dict | None = None, content: str = "", auto: bool = False):
    data: dict = {}
    if name:
        data["name"] = name
    if args is not None:
        data["args"] = args
    if auto:
        data["auto"] = True
    with Session(engine) as s:
        s.add(AgentMessage(session_id=session_id, kind=kind, content=content, data=data))
        s.commit()


def _facebook_turn(session_id: int) -> None:
    _msg(session_id, "user", content="schedule a message to me on facebook")
    _msg(session_id, "tool", "browser_open", {"url": "https://facebook.com/messages"})
    _msg(session_id, "tool", "browser_click", {"name": "Your thread"})
    _msg(session_id, "tool", "browser_type", {"ref": "message box", "text": "hi there"})
    _msg(session_id, "tool", "browser_click", {"name": "Send"})
    _msg(session_id, "tool", "browser_read", {})


def test_a_successful_browser_turn_becomes_a_skill(chat, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "vault_dir", str(tmp_path / "vault"))
    monkeypatch.setattr(settings, "skills_min_steps", 4)
    _facebook_turn(chat)

    made = distill.distill(chat, reason="", today=date(2026, 11, 15))
    assert made == "facebook"
    body = store.read("skills/facebook.md")
    assert "facebook.com" in body and "`browser_open`" in body and distill.MARKER in body
    # The typed message body is NOT captured (never page content / typed values), only the field it went into.
    assert "hi there" not in body


def test_an_owner_authored_skill_is_never_overwritten(chat, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "vault_dir", str(tmp_path / "vault"))
    store.write("skills/facebook.md", "# My own facebook notes\nhand written, keep.\n")
    _facebook_turn(chat)

    assert distill.distill(chat, reason="", today=date(2026, 11, 15)) is None
    assert "hand written, keep." in store.read("skills/facebook.md")  # untouched


def test_failed_or_thin_turns_capture_nothing(chat, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "vault_dir", str(tmp_path / "vault"))
    _facebook_turn(chat)
    assert distill.distill(chat, reason="error") is None  # a failed turn is learning's job, not this
    monkeypatch.setattr(settings, "skills_min_steps", 50)
    assert distill.distill(chat, reason="") is None  # too few steps to be a real procedure


def test_a_matching_request_surfaces_the_skill():
    skills = [("facebook", "Do things on facebook.com in the browser — a message, a post, a check."),
              ("pdf", "Fill and read PDF forms.")]
    hits = match.relevant("can you send me a message on facebook", skills)
    assert hits and hits[0][0] == "facebook"
    # An unrelated request surfaces nothing (no false triggers).
    assert match.relevant("what is the weather today", skills) == []


def test_local_and_ip_hosts_grow_no_skill():
    """18 Nov: an eval run on 127.0.0.1 grew skills/127.md, and the next eval tasks loaded it first (docs/40)."""
    for url in ("http://127.0.0.1:8765/shop", "http://localhost:3100/agent", "http://[::1]:80/", "http://192.168.0.76/"):
        assert distill._domain([("browser_open", {"url": url})]) is None, url
    assert distill._domain([("browser_open", {"url": "https://www.linkedin.com/feed"})]) == "linkedin.com"
