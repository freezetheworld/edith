"""The verifier (§14.5): real commands in the ticket's worktree, a real diff for owns, and a hard timeout."""

import asyncio
import subprocess

import pytest
from sqlmodel import Session

from app.features.crew import agents
from app.features.orchestra import spawn, tickets, verifier, worktree
from app.features.orchestra.models import Mission, Ticket
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentSession


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(tickets, "schedule_mirror", lambda mission_id: None)
    monkeypatch.setattr(settings, "orchestra_worktrees", str(tmp_path / "worktrees"))
    spawn.ensure_lead()
    agents.sync()
    repo = tmp_path / "project"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Owner")
    git(repo, "config", "user.email", "owner@example.com")
    (repo / "README.md").write_text("base\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "base")
    key = tickets.next_key("VRF")
    path, branch, base = asyncio.run(worktree.create(repo, "main", f"m1-{key}", f"edith/{key}"))
    with Session(engine) as s:
        chat = AgentSession(title="verifier lead", profile="claude-lead", autonomy="yolo")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        mission = Mission(session_id=chat.id, title="verifier", repo=str(repo), key_prefix="TST")
        s.add(mission)
        s.commit()
        s.refresh(mission)
        ticket = Ticket(
            mission_id=mission.id,
            key=key,
            title="hello",
            state="in_progress",
            owns=["hello.py"],
            worktree=str(path),
            branch=branch,
            base_commit=base,
            criteria=[
                {"id": "c1", "text": "runs", "check": "command", "run": "python3 -c 'print(1)'"},
                {"id": "c2", "text": "fails", "check": "command", "run": "python3 -c 'raise SystemExit(3)'"},
                {"id": "c3", "text": "only owns", "check": "owns"},
            ],
        )
        s.add(ticket)
        s.commit()
        s.refresh(ticket)
        s.refresh(mission)
        s.expunge(ticket)
        s.expunge(mission)
    (path / "hello.py").write_text("print('hi')\n")
    (path / "outside.py").write_text("x = 1\n")
    asyncio.run(worktree.finalize(path, "EDITH TST-1 build t1: hello"))
    return ticket, mission


def test_command_and_owns_results_are_real_and_a_timeout_is_killed(world, monkeypatch):
    ticket, mission = world
    out = asyncio.run(verifier.verify(ticket, mission))
    by_id = {r["id"]: r for r in out["results"]}
    assert by_id["c1"]["passed"] is True and by_id["c1"]["exit"] == 0
    assert by_id["c2"]["passed"] is False and by_id["c2"]["exit"] == 3
    assert by_id["c3"]["passed"] is False and by_id["c3"]["files"] == ["outside.py"]
    assert out["passed"] is False

    ticket.criteria.append({"id": "c4", "text": "slow", "check": "command", "run": "sleep 5"})
    monkeypatch.setattr(verifier, "TIMEOUT_S", 0.3)
    slow = asyncio.run(verifier.verify(ticket, mission))
    by_id = {r["id"]: r for r in slow["results"]}
    assert by_id["c4"]["passed"] is False and by_id["c4"]["exit"] is None
    assert "Timed out" in by_id["c4"]["tail"]
