"""The Terminals panel: it must show what ran without changing how commands run, and keep obvious secrets out."""

import asyncio

import pytest
from sqlmodel import Session, select

from app import wiring
from app.agent.adapters.store_sql import SqlStore
from app.core.messages import build_messages
from app.features.shell.shell_run import run_shell
from app.features.terminals import recorder
from app.features.terminals.redact import MASK, redact
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage, AgentSession


@pytest.fixture
def sid():
    with Session(engine) as s:
        chat = AgentSession(title="terminals", autonomy="yolo")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        i = chat.id
    yield i
    with Session(engine) as s:
        for table in (AgentEvent, AgentMessage):
            for row in s.exec(select(table).where(table.session_id == i)).all():
                s.delete(row)
        s.flush()
        s.delete(s.get(AgentSession, i))
        s.commit()


def run_in_chat(sid, command, **kwargs):
    async def go():
        recorder.chat.set(sid)
        return await run_shell(command, "/tmp", **kwargs)

    return asyncio.run(go())


def test_a_command_is_recorded_with_its_output_and_stays_out_of_the_prompt(sid):
    result = run_in_chat(sid, "echo visible-output; exit 3")
    assert not result.ok and "visible-output" in result.text  # the tool's own answer is unchanged
    run = recorder.read([sid])[0]
    assert run["output"] == "visible-output\n" and run["exit"] == 3 and not run["running"]
    assert "visible-output" not in str(build_messages(SqlStore().read(sid)))


def test_a_command_that_ends_at_once_keeps_its_output(sid):  # the regression: it could end before the follower had looked
    for _ in range(20):
        run_in_chat(sid, "printf fast")
    assert [r["output"] for r in recorder.read([sid])] == ["fast"] * 20


def test_a_command_that_times_out_says_so(sid):
    run_in_chat(sid, "echo started; sleep 30", timeout=1)
    run = recorder.read([sid])[0]
    assert "Timed out" in run["note"] and "started" in run["output"]


@pytest.mark.parametrize(
    "secret",
    [
        "API_KEY=abc123def456",
        "password: hunter2hunter",
        "curl -H 'Authorization: Bearer abcdefgh12345678'",
        "postgres://me:hunter2@db.example/x",
        "sk-abcdefghijklmnopqrstuvwx",
        "ghp_abcdefghijklmnopqrstuvwxyz012345",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----",  # secret-scan: ok
    ],
)
def test_obvious_secrets_are_masked(secret):
    out = redact(secret)
    assert MASK in out
    for word in ("abc123def456", "hunter2", "abcdefgh12345678", "abcdefghijklmnopqrstuvwx", "OPENSSH PRIVATE KEY-----\nabc"):
        assert word not in out


def test_recording_stops_when_the_plugin_is_unloaded_but_the_command_still_runs(sid):
    kernel = wiring.build_kernel(None, titles=False)
    kernel.unmount("terminals")
    try:
        assert run_in_chat(sid, "echo still-runs").ok
        assert recorder.read([sid]) == []
    finally:
        kernel.remount("terminals")


def test_a_command_records_the_real_identity_and_working_directory(sid):
    run_in_chat(sid, "pwd")
    run = recorder.read([sid])[0]
    assert run["user"] == recorder.LOCAL_USER
    assert run["host"] == recorder.LOCAL_HOST
    assert run["cwd"] == "/tmp"


def test_home_is_shortened_in_the_prompt_like_a_shell():
    from pathlib import Path

    home = str(Path.home())
    assert recorder._display_cwd(home + "/Desktop/work", recorder.THIS_COMPUTER) == "~/Desktop/work"
    assert recorder._display_cwd(home, recorder.THIS_COMPUTER) == "~"
