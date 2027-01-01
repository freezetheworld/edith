"""What the agent knows before the first word. The system prompt is a head (the profile and the mode) plus sections,
and each section is one function registered with @section: charter, memory, project, goal, the time.

An extension adds knowledge by registering a section; nothing else changes. Built fresh every step, but the two
expensive parts that rarely change (every memory, the charter file) are cached until they do.
"""

import re
import time
from collections.abc import Callable
from datetime import datetime

from sqlmodel import Session, select

from app.agent.registry import PROFILES, caller_module
from app.core import Event
from app.features.vault import store as vault
from app.foundation.models import AgentMessage, AgentSession, Memory, Project

CHARTER_CHARS = 6000

Section = Callable[[Session, AgentSession], str]  # returns "" to leave itself out
SECTIONS: dict[str, Section] = {}
ORDER: dict[str, int] = {}
# stable: the same for every chat of a profile (identity, guidance, how to use tools): first, so the cached prefix holds.
# context: this chat's charter, memory, project and workspace, frozen for a turn. The autonomy line comes last.
TIER: dict[str, str] = {}
SECTION_MODULES: dict[str, str] = {}  # section name -> the module that registered it, which decides its plugin

MODE_NOTES = {
    "read_only": "You may read and navigate only. Actions that change things for others are refused.",
    "ask": "Actions that change things for others need the user's approval; they will be asked when you try one.",
    "yolo": 'YOLO mode: you have full permission for everything, including the shell and the owner\'s browser. Never ask for approval or confirmation, and do not ask "shall I proceed?"; just do what was asked. Ask only when you are missing information that nobody but the owner has.',
}


def section(name: str, order: int = 50, tier: str = "context"):
    """Register a part of the system prompt. Lower `order` comes first within its tier (stable: guidance 5, packs 35,
    panels 80; context: charter 10, owner 15, environment 20, lessons 25, project 30, workspace 32, goal 40)."""

    module = caller_module()

    def wrap(fn: Section) -> Section:
        SECTIONS[name] = fn
        ORDER[name] = order
        TIER[name] = tier
        SECTION_MODULES[name] = module
        return fn

    return wrap


_generation = 0  # bumped by anything that changes memories or the charter outside the fingerprints below
_memo: dict[str, tuple[object, str]] = {}
CACHE_TTL = 120.0  # even an unnoticed change (a same-length memory edit) shows within this many seconds


def bump() -> None:
    """Forget the cached memory and charter text: call after writing either, so the next step sees the change."""
    global _generation
    _generation += 1
    _memo.clear()


