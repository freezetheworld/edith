"""Agent modes: named presets that become profiles. EDITH is the default, built-in mode; the owner can create more.

A mode is not a kernel plugin. Kernel plugins keep owning tool registration; a mode decides which packs/tools a chat may
see, what is appended to its prompt, and the limits it can never exceed. Each custom mode syncs into a generated profile
`mode-<slug>`, so the runner, packs, policy and routing need no special cases. EDITH points at the existing `assistant`
profile so the default behaviour stays exactly what it is today.
"""

import re
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.agent.profiles import ASSISTANT
from app.agent.registry import PROFILES, TOOLS, profile
from app.agent.types import Profile
from app.features.packs import loader as packs
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMode, AgentModeVersion, AgentSession, Meta, Provider

AUTONOMY_ORDER = {"read_only": 0, "ask": 1, "yolo": 2}
CREW_SIZES = (2, 4, 6, 8)
TIERS = ("paid", "free", "any")
REASONING = ("", "on", "off", "low", "medium", "high")
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,31}$")
RESERVED = {"assistant", "browser", "worker"}  # profile ids that already mean something else

SAFE_CORE = ["ask_user", "panel", "plan_set", "goal_complete", "goal_blocked", "remember", "forget", "vault_list", "vault_read", "vault_write"]
# The tools that let a profile create and manage custom modes. EDITH has them; a custom mode gets them only if the
# owner adds them to its core tools. The prompt tells a profile it can manage modes only when it actually has them.
MANAGER_TOOLS = ("mode_list", "mode_catalog", "mode_create", "mode_update", "mode_duplicate", "mode_delete")

CONFIG_FIELDS = (
    "slug",
    "name",
    "emoji",
    "description",
    "instructions",
    "packs_start",
    "packs_allowed",
    "core_tools",
    "disabled_tools",
    "tier",
    "autonomy_default",
    "autonomy_ceiling",
    "reasoning_default",
    "provider_id",
    "model",
    "crew_default",
    "crew_max",
    "max_steps",
    "temperature",
)

MODES: dict[int, AgentMode] = {}
DEFAULT_MODE_ID: int | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def _unique(items) -> list:
    return list(dict.fromkeys(items or []))


def snapshot(m: AgentMode) -> dict:
    """The editable configuration, copied (JSON lists included) for version history."""
    out = {}
    for field in CONFIG_FIELDS:
        value = getattr(m, field)
        out[field] = list(value) if isinstance(value, list) else value
    return out


def _pack_tools(m: AgentMode) -> set[str]:
    known = packs.all_packs()
    return {t for name in {*m.packs_start, *m.packs_allowed} if name in known for t in known[name].tools}


def profile_tools(m: AgentMode) -> list[str]:
    """Every tool this mode may ever use. On-demand packs are included; the pack still hides them until use(pack)."""
    if m.profile_id == "assistant":
        return [t for t in ASSISTANT.tools if t in TOOLS]
    tools = (set(m.core_tools) | _pack_tools(m)) - set(m.disabled_tools)
    return sorted(t for t in tools if t in TOOLS)


def _edith_seed() -> dict:
    known = packs.all_packs()
    pack_owned = {t for p in known.values() for t in p.tools}
    core = [t for t in ASSISTANT.tools if t in TOOLS and t not in pack_owned]
    allowed = sorted(
        name
        for name, pack in known.items()
        if name not in ASSISTANT.open_packs and any(t in ASSISTANT.tools for t in pack.tools)
    )
    return {
        "slug": "edith",
        "name": "EDITH",
        "emoji": "🧠",
        "description": "The default EDITH: every capability, learning as she goes.",
        "instructions": "",
        "profile_id": "assistant",
        "packs_start": list(ASSISTANT.open_packs),
        "packs_allowed": allowed,
        "core_tools": core,
        "disabled_tools": [],
        "tier": "paid",
        "autonomy_default": "ask",
        "autonomy_ceiling": "yolo",
        "reasoning_default": "",
        "provider_id": None,
        "model": "",
        "crew_default": 4,
        "crew_max": 8,
        "max_steps": 0,
        "temperature": None,
        "is_builtin": True,
    }


