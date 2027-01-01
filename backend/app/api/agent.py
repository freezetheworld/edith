import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session, col, func, select
from sqlmodel import delete as sql_delete

from app.agent import commands, modes, plugin_catalog, runner
from app.agent import live_bus as bus
from app.agent.adapters import rows, store_sql
from app.agent.registry import PROFILES, TOOLS
from app.agent.serialize import announce_message, announce_session, message_out, session_out
from app.core import PluginBusy
from app.features.code import changes as code_changes
from app.features.inbox import plugin as inbox
from app.features.modes import automode
from app.features.safety import decide as policy
from app.features.safety import injection
from app.foundation.config import settings
from app.foundation.db import get_session
from app.foundation.models import (
    AgentEvent,
    AgentMessage,
    AgentSession,
    MessageCreate,
    Meta,
    Project,
    Provider,
    SessionCreate,
    SessionUpdate,
    UsageEvent,
)
from app.providers import pricing

router = APIRouter(prefix="/agent", tags=["agent"])


def _get(session: Session, session_id: int) -> AgentSession:
    agent = session.get(AgentSession, session_id)
    if not agent:
        raise HTTPException(404, "not_found")
    return agent


def _check(autonomy: str | None = None, profile: str | None = None) -> None:
    if autonomy is not None and autonomy not in policy.AUTONOMY:
        raise HTTPException(422, "Autonomy must be read_only, ask or yolo.")
    if profile is not None and profile not in PROFILES:
        raise HTTPException(422, "Unknown agent profile.")


def _message(m: AgentMessage) -> dict:
    return message_out(m)


@router.get("/profiles")
def profiles() -> dict:
    return {
        "data": [
            {"id": p.id, "label": p.label, "description": p.description, "tools": p.tools}
            for p in PROFILES.values()
            if not p.hidden
        ]
    }


@router.get("/tools")
def tools() -> dict:
    owners = {tool: row["name"] for row in runner.get_kernel().status() for tool in row["owns"].get("tools", [])}
    return {
        "data": [
            {
                "name": t.name,
                "description": t.description,
                "risk": t.risk if isinstance(t.risk, str) else "act",  # dynamic risks are shown as act
                "plugin": owners.get(t.name, ""),
            }
            for t in TOOLS.values()
        ]
    }


@router.get("/sessions")
def list_sessions(session: Session = Depends(get_session)) -> dict:
    """The 100 latest chats, and apart from them the 30 latest scheduled runs: the chat list leaves runs out (they are in
    the navbar calendar), but a run opened from there must be known to the page, and runs must not push chats off (docs/41)."""
    base = select(AgentSession).where(AgentSession.profile != "claude-lead")  # a mission's lead chat is shown on /claude
    latest = AgentSession.updated_at.desc()
    chats = session.exec(base.where(AgentSession.job_id.is_(None)).order_by(latest).limit(100)).all()
    runs = session.exec(base.where(AgentSession.job_id.is_not(None)).order_by(latest).limit(30)).all()
    return {"data": [session_out(a) for a in sorted([*chats, *runs], key=lambda a: a.updated_at, reverse=True)]}


def default_autonomy(session: Session) -> str:
    """The mode you last chose. New chats (web, notch, voice) start there instead of always at "ask"."""
    row = session.get(Meta, "default_autonomy")
    value = policy.YOLO if row and row.value == "auto" else (row.value if row else "")  # "auto" is yolo's old name
    return value if value in policy.AUTONOMY else policy.ASK


def remember_autonomy(session: Session, value: str) -> None:
    row = session.get(Meta, "default_autonomy") or Meta(key="default_autonomy")
    row.value = value
    session.add(row)


# The crew sizes the composer offers (see frontend lib/agent.ts CREW_MODES). One request may start this many agents at once.
CREW_SIZES = (2, 4, 6, 8)


def _check_crew_size(value: int | None) -> None:
    if value is not None and value not in CREW_SIZES:
        raise HTTPException(422, "Crew size must be 2, 4, 6 or 8.")


REASONING = ("", "on", "off", "low", "medium", "high")


def _check_reasoning(value: str | None) -> None:
    if value is not None and value not in REASONING:
        raise HTTPException(422, "Reasoning must be auto, on/off, or low/medium/high.")


def default_crew_size(session: Session) -> int:
    """The size you last chose. New chats start there too."""
    row = session.get(Meta, "default_crew_size")
    try:
        value = int(row.value) if row else 0
    except ValueError:
        value = 0
    return value if value in CREW_SIZES else 4


def remember_crew_size(session: Session, value: int) -> None:
    row = session.get(Meta, "default_crew_size") or Meta(key="default_crew_size")
    row.value = str(value)
    session.add(row)


FRESH_AFTER_IDLE_S = 30 * 60  # a message after this long in a quiet chat is treated as a new task


def _idle_for(since: datetime | None) -> float:
    if since is None:
        return 0.0
    when = since if since.tzinfo else since.replace(tzinfo=UTC)
    return (datetime.now(UTC) - when).total_seconds()


