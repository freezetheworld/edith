"""Team mode: one member chat holds many tasks, so each task's numbers must be cut to its own time, and a spawned
member is on the canvas before its first task."""

from datetime import UTC, datetime

from sqlmodel import Session

from app.features.crew import agents
from app.features.orchestra import metrics, spawn, tickets
from app.features.orchestra.models import AgentTask, Mission, TeamMember, Ticket
from app.foundation.db import engine
from app.foundation.models import AgentSession, UsageEvent


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 2, 1, hour, minute, tzinfo=UTC)


def test_a_members_tasks_split_its_chat_and_an_idle_member_is_drawn():
    spawn.ensure_lead()
    agents.sync()
    with Session(engine) as s:
        lead = AgentSession(title="team lead", profile="claude-lead", autonomy="yolo")
        chat = AgentSession(title="arkhic-2 · team member", profile="worker", status="idle")
        idle_chat = AgentSession(title="kritarch · team member", profile="worker", status="idle")
        s.add_all([lead, chat, idle_chat])
        s.commit()
        mission = Mission(session_id=lead.id, title="team", key_prefix="TEM")
        s.add(mission)
        s.commit()
        one = Ticket(mission_id=mission.id, key="TEM-1", title="one", size="S", state="done")
        two = Ticket(mission_id=mission.id, key="TEM-2", title="two", size="S", state="in_progress")
        s.add_all([one, two])
        s.commit()
        builder = TeamMember(mission_id=mission.id, name="arkhic-2", agent="arkhic", session_id=chat.id, created_at=at(9))
        reviewer = TeamMember(mission_id=mission.id, name="kritarch", agent="kritarch", session_id=idle_chat.id, created_at=at(9))
        s.add_all([builder, reviewer])
        s.commit()
        first = AgentTask(mission_id=mission.id, ticket_id=one.id, session_id=chat.id, member_id=builder.id, agent="arkhic-2",
                          role="build", status="done", started_at=at(10), finished_at=at(11), spec={"agent": "arkhic"})
        second = AgentTask(mission_id=mission.id, ticket_id=two.id, session_id=chat.id, member_id=builder.id, agent="arkhic-2",
                           role="build", status="running", started_at=at(12), spec={"agent": "arkhic"})
        s.add_all([first, second])
        s.commit()
        for hour, tokens in ((10, 100), (10, 50), (12, 7)):  # 150 tokens on the first task, 7 on the second
            s.add(UsageEvent(session_id=chat.id, prompt_tokens=tokens, completion_tokens=0, created_at=at(hour, 30)))
        s.commit()
        s.refresh(first)
        s.refresh(second)
        mission_id, chat_id = mission.id, chat.id

    # A member's tools read the ticket it works on NOW, not its first one (arkhic read ARC-1 while building ARC-5).
    assert tickets._ticket(chat_id)[1].key == "TEM-2"

    assert metrics.for_task(first)["tokens"]["prompt"] == 150
    assert metrics.for_task(second)["tokens"]["prompt"] == 7

    rows = {row["agent"]: row for row in metrics.mission_agents(mission_id)["agents"]}
    assert rows["arkhic-2"]["tokens"]["prompt"] == 157  # the chat's usage once, not once per task
    assert rows["arkhic-2"]["label"].endswith("Arkhic 2")
    assert rows["kritarch"]["running"] == [] and rows["kritarch"]["tickets"]["total"] == 0  # spawned, idle, already a node
    assert metrics.mission_agent_detail(mission_id, "kritarch", "yolo") is not None


def test_owner_notes_to_a_busy_lead_wait_in_order_and_are_read_once():
    """The owner is never refused while the lead works: notes queue, the lead's next tool call takes them all, once."""
    from app.features.orchestra import scheduler

    spawn.ensure_lead()
    with Session(engine) as s:
        lead = AgentSession(title="notes lead", profile="claude-lead", autonomy="yolo")
        s.add(lead)
        s.commit()
        mission = Mission(session_id=lead.id, title="notes", key_prefix="NTS", nodes=["claude"])
        s.add(mission)
        s.commit()
        mission_id = mission.id

    scheduler.add_note(mission_id, "use ncurses after all")
    scheduler.add_note(mission_id, "and keep it under 400 lines")
    taken = scheduler.take_notes(mission_id)
    assert [note.text for note in taken] == ["use ncurses after all", "and keep it under 400 lines"]
    assert scheduler.take_notes(mission_id) == []
    assert all(note.read_at for note in scheduler.notes(mission_id))
    assert scheduler.notes_prompt(taken).startswith("Messages, oldest first")
    assert "NOT FROM THE OWNER" not in scheduler.notes_prompt(taken)

    # A script with the token once posted work as if the owner had said it: API notes are marked as not the owner's.
    scheduler.add_note(mission_id, "polish your own code", source="api")
    (script,) = scheduler.take_notes(mission_id)
    assert script.source == "api" and scheduler.notes_prompt([script]).startswith("[NOT FROM THE OWNER")
