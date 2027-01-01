"""Two Claude runs never share a session at once, and a Stop kills the whole process group."""

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.features.claude import engine, live, policy
from app.foundation.config import settings
from app.foundation.db import engine as db_engine
from app.foundation.models import AgentEvent, AgentSession

FAKE = Path(__file__).parent / "fake_claude.py"


@pytest.fixture
def root(tmp_path, monkeypatch):
    script = tmp_path / "claude"
    shutil.copy(FAKE, script)
    script.chmod(0o755)
    monkeypatch.setattr(settings, "claude_bin", str(script))
    monkeypatch.setattr(settings, "claude_timeout_s", 30)
    engine._running.clear()
    engine._locks.clear()
    with Session(db_engine) as s:
        chat = AgentSession(title="claude engine", autonomy="yolo")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        session_id = chat.id
    yield session_id, script
    live.kill_all()
    with Session(db_engine) as s:
        for row in s.exec(select(AgentEvent).where(AgentEvent.session_id == session_id)).all():
            s.delete(row)
        s.flush()
        s.delete(s.get(AgentSession, session_id))
        s.commit()
    engine._running.clear()
    engine._locks.clear()


def calls(script: Path) -> list[dict]:
    path = script.with_suffix(".argv")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_runs_share_one_live_process_in_order_and_settings_restart_it_with_resume(root):
    """docs/50 A: one process per chat, turns in order (never overlapping), a per-turn cost from the CLI's running
    total, and a setting the CLI reads only at start (the model) restarts it on the same session with --resume."""
    session_id, script = root

    async def go():
        both = await asyncio.gather(
            engine.run(session_id, "first task", autonomy="yolo"),
            engine.run(session_id, "second task", autonomy="yolo"),
        )
        engine.save_prefs(session_id, {"model": "opus"})
        third = await engine.run(session_id, "third task", autonomy="yolo")
        await live.close(session_id)
        return (*both, third)

    first, second, third = asyncio.run(go())
    assert first["ok"] and second["ok"] and third["ok"], (first, second, third)
    assert [first["result"], second["result"], third["result"]] == ["done: first task", "done: second task", "done: third task"]
    assert first["cost_usd"] == second["cost_usd"] == 0.02  # not the running total 0.04

    recorded = calls(script)
    procs = [entry for entry in recorded if entry["event"] == "proc"]
    starts = [entry for entry in recorded if entry["event"] == "start"]
    ends = [entry for entry in recorded if entry["event"] == "end"]
    assert len(procs) == 2 and len(starts) == len(ends) == 3
    assert "--session-id" in procs[0]["args"] and "--resume" not in procs[0]["args"]
    assert starts[0]["pid"] == starts[1]["pid"] == procs[0]["pid"]  # the second turn reused the live process
    assert starts[1]["t"] >= ends[0]["t"]  # it waited for the first turn, it did not overlap
    assert "--resume" in procs[1]["args"] and procs[1]["args"][procs[1]["args"].index("--model") + 1] == "opus"
    assert [turn["n"] for turn in engine.turns(session_id)] == [1, 2, 3]


def test_stop_interrupts_and_keeps_the_session_kill_ends_the_process_group(root):
    session_id, script = root
    child_file = script.with_suffix(".child")

    async def slow_then(action):
        child_file.unlink(missing_ok=True)
        task = asyncio.create_task(engine.run(session_id, "slow task", autonomy="yolo"))
        for _ in range(200):
            if engine.is_running(session_id) and child_file.exists():
                break
            await asyncio.sleep(0.05)
        assert child_file.exists(), "the fake Claude never started its child"
        child = int(child_file.read_text())
        assert await action(session_id)
        return await asyncio.wait_for(task, 15), child

    async def go():
        stopped, _ = await slow_then(engine.stop)
        pid = live.get(session_id).proc.pid
        after = await engine.run(session_id, "after", autonomy="yolo")
        same = live.get(session_id).proc.pid == pid
        killed, child = await slow_then(engine.kill)
        return stopped, after, same, killed, child

    stopped, after, same, killed, child = asyncio.run(go())
    assert stopped["status"] == "stopped" and not stopped["ok"]
    assert after["ok"] and same  # the interrupt kept the process and the session
    assert killed["status"] == "stopped" and live.get(session_id) is None
    for _ in range(100):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.02)
    else:
        raise AssertionError("the child process survived the kill: the process group was not killed")


def test_the_chat_tier_never_exceeds_its_autonomy_and_folders_stay_in_the_workspace(root, tmp_path, monkeypatch):
    """docs/50 B, the safety rules: a chosen tier is capped by the chat's autonomy, plan mode replaces the tier's
    permission mode, and a folder outside the Agent workspace or inside a credentials folder is refused."""
    session_id, _ = root
    engine.save_prefs(session_id, {"tier": "full"})
    assert engine.chat_tier(session_id, "yolo") == "full"
    assert engine.chat_tier(session_id, "ask") == "restricted"
    assert engine.chat_tier(session_id, "read_only") == "refused"
    assert engine.allowed_tiers("ask") == ["restricted", "tests"]
    argv = policy.build_argv("", "full", session_id="s", stream_input=True, plan=True)
    assert argv.count("--permission-mode") == 1 and argv[argv.index("--permission-mode") + 1] == "plan"

    base = tmp_path / "ws"
    (base / "proj").mkdir(parents=True)
    (base / ".ssh").mkdir()
    monkeypatch.setattr(engine.workspace, "root", lambda *a, **k: base)
    assert engine.save_prefs(session_id, {"cwd": "proj"})["cwd"] == str(base / "proj")
    for bad in (str(tmp_path), "../", ".ssh", "proj/../../"):
        with pytest.raises(ValueError):
            engine.save_prefs(session_id, {"cwd": bad})


def test_a_resume_waits_while_a_dying_process_still_holds_the_session(tmp_path):
    """What happened after a restart: the cut-off lead was still exiting, the resume started at once, and Claude refused
    it ("Session ID … is already in use"). A live holder is seen; a gone one is not."""
    (tmp_path / f"{os.getpid()}.json").write_text(json.dumps({"sessionId": "held"}))
    (tmp_path / "999999999.json").write_text(json.dumps({"sessionId": "stale"}))  # no such process
    assert engine.session_holder("held", tmp_path) == os.getpid()
    assert engine.session_holder("stale", tmp_path) is None
    assert engine.session_holder("other", tmp_path) is None