def _auto_switch(session: Session, agent: AgentSession, text: str):
    """Switch this chat to the custom mode a task clearly belongs to. Rules only: no model call, no tokens."""
    if not agent.auto_mode or agent.parent_id:
        return None
    mode, hits = automode.choose(text, modes.for_session(agent))
    if mode is None or mode.id == agent.mode_id:
        return None
    agent.mode_id = mode.id
    agent.profile = mode.profile_id
    agent.reasoning = mode.reasoning_default or agent.reasoning
    agent.autonomy = modes.clamp_autonomy(agent.autonomy, mode.autonomy_ceiling)
    agent.crew_size = min(agent.crew_size or mode.crew_max, mode.crew_max)
    if not agent.provider_id and not agent.model:
        agent.provider_id, agent.model = mode.provider_id, mode.model or ""
    return mode, hits


@router.get("/default-autonomy")
def get_default_autonomy(session: Session = Depends(get_session)) -> dict:
    return {"data": {"autonomy": default_autonomy(session), "crew_size": default_crew_size(session)}}


def _plugin_row(row: dict) -> dict:
    """What the Plugins page shows: what it is, its state, and everything it brings."""
    about = plugin_catalog.about(row["name"])
    return {**row, "title": about.title, "summary": about.summary, "group": about.group, "caution": about.caution}


@router.get("/plugins")
def list_plugins() -> dict:
    """What is loaded: a plugin waiting silently, or one that failed to start, must be visible. Ordered as the page groups them."""
    rows = [_plugin_row(r) for r in runner.get_kernel().status()]
    return {"data": sorted(rows, key=lambda r: plugin_catalog.GROUPS.index(r["group"]))}


def _switchable_plugin(name: str) -> dict:
    row = next((r for r in runner.get_kernel().status() if r["name"] == name), None)
    if not row:
        raise HTTPException(404, "not_found")
    if row["required"]:
        raise HTTPException(409, "The system cannot run without this plugin.")
    return row


def _plugin_status(name: str) -> dict:
    return next(r for r in runner.get_kernel().status() if r["name"] == name)


async def _unload_when_quiet(name: str) -> None:
    try:
        # Next's proxy gives up after 30 s and the dashboard would report the backend as down, so answer well before that.
        await runner.get_kernel().unmount_when_quiet(name, timeout=20.0)
    except PluginBusy as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/plugins/{name}/unload")
async def unload_plugin(name: str) -> dict:
    """Waits for a moment when no chat is mid-step, so nothing disappears under a running tool, and refuses (409) if none
    comes in time. Stays off across restarts."""
    _switchable_plugin(name)
    await _unload_when_quiet(name)
    plugin_catalog.remember(name, off=True)
    bus.publish({"type": "panels_changed"})  # a plugin may have taken its panel with it
    return {"data": _plugin_status(name)}


@router.post("/plugins/{name}/reload")
async def reload_plugin(name: str) -> dict:
    row = _switchable_plugin(name)
    kernel = runner.get_kernel()
    if row["state"] == "active":
        await _unload_when_quiet(name)
    kernel.remount(name)
    plugin_catalog.remember(name, off=False)
    bus.publish({"type": "panels_changed"})
    return {"data": _plugin_status(name)}


class ModeBody(BaseModel):
    slug: str = ""
    name: str = ""
    emoji: str = "🧠"
    description: str = ""
    instructions: str = ""
    packs_start: list[str] = Field(default_factory=list)
    packs_allowed: list[str] = Field(default_factory=list)
    core_tools: list[str] = Field(default_factory=list)
    disabled_tools: list[str] = Field(default_factory=list)
    tier: str = "paid"
    autonomy_default: str = "ask"
    autonomy_ceiling: str = "ask"
    reasoning_default: str = ""
    provider_id: int | None = None
    model: str = ""
    crew_default: int = 4
    crew_max: int = 4
    max_steps: int = 0
    temperature: float | None = None


class ModePatch(BaseModel):
    slug: str | None = None
    name: str | None = None
    emoji: str | None = None
    description: str | None = None
    instructions: str | None = None
    packs_start: list[str] | None = None
    packs_allowed: list[str] | None = None
    core_tools: list[str] | None = None
    disabled_tools: list[str] | None = None
    tier: str | None = None
    autonomy_default: str | None = None
    autonomy_ceiling: str | None = None
    reasoning_default: str | None = None
    provider_id: int | None = None
    model: str | None = None
    crew_default: int | None = None
    crew_max: int | None = None
    max_steps: int | None = None
    temperature: float | None = None


def _mode_or_404(mode_id: int):
    mode = modes.get(mode_id)
    if not mode:
        raise HTTPException(404, "mode_not_found")
    return mode


@router.get("/modes")
def list_modes(session: Session = Depends(get_session)) -> dict:
    if not modes.MODES:
        modes.sync()
    defaults = modes.edith_defaults(session)
    rows = sorted(modes.MODES.values(), key=lambda m: (not m.is_default, not m.is_builtin, m.name.lower()))
    return {"data": [modes.mode_out(m, defaults) for m in rows]}


@router.get("/modes/{mode_id}")
def get_mode(mode_id: int, session: Session = Depends(get_session)) -> dict:
    return {"data": modes.mode_out(_mode_or_404(mode_id), modes.edith_defaults(session))}


@router.post("/modes", status_code=201)
def create_mode(body: ModeBody) -> dict:
    try:
        mode = modes.create(body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"data": modes.mode_out(mode)}


