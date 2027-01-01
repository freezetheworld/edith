"""The canvas's one-pass agent aggregation (§15.3): grouping, running progress, ticket counts and handoffs."""

from datetime import UTC, datetime

from sqlmodel import Session, select

from app.features.crew import agents
from app.features.orchestra import metrics, spawn
from app.features.orchestra.models import AgentTask, Mission, Ticket
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession, UsageEvent


def at(hour: int) -> datetime:
    return datetime(2026, 1, 1, hour, tzinfo=UTC)


def test_one_node_per_agent_with_its_running_attempt_counts_and_handoffs():
    spawn.ensure_lead()
    agents.sync()
    with Session(engine) as s:
        chat = AgentSession(title="agents lead", profile="claude-lead", autonomy="yolo")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        mission = Mission(session_id=chat.id, title="agents", key_prefix="AGT")
        s.add(mission)
        s.commit()
        s.refresh(mission)
        done = Ticket(mission_id=mission.id, key="AGT-1", title="done", size="M", state="done")
        failed = Ticket(mission_id=mission.id, key="AGT-2", title="failed", size="S", state="changes_requested")
        active = Ticket(mission_id=mission.id, key="AGT-3", title="active", size="M", state="in_progress")
        s.add(done)
        s.add(failed)
        s.add(active)
        s.commit()
        for row in (done, failed, active):
            s.refresh(row)

        sessions = {}
        for name in ("s1", "s2", "s3", "s4"):
            session = AgentSession(title=name, profile="worker", status="idle")
            s.add(session)
            s.commit()
            s.refresh(session)
            sessions[name] = session.id
        running = AgentSession(title="s5", profile="worker", status="running", plan=[{"text": "a", "done": True}, {"text": "b", "done": False}])
        s.add(running)
        s.commit()
        s.refresh(running)
        sessions["s5"] = running.id

        tasks = [
            AgentTask(mission_id=mission.id, ticket_id=done.id, session_id=sessions["s1"], agent="arkhic", role="build", status="done", created_at=at(1)),
            AgentTask(mission_id=mission.id, ticket_id=done.id, session_id=sessions["s2"], agent="kritarch", role="review", status="done", created_at=at(2)),
            AgentTask(mission_id=mission.id, ticket_id=failed.id, session_id=sessions["s3"], agent="kritarch", role="build", status="done", created_at=at(3)),
            AgentTask(mission_id=mission.id, ticket_id=failed.id, session_id=sessions["s4"], agent="arkhic", role="fix", status="done", created_at=at(4)),
            AgentTask(mission_id=mission.id, ticket_id=active.id, session_id=sessions["s5"], agent="arkhic", role="build", status="running", created_at=at(5)),
        ]
        for task in tasks:
            s.add(task)
        s.add(AgentMessage(session_id=sessions["s1"], kind="tool", content="Created x.py", data={"name": "code_write", "status": "ok"}))
        s.add(AgentMessage(session_id=sessions["s2"], kind="tool", content="Ran pytest", data={"name": "code_run", "status": "ok"}))
        s.add(AgentMessage(session_id=sessions["s2"], kind="tool", content="Read x.py", data={"name": "code_read", "status": "ok"}))
        s.add(AgentMessage(session_id=sessions["s3"], kind="tool", content="Read y.py", data={"name": "code_read", "status": "ok"}))
        s.add(AgentMessage(session_id=sessions["s4"], kind="tool", content="Patched y.py", data={"name": "code_patch", "status": "ok"}))
        s.add(AgentMessage(session_id=sessions["s5"], kind="tool", content="Patched z.py", data={"name": "code_patch", "status": "ok"}))
        s.add(UsageEvent(session_id=sessions["s1"], provider_id=None, model="unknown", prompt_tokens=100, cached_prompt_tokens=20, completion_tokens=10))
        s.add(UsageEvent(session_id=sessions["s5"], provider_id=None, model="unknown", prompt_tokens=50, cached_prompt_tokens=0, completion_tokens=5))
        s.commit()
        s.refresh(tasks[-1])
        running_id = tasks[-1].id
        mission_id = mission.id
        chat_id = chat.id
        session_ids = list(sessions.values())

    out = metrics.mission_agents(mission_id)
    by_name = {row["agent"]: row for row in out["agents"]}
    assert [row["agent"] for row in out["agents"]] == ["arkhic", "kritarch"]  # first appearance gives the fan slot
    arkhic, kritarch = by_name["arkhic"], by_name["kritarch"]
    assert (arkhic["tickets"], kritarch["tickets"]) == (
        {"total": 3, "done": 1, "active": 1, "failed": 1},
        {"total": 2, "done": 1, "active": 0, "failed": 1},
    )
    assert arkhic["success_rate"] == 0.5 and kritarch["success_rate"] == 0.5
    assert arkhic["tool_calls"] == {"code_patch": 2, "code_write": 1}
    assert arkhic["tokens"] == {"prompt": 150, "cached": 20, "completion": 15}
    assert arkhic["cost_usd"] > 0  # no provider price: estimated from the price book (docs/43), never None or $0
    assert kritarch["cost_usd"] == 0.0
    (attempt,) = arkhic["running"]
    assert (attempt["task_id"], attempt["ticket_key"], attempt["role"]) == (running_id, "AGT-3", "build")
    assert attempt["progress"] == {"work": 25, "verified": 35, "reviewed": 0, "total": 60}
    assert attempt["last_tool"] == "Patched z.py"
    assert out["handoffs"] == [
        {"from": "arkhic", "to": "kritarch", "ticket_key": "AGT-1", "count": 1},
        {"from": "kritarch", "to": "arkhic", "ticket_key": "AGT-2", "count": 1},
    ]

    detail = metrics.mission_agent_detail(mission_id, "arkhic", "yolo")
    assert detail is not None and detail["overview"]["status"] == "running"
    assert detail["overview"]["success_rate"] == 0.5 and detail["overview"]["totals"]["tickets"]["total"] == 3
    assert [(row["key"], row["role"], row["progress"]["total"]) for row in detail["tickets"]] == [
        ("AGT-1", "build", 100),
        ("AGT-2", "fix", 35),
        ("AGT-3", "build", 60),
    ]
    (live,) = detail["live"]
    assert (live["task_id"], live["plan_done"], live["plan_total"], live["current_step"]) == (running_id, 1, 2, "b")
    assert detail["tools"]["by_tool"]["code_patch"] == {"calls": 2, "failures": 0, "avg_ms": 0}
    assert detail["tools"]["timeline"][0]["summary"] == "Patched z.py"
    assert detail["terminal"] == [] and detail["cost"]["per_ticket"][0]["cost_usd"] > 0
    assert metrics.mission_agent_detail(mission_id, "nobody", "yolo") is None

    # Leave no rows behind: other tests count every tool row in the test database.
    with Session(engine) as s:
        for task in s.exec(select(AgentTask).where(AgentTask.mission_id == mission_id)).all():
            s.delete(task)
        for ticket in s.exec(select(Ticket).where(Ticket.mission_id == mission_id)).all():
            s.delete(ticket)
        for message in s.exec(select(AgentMessage).where(AgentMessage.session_id.in_(session_ids))).all():
            s.delete(message)
        for event in s.exec(select(UsageEvent).where(UsageEvent.session_id.in_(session_ids))).all():
            s.delete(event)
        s.commit()
        for session_id in [*session_ids, chat_id]:
            if row := s.get(AgentSession, session_id):
                s.delete(row)
        if mission_row := s.get(Mission, mission_id):
            s.delete(mission_row)
        s.commit()