def ensure_seeds(s: Session) -> None:
    """EDITH is the only seeded mode. Older versions seeded Coding/Pentester/Research/Ops; remove those templates and
    return any chat that used one to EDITH. The owner creates every other mode."""
    edith = s.exec(select(AgentMode).where(AgentMode.slug == "edith")).first()
    data = _edith_seed()
    if edith is None:
        edith = AgentMode(**data)
        s.add(edith)
        s.flush()
    else:
        for field in ("profile_id", "packs_start", "packs_allowed", "core_tools", "is_builtin"):
            setattr(edith, field, data[field])
        edith.updated_at = _now()
    for old in s.exec(select(AgentMode).where(AgentMode.is_builtin == True, AgentMode.slug != "edith")).all():  # noqa: E712
        for chat in s.exec(select(AgentSession).where(AgentSession.mode_id == old.id)).all():
            chat.mode_id = None
            if not chat.parent_id:  # keep a crew member's agent profile
                chat.profile = "assistant"
            s.add(chat)
        for version in s.exec(select(AgentModeVersion).where(AgentModeVersion.mode_id == old.id)).all():
            s.delete(version)
        s.delete(old)
    s.flush()
    if not s.exec(select(AgentMode).where(AgentMode.is_default == True)).first():  # noqa: E712
        edith.is_default = True
    # Crew chats created before modes existed have no mode_id. Give them the parent's mode (or EDITH) so the pill,
    # the prompt and the autonomy ceiling all name the conversation's real mode. Existing explicit children are left.
    for child in s.exec(
        select(AgentSession).where(AgentSession.parent_id.is_not(None), AgentSession.mode_id.is_(None))
    ).all():
        parent = s.get(AgentSession, child.parent_id)
        if parent is None:
            continue
        inherited = (s.get(AgentMode, parent.mode_id) if parent.mode_id else None) or edith
        child.mode_id = inherited.id
        child.autonomy = clamp_autonomy(child.autonomy, inherited.autonomy_ceiling)
        s.add(child)
    s.commit()


def to_profile(m: AgentMode) -> Profile:
    known = packs.all_packs()
    return Profile(
        id=m.profile_id or f"mode-{m.slug}",
        label=m.name,
        description=m.description,
        # The mode block is added to every system prompt by context.system_prompt, so EDITH, custom modes and crew
        # members all read the same current mode. Keeping it out of the generated profile avoids a duplicate.
        system=ASSISTANT.system,
        tools=profile_tools(m),
        open_packs=[name for name in m.packs_start if name in known],
        skills=True,
        hidden=True,
        tier=m.tier,
        max_steps=m.max_steps,
    )


def sync() -> dict[int, AgentMode]:
    """Reload modes, refresh generated profiles and drop profiles for deleted modes."""
    global MODES, DEFAULT_MODE_ID
    with Session(engine) as s:
        ensure_seeds(s)
        rows = list(s.exec(select(AgentMode).order_by(AgentMode.id)).all())
        for row in rows:
            s.expunge(row)
    MODES = {m.id: m for m in rows}
    default = next((m for m in rows if m.is_default), None)
    if default is None and rows:
        default = next((m for m in rows if m.slug == "edith"), rows[0])
    DEFAULT_MODE_ID = default.id if default else None
    wanted = {m.profile_id for m in rows if (m.profile_id or "").startswith("mode-")}
    for m in rows:
        if (m.profile_id or "").startswith("mode-"):
            profile(to_profile(m))
    for pid in [p for p in PROFILES if p.startswith("mode-") and p not in wanted]:
        del PROFILES[pid]
    return MODES


def get(mode_id: int | None) -> AgentMode | None:
    return MODES.get(mode_id) if mode_id is not None else None


def is_edith(m: AgentMode | None) -> bool:
    return bool(m and (m.slug == "edith" or m.profile_id == "assistant"))


def edith_defaults(s: Session) -> dict:
    """EDITH's defaults are the owner's last choices, stored in Settings/Meta — not a private copy in the mode row."""
    autonomy = s.get(Meta, "default_autonomy")
    crew = s.get(Meta, "default_crew_size")
    out: dict = {}
    if autonomy and autonomy.value in AUTONOMY_ORDER:
        out["autonomy_default"] = autonomy.value
    try:
        size = int(crew.value) if crew and crew.value else 0
    except ValueError:
        size = 0
    if size in CREW_SIZES:
        out["crew_default"] = size
    return out