@router.patch("/modes/{mode_id}")
def update_mode(mode_id: int, body: ModePatch) -> dict:
    current = _mode_or_404(mode_id)
    if current.is_builtin:
        raise HTTPException(409, "Built-in modes cannot be edited. Duplicate it to customise.")
    try:
        mode = modes.update(mode_id, body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(404, "mode_not_found") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"data": modes.mode_out(mode)}


@router.delete("/modes/{mode_id}", status_code=204)
def delete_mode(mode_id: int, session: Session = Depends(get_session)) -> None:
    current = _mode_or_404(mode_id)
    if current.is_builtin:
        raise HTTPException(409, "Built-in modes cannot be deleted.")
    if current.is_default:
        raise HTTPException(409, "Choose another default mode before deleting this one.")
    try:
        changed = modes.remove(mode_id)
    except PermissionError as exc:
        raise HTTPException(409, "Built-in and default modes cannot be deleted.") from exc
    for chat_id in changed:
        chat = session.get(AgentSession, chat_id)
        if not chat:
            continue
        row = AgentMessage(
            session_id=chat_id,
            kind="notice",
            content=f"The {current.name} mode was deleted. This chat is back on the default mode.",
        )
        chat.updated_at = datetime.now(UTC)
        session.add(chat)
        session.add(row)
        session.commit()
        session.refresh(row)
        session.refresh(chat)
        announce_message(row)
        announce_session(chat)


@router.post("/modes/{mode_id}/duplicate", status_code=201)
def duplicate_mode(mode_id: int) -> dict:
    _mode_or_404(mode_id)
    try:
        mode = modes.duplicate(mode_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"data": modes.mode_out(mode)}


@router.post("/modes/{mode_id}/default")
def default_mode(mode_id: int, session: Session = Depends(get_session)) -> dict:
    _mode_or_404(mode_id)
    return {"data": modes.mode_out(modes.set_default(mode_id), modes.edith_defaults(session))}


@router.get("/modes/{mode_id}/versions")
def mode_versions(mode_id: int) -> dict:
    _mode_or_404(mode_id)
    return {"data": modes.versions(mode_id)}


@router.post("/modes/{mode_id}/restore/{version}")
def restore_mode(mode_id: int, version: int) -> dict:
    current = _mode_or_404(mode_id)
    if current.is_builtin:
        raise HTTPException(409, "Built-in modes cannot be restored.")
    try:
        return {"data": modes.mode_out(modes.restore(mode_id, version))}
    except KeyError as exc:
        raise HTTPException(404, "version_not_found") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/sessions", status_code=201)
def create_session(body: SessionCreate, remember_default: bool = True, session: Session = Depends(get_session)) -> dict:
    """`?remember_default=false` sets autonomy and crew size for this chat only, leaving the new-chat defaults alone."""
    _check(body.autonomy, body.profile)
    _check_crew_size(body.crew_size)
    _check_reasoning(body.reasoning)
    if body.project_id is not None and not session.get(Project, body.project_id):
        raise HTTPException(422, "That project does not exist.")
    mode = modes.get(body.mode_id) if body.mode_id is not None else modes.default()
    if body.mode_id is not None and mode is None:
        raise HTTPException(422, "That agent mode does not exist.")
    if mode:
        body.mode_id = mode.id
        body.profile = mode.profile_id
    edith = modes.is_edith(mode)
    if body.autonomy is None:
        body.autonomy = default_autonomy(session) if edith or not mode else mode.autonomy_default
    elif remember_default:
        remember_autonomy(session, body.autonomy)
    body.autonomy = modes.clamp_autonomy(body.autonomy, mode.autonomy_ceiling if mode else "yolo")
    if body.crew_size is None:
        body.crew_size = default_crew_size(session) if edith or not mode else mode.crew_default
    elif remember_default:
        remember_crew_size(session, body.crew_size)
    if mode:
        body.crew_size = min(body.crew_size, mode.crew_max)
    if body.reasoning is None:
        body.reasoning = mode.reasoning_default if mode else ""
    if mode and body.provider_id is None and not body.model:
        body.provider_id, body.model = mode.provider_id, mode.model
    agent = AgentSession.model_validate(body)
    session.add(agent)
    session.commit()
    session.refresh(agent)
    return {"data": session_out(agent)}


@router.get("/sessions/{session_id}")
def get_session_detail(
    session_id: int, limit: int = 200, before: int | None = None, session: Session = Depends(get_session)
) -> dict:
    """The newest `limit` messages (or the `limit` before message id `before`), oldest first, so long chats stay light."""
    agent = _get(session, session_id)
    q = select(AgentMessage).where(AgentMessage.session_id == session_id)
    if before:
        q = q.where(AgentMessage.id < before)
    rows = list(session.exec(q.order_by(AgentMessage.id.desc()).limit(limit + 1)).all())
    more = len(rows) > limit
    rows = rows[:limit][::-1]
    return {"data": {**session_out(agent), "messages": [_message(m) for m in rows], "has_more": more}}


@router.get("/sessions/{session_id}/changes")
def get_session_changes(session_id: int, session: Session = Depends(get_session)) -> dict:
    """Every file this chat and its crew changed, one entry per file: the latest diff and how many calls touched it."""
    _get(session, session_id)
    children = session.exec(select(AgentSession.id).where(AgentSession.parent_id == session_id)).all()
    ids = [session_id, *[child for child in children if child]]
    rows = session.exec(
        select(AgentMessage)
        .where(AgentMessage.session_id.in_(ids), AgentMessage.kind == "tool")
        .order_by(AgentMessage.id)
    ).all()
    return {"data": code_changes.of(rows)}


