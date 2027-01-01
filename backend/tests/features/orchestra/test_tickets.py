"""The ticket state machine (§14.3): one row per move, the rework loop, and the rules only the owner may break."""

import pytest
from sqlmodel import Session, select

from app.features.crew import agents
from app.features.orchestra import spawn, tickets
from app.features.orchestra.models import Mission, Ticket, TicketEvent
from app.foundation.db import engine
from app.foundation.models import AgentSession


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(tickets, "schedule_mirror", lambda mission_id: None)
    spawn.ensure_lead()
    agents.sync()
    with Session(engine) as s:
        chat = AgentSession(title="tickets lead", profile="claude-lead", autonomy="ask")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        mission = Mission(session_id=chat.id, title="tickets", key_prefix="TST")
        s.add(mission)
        s.commit()
        s.refresh(mission)
        s.expunge(mission)
    return mission


def state_events(key: str) -> list[TicketEvent]:
    with Session(engine) as s:
        ticket = s.exec(select(Ticket).where(Ticket.key == key)).first()
        return list(
            s.exec(
                select(TicketEvent)
                .where(TicketEvent.ticket_id == ticket.id, TicketEvent.kind == "state")
                .order_by(TicketEvent.id)
            ).all()
        )


def move(ticket: Ticket, to: str, actor: str = "system", why: str = "test"):
    before = len(state_events(ticket.key))
    tickets.transition(ticket, to, actor, why)
    assert len(state_events(ticket.key)) == before + 1  # exactly one row per state change


def test_the_happy_path_and_the_rework_loop_write_one_event_per_move(world):
    a = tickets.create(
        world,
        {
            "title": "A: build the export",
            "description": "Export reports as CSV.",
            "size": "M",
            "owns": ["reports/**"],
            "criteria": [{"id": "c1", "text": "tests pass", "check": "command", "run": "pytest -q"}],
        },
        actor="claude",
    )
    b = tickets.create(
        world,
        {"title": "B: document it", "description": "Write the docs.", "size": "S", "depends_on": [a.id]},
        actor="claude",
    )
    assert a.state == "proposed" and b.state == "proposed"

    tickets.approve_plan(world, "owner")
    assert tickets.find(a.key).state == "ready"
    assert tickets.find(b.key).state == "backlog"  # its dependency is not done

    a = tickets.find(a.key)
    move(a, "in_progress")
    move(a, "verifying")
    move(a, "changes_requested")
    move(a, "in_progress")
    move(a, "verifying")
    move(a, "in_review")
    move(a, "approved", "reviewer")
    move(a, "done")
    assert tickets.find(a.key).state == "done" and tickets.find(a.key).done_at is not None
    assert tickets.find(b.key).state == "ready"  # done promotes its dependents

    with pytest.raises(tickets.TicketError):
        tickets.transition(tickets.find(b.key), "done", "owner", "skipped the work")


def test_forcing_approved_past_failing_criteria_is_owner_only(world):
    ticket = tickets.create(
        world,
        {
            "title": "Failing checks",
            "size": "M",
            "criteria": [
                {"id": "c1", "text": "tests", "check": "command", "run": "false"},
                {"id": "c2", "text": "looks right", "check": "review"},
            ],
        },
        actor="owner",
    )
    tickets.approve_plan(world, "owner")
    ticket = tickets.find(ticket.key)
    move(ticket, "in_progress")
    move(ticket, "verifying")
    tickets.set_criteria_result(ticket, "c1", {"passed": False, "exit": 1, "ms": 5, "tail": "failed"})
    move(ticket, "in_review", "system", "checked")
    with pytest.raises(tickets.TicketError, match="Only the owner"):
        tickets.transition(ticket, "approved", "claude", "force it")
    tickets.transition(ticket, "approved", "owner", "the owner accepted it")


def test_the_overlap_guard_compares_owns_prefixes():
    assert tickets.overlap(["backend/app/reports/**"], ["backend/app/reports/csv.py"])
    assert not tickets.overlap(["backend/app/reports/**"], ["frontend/src/**"])
    assert not tickets.overlap([], ["anything"])  # nothing claimed, nothing to collide with


def test_a_review_without_a_verdict_changes_nothing_and_a_later_approve_lands(world, monkeypatch):
    """What happened on the arcade run: a reviewer ran out of steps, the ticket was sent back as if rejected, and an
    approve that came after a failed attempt could not move a ticket out of changes_requested."""
    from app.features.orchestra import scheduler, verifier
    from app.features.orchestra.models import AgentTask

    monkeypatch.setattr(tickets, "schedule_mirror", lambda mission_id: None)
    ticket = tickets.create(world, {"title": "game", "description": "x", "size": "S"}, actor="claude")
    tickets.approve_plan(world, "owner")
    ticket = tickets.find(ticket.key)
    for to in ("in_progress", "verifying", "in_review"):
        move(ticket, to)
    review = AgentTask(id=990001, mission_id=world.id, ticket_id=ticket.id, role="review", agent="kritarch")
    import asyncio

    asyncio.run(scheduler._ticket_after(review, tickets.find(ticket.key), world, "done", {}))  # no review_verdict call
    assert tickets.find(ticket.key).state == "in_review"

    move(tickets.find(ticket.key), "changes_requested")  # e.g. a fix attempt failed on a provider outage
    verifier.apply_verdict(tickets.find(ticket.key), "approve", [], 990002)
    assert tickets.find(ticket.key).state == "approved"