def default() -> AgentMode | None:
    return MODES.get(DEFAULT_MODE_ID) if DEFAULT_MODE_ID is not None else None


def for_session(agent: AgentSession) -> AgentMode | None:
    """The mode this chat is really using.

    The profile is the strongest evidence: a generated `mode-*` profile belongs to exactly one mode, and EDITH's
    `assistant` profile is the built-in mode, even if `mode_id` is missing or stale. Crew members keep their own
    `agent-*`/worker profile but carry the parent's mode in `mode_id`, so a child chat names the conversation's mode.
    """
    profile = getattr(agent, "profile", "") or ""
    if profile.startswith("mode-"):
        match = next((m for m in MODES.values() if m.profile_id == profile), None)
        if match:
            return match
    if profile == "assistant":
        match = next((m for m in MODES.values() if is_edith(m)), None)
        if match:
            return match
    return get(getattr(agent, "mode_id", None)) or default()


def prompt_block(session: Session, agent: AgentSession) -> str:
    """The mode line every system prompt gets: EDITH, a custom mode, or a crew member inside the parent's mode."""
    mode = for_session(agent)
    if getattr(agent, "parent_id", None):
        parent = session.get(AgentSession, agent.parent_id) if session is not None else None
        if parent is not None:
            mode = for_session(parent)
    if not mode:
        return ""
    lines = [f"## Agent mode: {mode.name}"]
    if (mode.description or "").strip():
        lines.append(mode.description.strip())
    if (mode.instructions or "").strip():
        lines.append(mode.instructions.strip())
    lines.append(
        "This is the current mode. If an earlier message in this conversation named a different mode, that statement is "
        "out of date; answer with this name."
    )
    if getattr(agent, "parent_id", None):
        profile = PROFILES.get(getattr(agent, "profile", "") or "")
        who = profile.label if profile else "a crew member"
        lines.append(
            f"You are working as {who}, a member of this conversation's crew. Follow the mode above and the task you "
            "were given; the parent conversation decides when this work is done."
        )
    return "\n".join(lines)


def summary(agent: AgentSession) -> dict | None:
    m = for_session(agent)
    if not m:
        return None
    return {
        "id": m.id,
        "slug": m.slug,
        "name": m.name,
        "emoji": m.emoji,
        "autonomy_ceiling": m.autonomy_ceiling,
        "crew_max": m.crew_max,
        "is_builtin": m.is_builtin,
    }


def profile_for(agent: AgentSession) -> Profile:
    """The profile a turn should use, falling back to EDITH if a mode disappeared."""
    return PROFILES.get(agent.profile) or PROFILES["assistant"]