@router.patch("/sessions/{session_id}")
def update_session(
    session_id: int, body: SessionUpdate, remember_default: bool = True, session: Session = Depends(get_session)
) -> dict:
    """`?remember_default=false` changes autonomy or crew size for this chat only, not the new-chat defaults."""
    _check(body.autonomy)
    _check_crew_size(body.crew_size)
    _check_reasoning(body.reasoning)
    agent = _get(session, session_id)
    if body.mode_id is not None and agent.parent_id and body.mode_id != agent.mode_id:
        raise HTTPException(
            409, "This is a crew member's chat; change the mode on the parent conversation so the whole squad follows."
        )
    if body.project_id is not None and not session.get(Project, body.project_id):
        raise HTTPException(422, "That project does not exist.")

    old_autonomy = agent.autonomy
    mode = modes.for_session(agent)
    switched = body.mode_id is not None and body.mode_id != agent.mode_id
    if body.auto_mode is not None:
        agent.auto_mode = body.auto_mode
    elif body.mode_id is not None:
        agent.auto_mode = False  # a mode you pick yourself is pinned; send auto_mode=true to release it
    if body.mode_id is not None:
        mode = modes.get(body.mode_id)
        if mode is None:
            raise HTTPException(422, "That agent mode does not exist.")
    if switched and mode:
        agent.mode_id = mode.id
        agent.profile = mode.profile_id
        agent.reasoning = mode.reasoning_default
        agent.crew_size = default_crew_size(session) if modes.is_edith(mode) else mode.crew_default
        agent.autonomy = default_autonomy(session) if modes.is_edith(mode) else mode.autonomy_default
        agent.crew_size = min(agent.crew_size, mode.crew_max)
        if not agent.provider_id and not agent.model:
            agent.provider_id, agent.model = mode.provider_id, mode.model or ""

    patch = {k: v for k, v in body.model_dump(exclude_unset=True).items() if k != "mode_id"}
    agent.sqlmodel_update(patch)
    agent.autonomy = modes.clamp_autonomy(agent.autonomy, mode.autonomy_ceiling if mode else "yolo")
    if mode:
        agent.crew_size = min(agent.crew_size or mode.crew_max, mode.crew_max)

    if body.autonomy is not None and remember_default:
        remember_autonomy(session, agent.autonomy)
    if body.crew_size is not None and remember_default:
        remember_crew_size(session, agent.crew_size)
    if body.title is not None:
        agent.title_set = True  # a title you wrote is never overwritten
    changed = []
    if agent.autonomy != old_autonomy:
        from app.features.crew import agents

        agents.sync()
        changed = agents.retarget(session, agent.id, agent.autonomy)  # its agents follow, running ones too
    if switched and mode:
        # The parent conversation changed mode: every member of its squad follows, but keeps its own agent profile
        # and tools. The mode is the conversation's, not the crew member's identity.
        for kid in session.exec(select(AgentSession).where(AgentSession.parent_id == agent.id)).all():
            kid.mode_id = mode.id
            kid.autonomy = modes.clamp_autonomy(kid.autonomy, mode.autonomy_ceiling)
            session.add(kid)
            if kid.id not in {c.id for c in changed}:
                changed.append(kid)
    session.add(agent)
    session.commit()
    session.refresh(agent)
    announce_session(agent)
    if switched and mode:
        # A mode change must be in the transcript, not only in the system prompt: the model may already have answered an
        # earlier model call under the old mode, and a later answer can anchor on it. This auto user note is imported by
        # the core's store and is what the next model call reads, even mid-turn.
        rows.add(
            agent.id,
            "user",
            f"[Mode changed] The conversation's mode is now “{mode.name}”. Earlier answers that named a different mode "
            "are out of date. The new instructions apply from the next model call; new tools take effect from the next turn.",
            {"auto": True, "display": f"Mode switched to {mode.name}"},
        )
    for kid in changed:
        session.refresh(kid)
        announce_session(kid)
    return {"data": session_out(agent)}


@router.get("/commands")
def list_commands() -> dict:
    return {
        "data": [
            {
                "name": c.name,
                "usage": c.usage,
                "description": c.description,
                "group": c.group,
                "running": c.running,
                "aliases": list(c.aliases),
                "action": c.action,
            }
            for c in commands.COMMANDS.values()
        ]
    }


def _notice(session: Session, agent: AgentSession, text: str) -> dict:
    row = AgentMessage(session_id=agent.id, kind="notice", content=text)
    agent.updated_at = datetime.now(UTC)
    session.add(agent)
    session.add(row)
    session.commit()
    session.refresh(row)
    announce_message(row)
    return {"data": _message(row)}


