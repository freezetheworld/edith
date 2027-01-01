"""docs/49: a login hands back the link and only a right code logs in; runs use the active account's folder, and a
session started on another account is not resumed."""

import asyncio
import shutil
from pathlib import Path

import pytest

from app.features.claude import accounts, policy

FAKE = Path(__file__).parent / "fake_login.py"


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "claude"
    shutil.copy(FAKE, script)
    script.chmod(0o755)
    monkeypatch.setattr(accounts.settings, "claude_bin", str(script))
    monkeypatch.setattr(accounts, "ACCOUNTS_DIR", tmp_path / "accounts")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "default"))
    yield tmp_path
    accounts.shutdown()


def test_login_with_code_then_switch(fake):
    async def go():
        started = await accounts.start_login("work")
        assert started["url"] == "https://claude.ai/oauth/authorize?state=abc"
        with pytest.raises(accounts.AccountError, match="did not finish"):
            await accounts.finish_login("work", "bad")
        with pytest.raises(accounts.AccountError, match="No login is waiting"):
            await accounts.finish_login("work", "GOOD#CODE")  # a failed code ends that login: a fresh link is needed
        await accounts.start_login("work")
        info = await accounts.finish_login("work", " GOOD#CODE \n")
        assert info["logged_in"] and info["email"] == "a@b.c" and not info["active"]
        assert not (await accounts.status("default"))["logged_in"]  # accounts never share a folder
        return info

    asyncio.run(go())
    assert accounts.env_for() == {"CLAUDE_CONFIG_DIR": str(fake / "default")}  # default: the backend's own folder
    accounts.set_active("work")
    env = policy.build_env(account_env=accounts.env_for())
    assert env["CLAUDE_CONFIG_DIR"] == str(fake / "accounts" / "work")
    with pytest.raises(accounts.AccountError):
        asyncio.run(accounts.remove("work"))  # the active account is kept
    with pytest.raises(accounts.AccountError):
        accounts.check_name("../etc")


def test_a_usage_limit_moves_the_task_to_the_next_account(fake, tmp_path, monkeypatch):
    """The 15 Nov freeze (docs/49 part 2): the active account at its limit must not stop Claude runs."""
    from sqlmodel import Session

    from app.features.claude import engine
    from app.foundation.db import engine as db_engine
    from app.foundation.models import AgentSession

    default = accounts.default_dir()
    default.mkdir(parents=True)
    (default / "fake-login").write_text("x")
    (default / "limited").write_text("x")
    work = accounts.ACCOUNTS_DIR / "work"
    work.mkdir(parents=True)
    (work / "fake-login").write_text("x")
    monkeypatch.setattr(engine, "SESSIONS_DIR", tmp_path / "sessions")
    with Session(db_engine) as s:
        chat = AgentSession(title="claude failover", autonomy="yolo")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        root = chat.id

    result = asyncio.run(engine.run(root, "do it", autonomy="yolo"))
    assert result["ok"] and result["result"] == "answered from work"
    assert any("default hit its limit" in n and "switched to work" in n for n in result["notes"])
    assert accounts.active() == "work"
    until = accounts.limits()["default"]["until"]
    assert 0 < until - __import__("time").time() <= 86400  # the next 6:40 UTC, not the one-hour fallback guess
    assert accounts.reset_at("resets 6:40am (UTC)", now=0) == 6 * 3600 + 40 * 60