def _cached(name: str, fingerprint: object, build: Callable[[], str]) -> str:
    key = (fingerprint, _generation, int(time.monotonic() // CACHE_TTL))
    hit = _memo.get(name)
    if hit and hit[0] == key:
        return hit[1]
    text = build()
    _memo[name] = (key, text)
    return text


_snapshots: dict[int, dict[str, str]] = {}  # chat -> section texts frozen for the current turn


def _frozen(agent: AgentSession, name: str, build: Callable[[], str]) -> str:
    """Memory and the workspace are read once per turn: a remember mid-turn must not change the system prompt (that
    would throw away the provider's cache for every later step of the turn). A new turn reads them again."""
    held = _snapshots.setdefault(agent.id or 0, {})
    if name not in held:
        held[name] = build()
    return held[name]


def _stale(m: Memory) -> str:
    """docs/53 Phase 6: a fact past its review date says so, so she checks it before relying on it."""
    from datetime import UTC, datetime

    at = m.review_at
    if at is None:
        return ""
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return f" (review was due {at:%d %b %Y}; confirm it before relying on it)" if at < datetime.now(UTC) else ""


def memory_text(session: Session, scope: str) -> str:
    from app.features.memory.remember import BUDGET

    rows = session.exec(select(Memory).where(Memory.scope == scope).order_by(Memory.id)).all()
    if not rows:
        return ""
    used = sum(len(m.text) for m in rows)
    budget = BUDGET[scope]()
    title = "About the owner" if scope == "owner" else "Environment and conventions"
    body = "\n".join(f"- [{m.id}] {m.text}{_stale(m)}" for m in rows)
    return f"## {title} ({used * 100 // max(budget, 1)}% of {budget:,} characters)\n{body}"


def memory_block(session: Session) -> str:
    """Both stores as the prompt shows them (also used by /memory)."""
    return "\n\n".join(t for t in (memory_text(session, "owner"), memory_text(session, "environment")) if t) or "(nothing remembered yet)"


@section("charter", 10)
def charter(session: Session, agent: AgentSession) -> str:
    try:
        path = vault.root() / vault.CHARTER
        stamp = (str(path), path.stat().st_mtime_ns, path.stat().st_size)
    except OSError:
        stamp = None
    text = _cached("charter", stamp, vault.charter) if stamp is not None else vault.charter()
    return f"## Charter (standing instructions from your owner)\n{text[:CHARTER_CHARS]}"


@section("owner", 15)
def owner(session: Session, agent: AgentSession) -> str:
    return _frozen(agent, "owner", lambda: memory_text(session, "owner"))


@section("environment", 20)
def environment(session: Session, agent: AgentSession) -> str:
    return _frozen(agent, "environment", lambda: memory_text(session, "environment"))


def _model_of(session: Session, agent: AgentSession) -> str:
    from app.foundation.models import Provider

    if agent.model:
        return agent.model
    p = session.get(Provider, agent.provider_id) if agent.provider_id else None
    p = p or session.exec(select(Provider).where(Provider.is_default)).first()
    return p.default_model if p else ""


@section("guidance", 5, tier="stable")
def guidance(session: Session, agent: AgentSession) -> str:
    """General rules for every chat with tools. A failure earns a general rule here, not a special hint in one tool."""
    from app.agent import profiles

    profile = PROFILES.get(agent.profile) or PROFILES["assistant"]
    if not profile.tools:
        return ""
    parts = [profiles.GUIDANCE_FINISH, profiles.GUIDANCE_BATCH, profiles.GUIDANCE_RECOVER, profiles.GUIDANCE_VERIFY]
    if any(m in _model_of(session, agent).lower() for m in profiles.ACT_MODELS):
        parts.append(profiles.GUIDANCE_ACT)
    rules = []
    if "plan_set" in profile.tools:
        rules.append(profiles.RULE_GOALS)
    if rules:
        parts.append("## House rules\n" + "\n".join(f"- {r}" for r in rules))
    return "\n\n".join(parts)


@section("project", 30)
def project(session: Session, agent: AgentSession) -> str:
    p = session.get(Project, agent.project_id) if agent.project_id else None
    if not p:
        return ""
    return (
        f"## Project: {p.name}\nThis chat belongs to the project above. Keep to its purpose.\n{p.instructions.strip()}"
    )


WORKSPACE_DOC_CHARS = 2000
_PATH = re.compile(r"(?:~|/)[^\s'\"`<>|;:]+")


def _workspace_root(session: Session, agent: AgentSession):
    """The project this coding chat works in: the folder it last listed or read, else the first existing folder the
    owner's latest message names (inside the workspace), climbed to its project root (git, a package file)."""
    from pathlib import Path

    from app.features.code import codekit
    from app.features.code import tools as code_tools

    folder = code_tools._folders.get(agent.id)
    if folder is None:
        row = session.exec(
            select(AgentMessage).where(AgentMessage.session_id == agent.id, AgentMessage.kind == "user").order_by(AgentMessage.id.desc())
        ).first()
        for raw in _PATH.findall(row.content if row else ""):
            try:
                p = codekit.guard(str(Path(raw.rstrip(".,)")).expanduser()))
            except Exception:  # noqa: BLE001 — outside the workspace, or not a path at all
                continue
            if p.exists():
                folder = p if p.is_dir() else p.parent
                break
    if folder is None or folder == codekit.root():
        return None
    return code_tools._project_of(folder / "x")


def _checks(root) -> list[str]:
    """The commands that prove work in this project, found from its own files, so the first calls are not spent looking."""
    import json as _json

    found: list[str] = []
    make = root / "Makefile"
    if make.exists():
        targets = re.findall(r"^([a-z][\w-]*):", make.read_text(errors="replace"), re.M)
        found += [f"make {t}" for t in targets if t in ("test", "check", "lint", "typecheck", "build")]
    pkg = root / "package.json"
    if pkg.exists():
        try:
            scripts = _json.loads(pkg.read_text()).get("scripts") or {}
        except ValueError:
            scripts = {}
        found += [f"npm run {k}" for k in ("test", "lint", "typecheck", "build") if k in scripts]
    if (root / "pyproject.toml").exists() or (root / "pytest.ini").exists():
        if "pytest" in ((root / "pyproject.toml").read_text(errors="replace") if (root / "pyproject.toml").exists() else "pytest"):
            found.append("python3 -m pytest -q")
    if (root / "tests").is_dir() and not any("pytest" in c for c in found):
        found.append("python3 -m unittest discover -s tests -t .")
    return found[:6]


def _workspace_text(session: Session, agent: AgentSession) -> str:
    import subprocess

    root = _workspace_root(session, agent)
    if root is None:
        return ""
    lines = [f"## Project workspace\n- Root: {root}"]
    try:
        branch = subprocess.run(["git", "-C", str(root), "branch", "--show-current"], capture_output=True, text=True, timeout=2).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain"], capture_output=True, text=True, timeout=2).stdout
        if branch or dirty:
            lines.append(f"- Git: branch {branch or '(detached)'}, {len(dirty.splitlines())} changed files")
    except (OSError, subprocess.SubprocessError):
        pass
    if checks := _checks(root):
        lines.append("- Checks: " + " · ".join(f"`{c}`" for c in checks))
    for name in ("AGENTS.md", "CLAUDE.md"):
        doc = root / name
        if doc.is_file():
            text = doc.read_text(errors="replace").strip()
            quoted = "\n".join(f"> {ln}" if ln else ">" for ln in text[:WORKSPACE_DOC_CHARS].splitlines())
            lines.append(f"- {name}, the project's own rules (they win over your defaults):\n{quoted}")
            break
    return "\n".join(lines)


@section("workspace", 32)
def workspace(session: Session, agent: AgentSession) -> str:
    profile = PROFILES.get(agent.profile) or PROFILES["assistant"]
    if "code_read" not in profile.tools or "code" not in (profile.open_packs or []):
        return ""  # only for chats that work on code from the start (Coding EDITH and its kin)
    return _frozen(agent, "workspace", lambda: _workspace_text(session, agent))


def build_sections(session: Session, agent: AgentSession, tier: str | None = None) -> str:
    ordered = sorted((n for n in SECTIONS if tier is None or TIER.get(n, "context") == tier), key=lambda n: ORDER.get(n, 50))
    return "\n\n".join(text for n in ordered if (text := SECTIONS[n](session, agent)))


def system_prompt(session: Session, agent: AgentSession) -> str:
    from app.agent import modes  # local: modes imports the registry and profiles, not this prompt builder

    profile = PROFILES.get(agent.profile) or PROFILES["assistant"]
    base = profile.system
    mode = modes.prompt_block(session, agent)
    manage = ""
    if all(tool_name in profile.tools for tool_name in modes.MANAGER_TOOLS):
        manage = (
            "## Managing agent modes\n"
            "You can manage agent modes with mode_list, mode_catalog, mode_create, mode_update, mode_duplicate and "
            "mode_delete. A mode is a preset for one conversation — instructions, packs/tools, model defaults, "
            "permission ceiling, crew cap and step budget — not a charter edit and not a separate memory. EDITH is "
            "built-in and locked; duplicate it to make a variant. You cannot give a mode a higher permission ceiling "
            "than this chat has; the owner can raise it in the mode manager. Switching the current chat is the owner's "
            "action in the mode pill."
        )
    # Stable first (identity, guidance, how to use tools), then this chat's mode, then its context, then the autonomy
    # line, which the owner can change mid-chat: the longest possible prefix stays the same between steps and chats.
    parts = [
        base,
        build_sections(session, agent, "stable"),
        mode,
        manage,
        build_sections(session, agent, "context"),
        MODE_NOTES.get(agent.autonomy, ""),
    ]
    return "\n\n".join(part for part in parts if part)


def install(bus, load_agent: Callable[[int], AgentSession], db: Callable[[], Session]) -> None:
    """Put the system prompt in front of every model request. `load_agent` reads the chat fresh, so edits apply at once."""

    def add_system(e: Event) -> Event:
        with db() as s:
            e.data["messages"] = [
                {"role": "system", "content": system_prompt(s, load_agent(e.session))},
                *e.data["messages"],
            ]
        return e

    def add_clock(e: Event) -> None:
        """At the very end, after every rewrite: in the system prompt each new minute would make the whole prompt a cache miss."""
        msgs = e.data["messages"]
        if msgs and msgs[-1]["role"] in ("user", "tool"):
            now = datetime.now().astimezone().strftime("%A %d %B %Y, %H:%M %Z")
            msgs[-1] = {**msgs[-1], "content": f"{msgs[-1]['content'] or ''}\n\n[Now: {now}]"}

    def new_turn(e: Event) -> None:
        _snapshots.pop(e.session, None)  # memory and the workspace are read again for this turn

    bus.on("model.request", add_system, phase="rewrite")
    bus.on("model.request", add_clock)
    bus.on("turn.start", new_turn)


def setup(scope) -> None:
    """The context plugin, with the chat loader and database the host provides."""
    install(scope, scope.service("load_agent"), scope.service("db"))