@router.post("/sessions/{session_id}/messages", status_code=201)
def send_message(session_id: int, body: MessageCreate, session: Session = Depends(get_session)) -> dict:
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "Write a message first.")
    agent = _get(session, session_id)
    if agent.sealed and not text.startswith("/"):
        raise HTTPException(409, "This chat is sealed at its token ceiling. Start a fresh chat to continue.")
    data: dict = {}
    parsed = commands.parse(text)
    cmd = commands.resolve(parsed[0]) if parsed else None
    if parsed and cmd and cmd.name == "btw" and agent.status == "running":
        note = parsed[1].strip()
        if not note:
            return _notice(session, agent, "Use /btw followed by the note you want to add while she works.")
        return _mailbox_message(session, agent, MessageCreate(text=note, lane="steer"))
    if parsed:
        name, args = parsed
        if name == "stop":
            runner.stop(session_id)
            return _notice(session, agent, "Stopping…")
        if not cmd:
            return _notice(session, agent, f"Unknown command /{name}. Type /help.")
        if agent.status == "running" and not cmd.running:
            raise HTTPException(409, f"/{name} waits until the agent finishes. Use /btw for a side note now, or /stop.")
        result = cmd.handler(session, agent, args)
        session.refresh(agent)
        announce_session(agent)
        if not result.prompt:
            return _notice(session, agent, result.notice) if result.notice else {"data": None}
        if result.notice:
            session.add(AgentMessage(session_id=session_id, kind="notice", content=result.notice))
        text, data = result.prompt, {"display": result.display or body.text.strip(), **result.data}
    if agent.status == "running":
        if parsed:
            raise HTTPException(409, "The agent is still working. Stop it or wait for it to finish.")
        return _mailbox_message(session, agent, body)
    # A new task may belong to a specialised mode. Rules only, before any model call, so it costs no tokens.
    task_like = not parsed or (cmd is not None and cmd.name in ("goal", "quick"))
    idle_since = agent.updated_at
    auto = _auto_switch(session, agent, text) if task_like else None
    if task_like and agent.title != "New chat" and (auto or _idle_for(idle_since) > FRESH_AFTER_IDLE_S):
        # A new task in an old chat: compress summarises what came before at the first step, so every call of this
        # task does not re-send the last one (chat 16 carried ~30k tokens of an earlier task into a redesign).
        data = {**data, "fresh": True}
    if agent.title == "New chat":
        agent.title = (data.get("display") or text)[:60]
    agent.updated_at = datetime.now(UTC)
    if body.via:
        data = {**data, "via": body.via}
    row = AgentMessage(session_id=session_id, kind="user", content=text, data=data)
    session.add(agent)
    session.add(row)
    notice = None
    if auto:
        mode, hits = auto
        notice = AgentMessage(
            session_id=session_id,
            kind="notice",
            content=f"Auto-switched to {mode.name} for this task.",
            data={"auto_mode": True, "mode_id": mode.id, "matched": hits},
        )
        session.add(notice)
    session.commit()
    session.refresh(row)
    announce_message(row)
    if notice is not None:
        session.refresh(notice)
        announce_message(notice)
    if auto:
        announce_session(agent)
    runner.submit(session_id)
    return {"data": _message(row)}


LANES = ("steer", "redirect", "queue")


def _crew_targets(session: Session, parent_id: int, text: str) -> tuple[list[AgentSession], str]:
    """`@Argonaut look at X` while the crew works: the running members it names (`@crew` is all of them) and the rest of the text."""
    from app.features.crew import agents

    match = re.match(r"@([\w-]+)\s+(.+)", text, re.S)
    if not match:
        return [], text
    want, rest = match.group(1).lower(), match.group(2).strip()
    roster = agents.sync()
    out = []
    for kid in session.exec(select(AgentSession).where(AgentSession.parent_id == parent_id)).all():
        if kid.status != "running" or kid.id not in runner.PARENTS:
            continue
        who = roster.get(kid.profile.removeprefix("agent-")) if kid.profile.startswith("agent-") else None
        names = {who.name.lower(), who.label.lower()} if who else {"worker"}
        if want in ("crew", "all") or want in names:
            out.append(kid)
    return out, rest


def _tell_crew(
    session: Session, agent: AgentSession, body: MessageCreate, targets: list[AgentSession], text: str
) -> dict:
    """Put the words in each named member's mailbox; the parent chat keeps one bubble saying who got them."""
    for kid in targets:
        data = {"lane": "steer", "state": "pending", "during": inbox.current_tool(kid.id), "from_parent": agent.id}
        row = AgentMessage(session_id=kid.id, kind="user", content=text, data=data)
        session.add(row)
    sent = [row for row in session.new if isinstance(row, AgentMessage)]
    names = ", ".join(sorted({kid.title.split(":")[0] for kid in targets}))
    echo = AgentMessage(
        session_id=agent.id,
        kind="user",
        content=body.text.strip(),
        data={"state": "routed", "frame": "routed", "to": names, "to_chats": [kid.id for kid in targets]},
    )
    agent.updated_at = datetime.now(UTC)
    session.add(agent)
    session.add(echo)
    session.commit()
    session.refresh(echo)
    for row in sent:
        session.refresh(row)
        announce_message(row)
    announce_message(echo)
    return {"data": _message(echo)}


def _mailbox_message(session: Session, agent: AgentSession, body: MessageCreate) -> dict:
    """The person wrote while the agent works: store it as pending (shown at once) and let the runner deliver it."""
    targets, rest = _crew_targets(session, agent.id, body.text.strip())
    if targets:
        return _tell_crew(session, agent, body, targets, rest)
    lane = body.lane if body.lane in LANES else "steer"
    data = {"lane": lane, "state": "pending", "during": inbox.current_tool(agent.id)}
    if body.via:
        data = {**data, "via": body.via}
    agent.updated_at = datetime.now(UTC)
    row = AgentMessage(session_id=agent.id, kind="user", content=body.text.strip(), data=data)
    session.add(agent)
    session.add(row)
    session.commit()
    session.refresh(row)
    announce_message(row)
    runner.mail(agent.id, lane)
    return {"data": _message(row)}


