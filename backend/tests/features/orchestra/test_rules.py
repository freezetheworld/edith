"""Safety rules 1–3 and 5 (§11): what the spawn validator and the orchestra's routes must always refuse."""

import asyncio

import pytest
from sqlmodel import Session

from app.agent.registry import PROFILES
from app.features.crew import agents
from app.features.orchestra import router as orchestra_router
from app.features.orchestra import scheduler, spawn
from app.features.orchestra import tickets as ticketlib
from app.features.orchestra.models import Mission
from app.foundation.db import engine
from app.foundation.models import AgentSession

CLAUDE_TOOLS = {"delegate", "claude_ask", "claude_read", "claude_status"}


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(ticketlib, "schedule_mirror", lambda mission_id: None)
    spawn.ensure_lead()
    agents.sync()
    with Session(engine) as s:
        chat = AgentSession(title="rules lead", profile="claude-lead", autonomy="ask")
        s.add(chat)
        s.commit()
        s.refresh(chat)
        mission = Mission(session_id=chat.id, title="rules")
        s.add(mission)
        s.commit()
        s.refresh(mission)
        s.refresh(chat)  # commit expires the fields; refresh before the session closes
        s.expunge(mission)
        s.expunge(chat)
    return mission, chat, agents.sync()


@pytest.mark.parametrize(
    "case, message",
    [
        ("shared-writing", "isolation=shared"),
        ("unknown-agent", "No agent named"),
        ("bad-isolation", "isolation must be"),
        ("unknown-dependency", "There is no task"),
        ("no-delegate-or-claude", ""),
        ("discard-needs-owner", "Confirm"),
        ("no-approval-route", ""),
        ("owns-overlap", "owns overlap"),
    ],
)
def test_the_safety_rules_hold_in_the_spawn_validator_and_the_router(world, case, message):
    mission, parent, roster = world
    if case == "shared-writing":
        with pytest.raises(scheduler.SpecError, match=message):
            scheduler.check_spec(mission, parent, roster, {"goal": "x", "agent": "arkhic", "isolation": "shared"}, [])
    elif case == "unknown-agent":
        with pytest.raises(scheduler.SpecError, match=message):
            scheduler.check_spec(mission, parent, roster, {"goal": "x", "agent": "gandalf"}, [])
    elif case == "bad-isolation":
        with pytest.raises(scheduler.SpecError, match=message):
            scheduler.check_spec(mission, parent, roster, {"goal": "x", "isolation": "everywhere"}, [])
    elif case == "unknown-dependency":
        with pytest.raises(scheduler.SpecError, match=message):
            scheduler.check_spec(mission, parent, roster, {"goal": "x", "depends_on": [999999]}, [])
    elif case == "no-delegate-or-claude":  # rule 2: no loops, no fan-out explosion
        for who in roster.values():
            assert not (set(PROFILES[who.profile_id].tools) & CLAUDE_TOOLS), who.name
        assert not (set(PROFILES["worker"].tools) & CLAUDE_TOOLS)
    elif case == "discard-needs-owner":  # rule 5: no confirm, no deletion
        with pytest.raises(scheduler.SpecError, match=message):
            asyncio.run(scheduler.discard(999999, False))
    elif case == "no-approval-route":  # rule 1: no route of ours can answer an EDITH approval
        paths = {route.path for route in orchestra_router.router.routes}
        assert not any("approval" in path for path in paths)
    elif case == "owns-overlap":  # §14.7: two tickets whose owns overlap must not run at once
        a = ticketlib.create(mission, {"title": "A", "owns": ["backend/app/reports/**"]}, actor="owner")
        b = ticketlib.create(mission, {"title": "B", "owns": ["backend/app/reports/csv.py"]}, actor="owner")
        ticketlib.approve_plan(mission, "owner")
        ticketlib.transition(ticketlib.find(a.key), "in_progress", "system", "test")
        with pytest.raises(scheduler.SpecError, match=message):
            asyncio.run(scheduler.ticket_start(b.key))


def test_a_read_only_agent_may_use_the_shared_checkout(world):
    mission, parent, roster = world
    normal = scheduler.check_spec(
        mission, parent, roster, {"goal": "read the docs", "agent": "argonaut", "isolation": "shared"}, []
    )
    assert normal["isolation"] == "shared" and normal["budget"]["minutes"] > 0


def test_message_source_page_needs_the_browser_header_only():
    """Bug 2026-11-15: on Station (plain HTTP, no `tailscale serve`, so no x-forwarded-host and no Sec-Fetch-*) the
    owner's page messages were labelled "api", and the lead refused to start the mission."""
    from starlette.requests import Request

    from app.features.orchestra.router import message_source
    from app.foundation.config import settings

    def req(headers: dict) -> Request:
        return Request({"type": "http", "headers": [(k.encode(), v.encode()) for k, v in headers.items()]})

    assert message_source(req({"sec-fetch-site": "same-origin"})) == "page"
    assert message_source(req({"sec-fetch-site": "same-origin", "x-forwarded-host": "x"})) == "page"
    assert message_source(req({"origin": settings.cors_origins[0]})) == "page"  # plain-HTTP page: Origin only
    assert message_source(req({"origin": "http://evil.example"})) == "api"
    assert message_source(req({})) == "api"
    assert message_source(req({"sec-fetch-site": "cross-site", "x-forwarded-host": "x"})) == "api"
