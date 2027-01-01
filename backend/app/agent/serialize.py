from app.agent import live_bus as bus
from app.agent.registry import PROFILES
from app.foundation.config import settings
from app.foundation.models import AgentMessage, AgentSession, Project

PREVIEW = 900


def message_out(m: AgentMessage) -> dict:
    data = {k: v for k, v in m.data.items() if k != "result"}  # full page dumps stay server-side
    if m.kind == "tool" and "result" in m.data:
        data["preview"] = str(m.data["result"])[:PREVIEW]
    return {**m.model_dump(mode="json", exclude={"data"}), "data": data}


def session_out(a: AgentSession) -> dict:
    from app.agent import modes
    from app.features.budget.budget import BOOKKEEPING

    profile = PROFILES.get(a.profile)
    return {
        **a.model_dump(mode="json"),
        "goal_max_cycles": settings.goal_max_cycles,
        "max_steps": modes.step_limit(profile),  # what the runner enforces, cheap-mode halving included
        "bookkeeping": sorted(BOOKKEEPING),  # free rounds here too, so the meter and the backend count the same steps
        "mode": modes.summary(a),
    }


def announce_message(m: AgentMessage) -> None:
    bus.publish({"type": "message", "session_id": m.session_id, "message": message_out(m)})


def announce_session(a: AgentSession) -> None:
    bus.publish({"type": "session", "session": session_out(a)})


def announce_project(p: Project) -> None:
    bus.publish({"type": "project", "project": p.model_dump(mode="json")})