def _pending(session: Session, session_id: int, message_id: int) -> AgentMessage:
    row = session.get(AgentMessage, message_id)
    if not row or row.session_id != session_id or row.kind != "user":
        raise HTTPException(404, "Message not found.")
    if row.data.get("state") != "pending":
        raise HTTPException(409, "The agent already has this message.")
    return row


class LaneChange(BaseModel):
    lane: str | None = None  # move it to another lane ("redirect" cuts in right now)
    text: str | None = None  # or rewrite it
    withdraw: bool = False  # or take it back


@router.patch("/sessions/{session_id}/messages/{message_id}")
def change_pending(session_id: int, message_id: int, body: LaneChange, session: Session = Depends(get_session)) -> dict:
    """Change a message the agent has not read yet: its lane, its words, or take it back."""
    row = _pending(session, session_id, message_id)
    data = dict(row.data)
    if body.withdraw:
        data["state"] = "withdrawn"
    if body.lane in LANES:
        data["lane"] = body.lane
    if body.text is not None and body.text.strip():
        row.content = body.text.strip()
    row.data = data
    session.add(row)
    session.commit()
    session.refresh(row)
    announce_message(row)
    if data.get("lane") == "redirect" and not body.withdraw:
        runner.mail(session_id, "redirect")
    return {"data": _message(row)}


@router.post("/sessions/{session_id}/seal")
def seal_session(session_id: int, session: Session = Depends(get_session)) -> dict:
    """Seal a chat that is past its billable ceiling: the handoff stays, new messages are refused."""
    _get(session, session_id)
    runner.seal_if_full(session_id)
    return {"data": session_out(_get(session, session_id))}


@router.post("/sessions/{session_id}/stop")
def stop_session(session_id: int, session: Session = Depends(get_session)) -> dict:
    agent = _get(session, session_id)
    if agent.status in ("running", "waiting"):
        runner.stop(session_id)
    return {"data": agent}


@router.get("/sessions/{session_id}/trace")
def get_trace(session_id: int, last: int = 5, session: Session = Depends(get_session)) -> dict:
    """The chat's last turns, step by step: model calls, tool calls, timings and tokens (docs/53 Phase 1)."""
    from app.agent.adapters import trace

    _get(session, session_id)
    return {"data": trace.of_session(session, session_id, max(1, min(last, 50)))}


KILL_KEY = "kill_switch_paused"


@router.post("/stop-all")
def stop_all(session: Session = Depends(get_session)) -> dict:
    """The kill switch (docs/53 Phase 4): stop every running chat and pause every scheduled job, in one call. The jobs it
    paused are remembered, so /resume-all brings back exactly those and leaves the ones you paused yourself alone."""
    import json

    from app.foundation.models import ScheduledJob

    live = sorted(runner.live_sessions())
    for sid in live:
        runner.stop(sid)
    jobs = session.exec(select(ScheduledJob).where(ScheduledJob.enabled, ~ScheduledJob.paused)).all()
    for job in jobs:
        job.paused, job.paused_until = True, None
        session.add(job)
    row = session.get(Meta, KILL_KEY) or Meta(key=KILL_KEY, value="[]")
    row.value = json.dumps(sorted(set(json.loads(row.value or "[]")) | {j.id for j in jobs}))
    session.add(row)
    session.commit()
    return {"data": {"stopped": live, "paused_jobs": [j.id for j in jobs]}}


@router.post("/resume-all")
def resume_all(session: Session = Depends(get_session)) -> dict:
    """Undo the kill switch: resume the jobs it paused (chats stay stopped; start them again yourself)."""
    import json

    from app.foundation.models import ScheduledJob

    row = session.get(Meta, KILL_KEY)
    ids = json.loads(row.value) if row and row.value else []
    resumed = []
    for job_id in ids:
        job = session.get(ScheduledJob, job_id)
        if job and job.enabled and job.paused:
            job.paused = False
            session.add(job)
            resumed.append(job_id)
    if row:
        session.delete(row)
    session.commit()
    return {"data": {"resumed_jobs": resumed}}


@router.post("/sessions/{session_id}/clear-taint")
def clear_taint(session_id: int, session: Session = Depends(get_session)) -> dict:
    """Dismiss a false-positive injection warning: the chat stops gating every action on approval (docs/10).
    Real warnings keep their notice and log line; only the gate goes. A taint lives in this backend's memory,
    so the clear reaches the process that is serving this chat."""
    _get(session, session_id)
    was = injection.taint_of(session_id) is not None
    injection.clear_taint(session_id)
    if was:
        rows.add(session_id, "notice", "Injection warning cleared: actions no longer need your approval in this chat.")
    return {"data": {"ok": True, "was_tainted": was}}


class Decision(BaseModel):
    approve: bool


