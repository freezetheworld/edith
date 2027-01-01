"""Reviews on Claude: the verdict in Claude's answer lands on the ticket, edits are denied, and a Claude that cannot
run (out of usage) returns None so the crew reviewer takes the review."""

import asyncio
import json

from sqlmodel import Session

from app.features.claude import review as claude_review
from app.features.orchestra import tickets
from app.features.orchestra.models import AgentTask, Mission, Ticket
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentSession


def fake_claude(tmp_path, result: dict, code: int = 0):
    script = tmp_path / "claude"
    script.write_text(f"#!/bin/sh\nprintf '%s\\n' '{json.dumps(result)}'\nexit {code}\n")
    script.chmod(0o755)
    return str(script)


def test_a_claude_review_records_its_verdict_and_falls_back_when_claude_cannot_run(tmp_path, monkeypatch):
    with Session(engine) as s:
        chat = AgentSession(title="claude review", profile="worker")
        s.add(chat)
        s.commit()
        mission = Mission(session_id=chat.id, title="review", key_prefix="CRV")
        s.add(mission)
        s.commit()
        ticket = Ticket(mission_id=mission.id, key="CRV-1", title="size check", state="in_review", worktree=str(tmp_path))
        s.add(ticket)
        s.commit()
        task = AgentTask(mission_id=mission.id, ticket_id=ticket.id, title="review", agent="kritarch", role="review", worktree=str(tmp_path))
        s.add(task)
        s.commit()
        for row in (chat, ticket, task):
            s.refresh(row)
            s.expunge(row)

    answer = 'Looks wrong.\n```json\n{"verdict": "changes", "findings": [{"severity": "blocking", "file": "t.c", "line": 4, "text": "no check"}]}\n```'
    monkeypatch.setattr(settings, "claude_bin", fake_claude(tmp_path, {"type": "result", "result": answer, "is_error": False}))
    out = asyncio.run(claude_review.run(task, ticket, chat.id, 30))
    assert out and "Reviewed by Claude" in out
    review = tickets.find("CRV-1").review
    assert review["verdict"] == "changes" and review["by_task"] == task.id and review["findings"][0]["line"] == 4

    # It may read and run checks, never edit.
    assert {"Edit", "Write"} <= set(claude_review.argv("p")[claude_review.argv("p").index("--disallowedTools") + 1 :])

    # Out of usage: no answer, so the scheduler hands the review to the crew reviewer.
    monkeypatch.setattr(settings, "claude_bin", fake_claude(tmp_path, {"type": "result", "result": "limit reached", "is_error": True}, 1))
    assert asyncio.run(claude_review.run(task, ticket, chat.id, 30)) is None
