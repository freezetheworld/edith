"""The self-growing-skills plugin (docs/35): after a successful multi-step browser task, keep the steps as a vault
skill (turn.end); and when the owner's request matches a saved skill, tell EDITH it exists so she loads it instead of
working it out from scratch (a prompt section)."""

import logging

from sqlmodel import Session, select

from app.agent.context import section
from app.core import Event
from app.features.skills import distill, match
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage

log = logging.getLogger("ext.skills")


@section("skills", 27)  # just before lessons (25) in the context tier, after the owner/environment facts
def skills_section(session, agent) -> str:
    if not settings.skills_enabled:
        return ""
    request = _last_owner_text(agent.id)
    if not request:
        return ""
    hits = match.relevant(request)
    if not hits:
        return ""
    lines = [
        "## You already have a skill for this",
        "Load it and follow it before working the task out from scratch:",
    ]
    for name, summary in hits:
        lines.append(f"- **{name}** — {summary}  (load with `use({name})`)")
    return "\n".join(lines)


def _last_owner_text(session_id: int) -> str:
    with Session(engine) as s:
        rows = list(
            s.exec(
                select(AgentMessage)
                .where(AgentMessage.session_id == session_id, AgentMessage.kind == "user")
                .order_by(AgentMessage.id.desc())
            ).all()
        )
    for m in rows:
        if not (m.data or {}).get("auto"):
            return (m.content or "")[:500]
    return ""


def install(scope) -> None:
    def ended(e: Event) -> None:
        if not settings.skills_enabled:
            return
        try:
            made = distill.distill(e.session, str((e.data or {}).get("reason") or ""))
            if made:
                log.info("kept a skill from a successful task: %s", made)
        except Exception:  # noqa: BLE001 — distillation is a bonus; it must never affect the owner's turn
            log.exception("skill distillation failed")

    scope.on("turn.end", ended)