@router.post("/sessions/{session_id}/approvals/{message_id}")
def decide_approval(session_id: int, message_id: int, body: Decision, session: Session = Depends(get_session)) -> dict:
    row = session.get(AgentMessage, message_id)
    if not row or row.session_id != session_id or row.kind != "approval":
        raise HTTPException(404, "not_found")
    if not runner.decide(message_id, body.approve):
        if (row.data or {}).get(
            "state"
        ) == "pending":  # asked by the other backend process, whose memory holds the answer slot
            raise HTTPException(
                409, "This approval belongs to another running backend (stable vs dev). Answer it in that app."
            )
        raise HTTPException(409, "This request has already been answered or has expired.")
    return {"data": {"ok": True}}


@router.delete("/sessions/{session_id}", status_code=204)
def delete_session(session_id: int, session: Session = Depends(get_session)) -> None:
    """Removes the chat and the crew it started (and theirs): a crew chat has no place to live without its parent."""
    family = [_get(session, session_id)]
    for chat in family:  # grows as it goes
        family += session.exec(select(AgentSession).where(AgentSession.parent_id == chat.id)).all()
    if any(chat.status == "running" for chat in family):
        raise HTTPException(409, "Stop the agent before deleting this chat.")
    for chat in reversed(family):  # children first
        # One DELETE per table instead of loading and deleting every row (a long chat has thousands of events).
        session.exec(sql_delete(AgentMessage).where(AgentMessage.session_id == chat.id))
        session.exec(sql_delete(AgentEvent).where(AgentEvent.session_id == chat.id))
        session.flush()
        shutil.rmtree(Path(settings.code_undo_dir) / str(chat.id), ignore_errors=True)  # its code-edit snapshots
        session.delete(chat)
        session.flush()
    session.commit()
    for chat in family:
        store_sql.forget(chat.id)
        bus.publish({"type": "deleted", "session_id": chat.id})


@router.get("/packs")
def list_packs() -> dict:
    """Every capability pack the agent could use: built in, written in the vault (by you or by the agent), or from an MCP server."""
    from app.features.packs import loader as packs

    rows = []
    for p in packs.all_packs().values():
        rows.append(
            {
                "name": p.name,
                "summary": p.summary,
                "source": p.source,
                "tools": [t for t in p.tools if t in TOOLS],
                "scripts": sorted(p.scripts),
                "available": packs.available(p),
                "open_in": [pr.id for pr in PROFILES.values() if not pr.hidden and p.name in pr.open_packs],
                "profiles": [
                    pr.id
                    for pr in PROFILES.values()
                    if not pr.hidden and p.name in {s.name for s in packs.stubs(pr.id)} | set(pr.open_packs)
                ],
            }
        )
    return {"data": sorted(rows, key=lambda r: (r["source"] != "builtin", r["name"]))}


class UndoBody(BaseModel):
    path: str


@router.post("/sessions/{session_id}/undo")
async def undo_code_edit(session_id: int, body: UndoBody, session: Session = Depends(get_session)) -> dict:
    """The owner's undo button on a code edit: reverts the chat's latest change to that file (no approval needed, it is your click)."""
    from types import SimpleNamespace

    from app.features.code import tools as code_tools

    agent = _get(session, session_id)
    result = await code_tools.code_undo({"path": body.path}, SimpleNamespace(session=agent))
    if not result.ok:
        raise HTTPException(409, result.text)
    row = AgentMessage(session_id=session_id, kind="notice", content=f"Undid the last change to {body.path}.")
    session.add(row)
    session.commit()
    session.refresh(row)
    announce_message(row)
    return {"data": {"text": result.text, "diff": result.diff}}


def _context(session_id: int, rows: list[UsageEvent], providers: dict) -> dict:
    """What the composer's context meter shows: the chat's real auto-summary point (features/tokens/compress._threshold:
    for Auto the smallest usable window, capped by agent_context_tokens) and one row per model that answered here, newest
    first, each measured against its own window. The meter used to mix the last call's tokens with the window of whichever
    model Auto would try next, and to place the summary marker at 60% of that model's window."""
    from app.features.tokens import compress
    from app.providers import catalog

    models: dict[tuple, dict] = {}
    for r in rows:  # oldest first, so the last write per model is its latest call
        provider = providers.get(r.provider_id)
        m = models.setdefault(
            (r.provider_id, r.model),
            {
                "provider_id": r.provider_id,
                "provider": provider.name if provider else "unknown",
                "model": r.model,
                "context_window": catalog.window_for(r.model),
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "peak_prompt_tokens": 0,
            },
        )
        m["calls"] += 1
        m["prompt_tokens"] += r.prompt_tokens
        m["completion_tokens"] += r.completion_tokens
        m["peak_prompt_tokens"] = max(m["peak_prompt_tokens"], r.prompt_tokens)
        m["last_prompt_tokens"], m["last_cached_prompt_tokens"] = r.prompt_tokens, r.cached_prompt_tokens
        m["last_at"] = r.created_at.isoformat()
    return {
        "summary_at": compress._threshold(session_id),
        "models": sorted(models.values(), key=lambda m: m["last_at"], reverse=True),
    }