def step_limit(profile: Profile | None, quick: bool = False) -> int:
    """The real per-turn ceiling for this profile: its own number, or the global default, halved in cheap mode.
    A /quick turn is additionally capped, so a simple task cannot grow into a long one. One definition, so the runner
    enforces exactly what the session payload shows (the payload itself always shows the normal ceiling)."""
    limit = (profile.max_steps if profile else 0) or settings.agent_max_steps
    limit = max(limit // 2, 1) if settings.cheap_mode else limit
    return min(limit, max(1, settings.quick_max_steps)) if quick else limit


def clamp_autonomy(value: str, ceiling: str) -> str:
    value = "yolo" if value == "auto" else value
    if value not in AUTONOMY_ORDER:
        value = "ask"
    if ceiling not in AUTONOMY_ORDER:
        ceiling = "ask"
    return value if AUTONOMY_ORDER[value] <= AUTONOMY_ORDER[ceiling] else ceiling


def autonomy_for(agent: AgentSession) -> str:
    mode = for_session(agent)
    return clamp_autonomy(agent.autonomy, mode.autonomy_ceiling if mode else "yolo")


def crew_limit(agent: AgentSession) -> int:
    mode = for_session(agent)
    size = int(agent.crew_size or 4)
    return min(size, mode.crew_max) if mode else size


def _validate(data: dict, s: Session, mode_id: int | None = None) -> None:
    slug = str(data.get("slug") or "")
    if not SLUG.fullmatch(slug):
        raise ValueError("The slug must be 2–32 characters: lowercase letters, digits and dashes.")
    if slug in RESERVED or slug.startswith("agent-"):
        raise ValueError("That slug is reserved.")
    if not str(data.get("name") or "").strip():
        raise ValueError("Give the mode a name.")
    taken = s.exec(select(AgentMode).where(AgentMode.slug == slug)).first()
    if taken and taken.id != mode_id:
        raise ValueError("Another mode already uses that slug.")
    known = packs.all_packs()
    for field in ("packs_start", "packs_allowed"):
        for name in data.get(field) or []:
            if name not in known:
                raise ValueError(f"Unknown pack {name!r}.")
    for name in data.get("core_tools") or []:
        if name not in TOOLS:
            raise ValueError(f"Unknown tool {name!r}.")
    for name in data.get("disabled_tools") or []:
        if name not in TOOLS:
            raise ValueError(f"Unknown tool {name!r}.")
    for name in ("autonomy_default", "autonomy_ceiling"):
        if data.get(name) not in AUTONOMY_ORDER:
            raise ValueError("Permissions must be read_only, ask or yolo.")
    if AUTONOMY_ORDER[data["autonomy_default"]] > AUTONOMY_ORDER[data["autonomy_ceiling"]]:
        raise ValueError("The default permission cannot exceed the ceiling.")
    for name in ("crew_default", "crew_max"):
        if data.get(name) not in CREW_SIZES:
            raise ValueError("Crew size must be 2, 4, 6 or 8.")
    if data["crew_default"] > data["crew_max"]:
        raise ValueError("The default crew cannot exceed the maximum.")
    if data.get("tier") not in TIERS:
        raise ValueError("Tier must be paid, free or any.")
    if data.get("reasoning_default") not in REASONING:
        raise ValueError("Unknown reasoning level.")
    steps = int(data.get("max_steps") or 0)
    if not 0 <= steps <= 500:
        raise ValueError("Max steps must be between 0 and 500.")
    if data.get("provider_id") is not None and not s.get(Provider, data["provider_id"]):
        raise ValueError("That provider does not exist.")
    if data.get("temperature") is not None and not 0 <= float(data["temperature"]) <= 2:
        raise ValueError("Temperature must be between 0 and 2.")
    if not profile_tools(AgentMode(**{**data, "profile_id": "mode-check"})):
        raise ValueError("A mode needs at least one tool (choose a pack or a core tool).")


def _load(mode_id: int) -> AgentMode:
    m = MODES.get(mode_id)
    if not m:
        raise KeyError("mode_not_found")
    return m


def create(data: dict) -> AgentMode:
    payload = {k: v for k, v in data.items() if k in CONFIG_FIELDS}
    for field in ("packs_start", "packs_allowed", "core_tools", "disabled_tools"):
        payload[field] = _unique(payload.get(field, []))
    payload["slug"] = str(payload.get("slug", "")).strip().lower()
    candidate = AgentMode(**payload)
    candidate.profile_id = f"mode-{candidate.slug}"
    candidate.is_builtin = False
    candidate.is_default = False
    candidate.version = 1
    with Session(engine) as s:
        _validate(snapshot(candidate), s)
        s.add(candidate)
        s.commit()
        s.refresh(candidate)
        s.expunge(candidate)
    sync()
    return candidate


def update(mode_id: int, patch: dict) -> AgentMode:
    current = _load(mode_id)
    if current.is_builtin:
        raise PermissionError("builtin_mode")
    data = snapshot(current)
    data.update({k: v for k, v in patch.items() if k in CONFIG_FIELDS})
    for field in ("packs_start", "packs_allowed", "core_tools", "disabled_tools"):
        data[field] = _unique(data[field])
    data["slug"] = str(data["slug"]).strip().lower()
    with Session(engine) as s:
        _validate(data, s, mode_id=mode_id)
        m = s.get(AgentMode, mode_id)
        if not m:
            raise KeyError("mode_not_found")
        s.add(AgentModeVersion(mode_id=m.id, version=m.version, config=snapshot(m)))
        old_profile = m.profile_id
        for field in CONFIG_FIELDS:
            setattr(m, field, data[field])
        m.profile_id = f"mode-{m.slug}"
        m.version += 1
        m.updated_at = _now()
        if old_profile != m.profile_id:
            for chat in s.exec(select(AgentSession).where(AgentSession.mode_id == m.id)).all():
                if not chat.parent_id:  # a crew member keeps its agent profile; only its mode_id points here
                    chat.profile = m.profile_id
                    s.add(chat)
        s.add(m)
        s.commit()
        s.refresh(m)
        s.expunge(m)
    sync()
    return m


def remove(mode_id: int) -> list[int]:
    """Delete a custom mode; its chats fall back to EDITH. Returns the chat ids that changed."""
    m = _load(mode_id)
    if m.is_builtin:
        raise PermissionError("builtin_mode")
    if m.is_default:
        raise PermissionError("default_mode")
    changed: list[int] = []
    with Session(engine) as s:
        for chat in s.exec(select(AgentSession).where(AgentSession.mode_id == mode_id)).all():
            chat.mode_id = None
            if not chat.parent_id:  # crew members keep their agent profile and fall back to EDITH's mode in the prompt
                chat.profile = "assistant"
            s.add(chat)
            changed.append(chat.id)
        for version in s.exec(select(AgentModeVersion).where(AgentModeVersion.mode_id == mode_id)).all():
            s.delete(version)
        row = s.get(AgentMode, mode_id)
        if row:
            s.delete(row)
        s.commit()
    sync()
    return changed


def duplicate(mode_id: int) -> AgentMode:
    source = _load(mode_id)
    data = snapshot(source)
    data["name"] = f"{source.name} copy"
    base = f"{source.slug}-copy"
    taken = {m.slug for m in MODES.values()}
    slug, n = base, 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    data["slug"] = slug
    return create(data)


def set_default(mode_id: int) -> AgentMode:
    if mode_id not in MODES:
        raise KeyError("mode_not_found")
    with Session(engine) as s:
        for m in s.exec(select(AgentMode)).all():
            m.is_default = m.id == mode_id
            s.add(m)
        s.commit()
    sync()
    return _load(mode_id)


def versions(mode_id: int) -> list[dict]:
    m = _load(mode_id)
    with Session(engine) as s:
        rows = s.exec(select(AgentModeVersion).where(AgentModeVersion.mode_id == mode_id).order_by(AgentModeVersion.id.desc())).all()
    out = [{"version": m.version, "config": snapshot(m), "at": m.updated_at.isoformat(), "current": True}]
    out += [{"version": r.version, "config": r.config, "at": r.created_at.isoformat(), "current": False} for r in rows]
    return out


def restore(mode_id: int, version: int) -> AgentMode:
    _load(mode_id)
    with Session(engine) as s:
        row = s.exec(select(AgentModeVersion).where(AgentModeVersion.mode_id == mode_id, AgentModeVersion.version == version)).first()
    if not row:
        raise KeyError("version_not_found")
    data = {k: v for k, v in (row.config or {}).items() if k in CONFIG_FIELDS}
    return update(mode_id, data)


def mode_out(m: AgentMode, defaults: dict | None = None) -> dict:
    data = {
        "id": m.id,
        "slug": m.slug,
        "name": m.name,
        "emoji": m.emoji,
        "description": m.description,
        "instructions": m.instructions,
        "profile_id": m.profile_id,
        "packs_start": m.packs_start,
        "packs_allowed": m.packs_allowed,
        "core_tools": m.core_tools,
        "disabled_tools": m.disabled_tools,
        "tier": m.tier,
        "autonomy_default": m.autonomy_default,
        "autonomy_ceiling": m.autonomy_ceiling,
        "reasoning_default": m.reasoning_default,
        "provider_id": m.provider_id,
        "model": m.model,
        "crew_default": m.crew_default,
        "crew_max": m.crew_max,
        "max_steps": m.max_steps,
        "temperature": m.temperature,
        "is_builtin": m.is_builtin,
        "is_default": m.is_default,
        "version": m.version,
        "tools_count": len(profile_tools(m)),
        "created_at": m.created_at.isoformat(),
        "updated_at": m.updated_at.isoformat(),
    }
    if defaults and is_edith(m):
        if defaults.get("autonomy_default"):
            data["autonomy_default"] = clamp_autonomy(defaults["autonomy_default"], m.autonomy_ceiling)
        if defaults.get("crew_default"):
            data["crew_default"] = min(defaults["crew_default"], m.crew_max)
    return data