@router.get("/sessions/{session_id}/activity")
def session_activity(session_id: int, crew: bool = False, session: Session = Depends(get_session)) -> dict:
    """Every model call this chat made (which provider and model, tokens, how long), for the Activity panel next to the chat.
    Tool steps, approvals and errors are already in the chat's own messages. With crew=true the calls of the agents this chat
    started are included too; each call says which chat made it (session_id) so the panel can show them per agent."""
    _get(session, session_id)
    providers = {p.id: p for p in session.exec(select(Provider)).all()}
    names = {pid: p.name for pid, p in providers.items()}
    ids = [session_id]
    if crew:
        ids += [k.id for k in session.exec(select(AgentSession).where(AgentSession.parent_id == session_id)).all()]
    rows = session.exec(select(UsageEvent).where(col(UsageEvent.session_id).in_(ids)).order_by(UsageEvent.id)).all()
    calls = [
        {
            "id": r.id,
            "session_id": r.session_id,
            "at": r.created_at.isoformat(),
            "provider": names.get(r.provider_id, "unknown"),
            "model": r.model,
            "prompt_tokens": r.prompt_tokens,
            "cached_prompt_tokens": r.cached_prompt_tokens,
            "completion_tokens": r.completion_tokens,
            "latency_ms": r.latency_ms,
            "estimated": r.estimated,
            # Priced here, at the time of the call, so peak and off-peak hours are right (app/providers/pricing.py).
            "cost_usd": pricing.cost_of(
                providers.get(r.provider_id),
                r.model,
                r.prompt_tokens,
                r.cached_prompt_tokens,
                r.completion_tokens,
                r.created_at,
            ),
        }
        for r in rows
    ]
    return {
        "data": {
            "calls": calls,
            "context": _context(session_id, [r for r in rows if r.session_id == session_id], providers),
            "totals": {
                "calls": len(calls),
                "prompt_tokens": sum(c["prompt_tokens"] for c in calls),
                "cached_prompt_tokens": sum(c["cached_prompt_tokens"] for c in calls),
                "completion_tokens": sum(c["completion_tokens"] for c in calls),
                "latency_ms": sum(c["latency_ms"] for c in calls),
            },
        }
    }


@router.get("/sessions/{session_id}/crew")
def session_crew(session_id: int, session: Session = Depends(get_session)) -> dict:
    """The specialist agents this chat started (its crew): who, what they were asked, what they are doing, what they said.
    Feeds the crew card in the chat."""
    from app.features.crew import agents

    _get(session, session_id)
    roster = agents.sync()
    names = {p.id: p.name for p in session.exec(select(Provider)).all()}
    out = []
    kids = session.exec(
        select(AgentSession).where(AgentSession.parent_id == session_id).order_by(AgentSession.id)
    ).all()
    ids = [kid.id for kid in kids]
    # Two queries for the whole crew instead of two per member; usage is counted in SQL, not loaded row by row.
    by_kid: dict[int, list[AgentMessage]] = {i: [] for i in ids}
    if ids:
        for m in session.exec(
            select(AgentMessage).where(col(AgentMessage.session_id).in_(ids)).order_by(AgentMessage.id)
        ).all():
            by_kid[m.session_id].append(m)
    usage: dict[int, list[tuple[int | None, int]]] = {i: [] for i in ids}
    if ids:
        for sid, pid, count in session.exec(
            select(UsageEvent.session_id, UsageEvent.provider_id, func.count(UsageEvent.id))
            .where(col(UsageEvent.session_id).in_(ids))
            .group_by(UsageEvent.session_id, UsageEvent.provider_id)
        ).all():
            usage[sid].append((pid, count))
    for kid in kids:
        msgs = by_kid[kid.id]
        who = roster.get(kid.profile.removeprefix("agent-")) if kid.profile.startswith("agent-") else None
        calls = usage[kid.id]
        tools = [m for m in msgs if m.kind == "tool"]
        prof = PROFILES.get(kid.profile)
        answers = [m for m in msgs if m.kind == "assistant" and m.content and not m.data.get("streaming")]
        out.append(
            {
                "id": kid.id,
                "agent": who.name if who else "worker",
                "emoji": "",
                "label": who.label if who else "Worker",
                "role": who.role if who else "a general worker",
                "task": next((m.content for m in msgs if m.kind == "user"), "")[:400],
                "status": kid.status,
                "autonomy": kid.autonomy,
                "steps": sum(1 for m in msgs if m.kind == "assistant" and m.data.get("tool_calls")),
                "last_action": tools[-1].content if tools else "",
                "recent": [m.content for m in tools[-4:]],
                "max_steps": (prof.max_steps if prof else 0) or settings.agent_max_steps,
                "max_seconds": prof.max_seconds if prof else 0,
                "answer": answers[-1].content[:3000] if answers and kid.status != "running" else "",
                "providers": sorted({names.get(pid, "unknown") for pid, _ in calls}),
                "model_calls": sum(count for _, count in calls),
                "needs_you": any(m.kind == "approval" and m.data.get("state") == "pending" for m in msgs),
                "started": kid.created_at.isoformat(),
                "updated": kid.updated_at.isoformat(),
            }
        )
    return {"data": out}


@router.get("/agents")
def list_agents() -> dict:
    """The crew EDITH can delegate to (built in and yours), for the Agents panel's empty state."""
    from app.features.crew import agents

    return {
        "data": [
            {
                "name": a.name,
                "emoji": a.emoji,
                "label": a.label,
                "role": a.role,
                "voice": a.voice,
                "tier": a.tier or "paid",
                "autonomy": a.autonomy,
                "tools": len(PROFILES[a.profile_id].tools) if a.profile_id in PROFILES else len(a.tools),
                "max_steps": a.max_steps,
                "max_seconds": a.max_seconds,
                "source": a.source,
            }
            for a in agents.sync().values()
        ]
    }
