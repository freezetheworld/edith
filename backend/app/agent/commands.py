"""Slash commands typed in the chat. They run on the server so every client behaves the same.

A command returns a notice (shown in the chat, not sent to the model), a prompt (sent to the model as the user's
message), or both. Add one with @command("name", "usage", "what it does", group=..., running=...).
"""

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.agent import modes
from app.agent.registry import caller_module
from app.features.safety import decide as policy
from app.features.vault import store as vault
from app.foundation.models import AgentMessage, AgentSession, Memory, Provider, UsageEvent

KINDS = ("fact", "preference", "person", "lesson")
GROUPS = ("Chat", "Plan & goals", "Memory", "Learning", "Packs", "Agent", "Help")


@dataclass
class Result:
    notice: str = ""
    prompt: str = ""  # sent to the model as the user's turn
    display: str = ""  # what the chat shows for that turn (the command as typed)
    data: dict = field(default_factory=dict)  # carried on the stored user message, e.g. {"quick": True}


@dataclass
class Command:
    name: str
    usage: str
    description: str
    handler: Callable[[Session, AgentSession, str], Result]
    group: str = "Chat"
    running: bool = False  # may run while the agent is working (read-only or side notes)
    aliases: tuple[str, ...] = ()
    action: str = ""  # a client-side action, e.g. model_picker: the composer opens its existing popup
    module: str = ""  # the module that registered it, which decides the owning plugin


COMMANDS: dict[str, Command] = {}
PATTERN = re.compile(r"^/([a-z][a-z-]*)(?:\s+(.*))?$", re.S)


def command(
    name: str,
    usage: str,
    description: str,
    *,
    group: str = "Chat",
    running: bool = False,
    aliases: tuple[str, ...] = (),
    action: str = "",
):
    module = caller_module()

    def wrap(fn):
        COMMANDS[name] = Command(name, usage, description, fn, group, running, aliases, action, module)
        return fn

    return wrap


def parse(text: str) -> tuple[str, str] | None:
    m = PATTERN.match(text.strip())
    return (m.group(1), (m.group(2) or "").strip()) if m else None


def resolve(name: str) -> Command | None:
    """The command or one of its aliases (for example /steer is /btw)."""
    found = COMMANDS.get(name)
    if found:
        return found
    return next((c for c in COMMANDS.values() if name in c.aliases), None)


def _save(session: Session, agent: AgentSession) -> None:
    session.add(agent)
    session.commit()


@command("help", "/help", "List every command, grouped by what it does.", group="Help", running=True)
def help_(session, agent, args):
    lines = []
    for group in GROUPS:
        rows = [c for c in COMMANDS.values() if c.group == group]
        if rows:
            lines.append(group)
            for c in rows:
                alias = f" (alias /{', /'.join(c.aliases)})" if c.aliases else ""
                lines.append(f"  {c.usage}{alias} — {c.description}")
            lines.append("")
    return Result(notice="\n".join(lines).strip())


@command("plan", "/plan <task>", "Ask for a plan first; nothing runs until you approve it.", group="Plan & goals")
def plan(session, agent, args):
    if not args:
        return Result(notice="Use /plan followed by the task.")
    return Result(
        prompt=f"Make a short numbered plan for this, then stop and wait for my approval before doing anything:\n\n{args}",
        display=f"/plan {args}",
    )


@command("remember", "/remember <fact>", "Save something to long-term memory.", group="Memory")
def remember(session, agent, args):
    if not args:
        return Result(notice="Use /remember followed by what to remember.")
    session.add(Memory(text=args, source="user", scope="owner"))
    session.commit()
    return Result(notice=f"Remembered: {args}")


@command("memory", "/memory", "Show what the agent remembers.", group="Memory", running=True)
def memory(session, agent, args):
    rows = session.exec(select(Memory).order_by(Memory.id)).all()
    return Result(notice="\n".join(f"#{m.id} ({m.kind}) {m.text}" for m in rows) or "Nothing remembered yet.")


@command("forget", "/forget <number>", "Delete a memory by its number (see /memory).", group="Memory")
def forget(session, agent, args):
    row = session.get(Memory, int(args)) if args.isdigit() else None
    if not row:
        return Result(notice="Use /forget followed by a memory number from /memory.")
    session.delete(row)
    session.commit()
    return Result(notice=f"Forgot #{args}.")


@command("learning", "/learning", "Show the lessons the agent has learned.", group="Learning", running=True)
def learning(session, agent, args):
    from app.features.learning import store

    rows = store.lessons()
    active = sum(1 for row in rows if row.state == "active")
    trial = sum(1 for row in rows if row.state == "trial")
    candidate = sum(1 for row in rows if row.state == "candidate")
    return Result(
        notice=(
            f"Lessons: {active} active, {trial} on trial, {candidate} candidate, {len(rows)} total. Manage them in Settings → Learning."
            if rows
            else "No lessons yet. Teach one with /learn, or let the reviewer propose one after a repeated failure."
        )
    )


@command("learn", "/learn <rule>", "Teach a lasting rule; it applies at once and is never withheld.", group="Learning")
def learn(session, agent, args):
    from app.features.learning import store

    if not args.strip():
        return Result(notice="Use /learn followed by the rule, e.g. /learn When a site fails twice, try another source.")
    try:
        lesson = store.owner_rule(agent.id, args)
    except ValueError as exc:
        return Result(notice=str(exc))
    return Result(
        prompt=f"The owner taught you a lasting rule. It is now saved and will reach you when it applies: {args.strip()}",
        display=f"/learn {args}",
        notice=f"Learned {lesson.slug}. Undo or edit it in Settings → Learning.",
    )


def _packs_list() -> Result:
    from app.features.packs import loader as packs  # late: the packs feature imports the harness

    every = packs.all_packs().values()
    with_tools = sorted(p.name for p in every if p.tools or p.scripts)
    playbooks = sorted(p.name for p in every if not (p.tools or p.scripts))
    lines = [f"Packs: {', '.join(with_tools) or 'none'}.", f"Playbooks: {', '.join(playbooks) or 'none yet'}."]
    return Result(notice="\n".join(lines) + "\nRun one with /pack <name> [what to do].")


def _run_pack(args: str, shown: str) -> Result:
    from app.features.packs import loader as packs

    name, _, rest = args.strip().partition(" ")
    if not name:
        return Result(notice="Use /pack followed by a pack or playbook name (see /packs).")
    pack = packs.all_packs().get(name)
    if pack is None:
        return Result(notice=f"No pack or playbook named {name}. See /packs.")
    extra = f"\n\nInput: {rest.strip()}" if rest.strip() else ""
    if pack.tools or pack.scripts:  # a pack: open it and do the task with its tools
        if not rest.strip():
            return Result(notice=f"Say what to do with it: /pack {name} <task>.")
        return Result(
            prompt=f"Use the {name} pack for this: unlock it with use if it is not open yet, then follow its notes.{extra}",
            display=f"{shown} {args}",
        )
    return Result(prompt=f"Follow this playbook exactly.\n\n{pack.prompt}{extra}", display=f"{shown} {args}")


@command("packs", "/packs", "List the capability packs and saved playbooks.", group="Packs", running=True)
def packs_command(session, agent, args):
    return _packs_list()


@command("skills", "/skills", "Same as /packs.", group="Packs", running=True)
def skills(session, agent, args):
    return _packs_list()


@command("pack", "/pack <name> [input]", "Run a pack or a saved playbook (PACK.md, SKILL.md or skills/<name>.md).", group="Packs")
def pack_command(session, agent, args):
    return _run_pack(args, "/pack")


@command("skill", "/skill <name> [input]", "Same as /pack.", group="Packs")
def skill(session, agent, args):
    return _run_pack(args, "/skill")


@command(
    "model",
    "/model [name]",
    "Choose a model in the picker (or set one by name).",
    group="Agent",
    running=True,
    action="model_picker",
)
def model(session, agent, args):
    agent.model = args
    _save(session, agent)
    return Result(notice=f"Model: {args}" if args else "Model reset to the provider's default.")


@command(
    "provider",
    "/provider",
    "Choose the provider and model in the picker.",
    group="Agent",
    running=True,
    action="model_picker",
)
def provider(session, agent, args):
    """The composer opens the existing provider/model popup; this is the fallback for API clients."""
    return Result(
        notice="Use the model chip (or /model) in the composer to choose a provider and model.",
    )


@command("autonomy", "/autonomy <read_only|ask|yolo>", "How much the agent may do without asking.", group="Agent")
def autonomy(session, agent, args):
    if args not in policy.AUTONOMY:
        return Result(notice="Choose read_only, ask or yolo.")
    mode = modes.for_session(agent)
    value = modes.clamp_autonomy(args, mode.autonomy_ceiling if mode else "yolo")
    agent.autonomy = value
    _save(session, agent)
    from app.api.agent import remember_autonomy  # local import: the router imports this module

    remember_autonomy(session, value)
    session.commit()
    suffix = f" (capped by the {mode.name} mode)" if mode and value != args else ""
    return Result(notice=f"Autonomy: {value}{suffix}")


@command("stop", "/stop", "Stop the agent (and pause the goal).", running=True)
def stop(session, agent, args):  # the router performs the actual stop; this only needs to exist for /help
    return Result()


@command("new", "/new", "Start a fresh chat.", running=True)
def new(session, agent, args):  # handled in the browser
    return Result(notice="Start a fresh chat with the New chat button; the composer also handles /new.")


@command("btw", "/btw <note>", "Send a side note while she works; it reaches her at the next safe step.", running=True, aliases=("steer",))
def btw(session, agent, args):
    """The router turns this into a steered message while a turn is running; otherwise it is a normal message."""
    if not args.strip():
        return Result(notice="Use /btw followed by the note you want to add while she works.")
    return Result(prompt=args.strip(), display=f"/btw {args.strip()}")


@command("quick", "/quick <task>", "Do exactly this, with the fewest steps and almost no extra words.", group="Chat")
def quick(session, agent, args):
    task = args.strip()
    if not task:
        return Result(notice="Use /quick followed by the task, e.g. /quick rename this file to notes.md")
    return Result(
        prompt=(
            "Do exactly this and nothing else:\n"
            f"{task}\n\n"
            "Quick rules: no plan, no preamble, no suggestions, no extra research, and no memory or plan updates "
            "unless the task asks for them. Use only the tools and steps the task needs; if a check is required to be "
            "correct, run it, otherwise do not add work. Stop as soon as it is done. Answer in the shortest form that "
            "fully answers: at most three short sentences, or just the result. If only the owner can provide something, "
            "say exactly what and stop."
        ),
        display=f"/quick {task}",
        data={"quick": True},
    )


@command("compact", "/compact", "Summarise older turns now (costs one small model call).")
def compact(session, agent, args):
    """The explicit version of what the compression plugin does at 60% of the window."""
    from app.features.tokens import compress

    try:
        ok, before, after = asyncio.run(compress.compact_now(agent.id))
    except Exception as exc:  # a provider outage must not take the command down
        return Result(notice=f"Could not compact: {exc}")
    if not ok:
        return Result(notice="Nothing to compact yet: this chat is still short, and the latest rounds are always kept.")
    return Result(notice=f"Compacted. What the model reads is now about {after:,} tokens (was {before:,}). The full log is kept.")


@command("rename", "/rename <title>", "Rename this chat.")
def rename(session, agent, args):
    title = args.strip()[:80]
    if not title:
        return Result(notice="Use /rename followed by the new title.")
    agent.title = title
    agent.title_set = True
    _save(session, agent)
    return Result(notice=f"Renamed to “{title}”.")


@command("status", "/status", "This chat: mode, model, autonomy, steps and tokens.", running=True)
def status(session, agent, args):
    mode = modes.for_session(agent)
    profile = modes.profile_for(agent)
    provider = session.get(Provider, agent.provider_id) if agent.provider_id else None
    provider = provider or session.exec(select(Provider).where(Provider.is_default)).first()
    model = agent.model or (provider.default_model if provider else "")
    rows = session.exec(select(AgentMessage).where(AgentMessage.session_id == agent.id).order_by(AgentMessage.id)).all()
    steps = 0
    for m in rows:
        if m.kind == "user":
            steps = 0
        elif m.kind == "assistant" and (m.data or {}).get("tool_calls"):
            steps += 1
    usage = session.exec(select(UsageEvent).where(UsageEvent.session_id == agent.id)).all()
    prompt = sum(u.prompt_tokens for u in usage)
    cached = sum(u.cached_prompt_tokens for u in usage)
    completion = sum(u.completion_tokens for u in usage)
    return Result(
        notice=(
            f"{agent.status} · {mode.name if mode else 'EDITH'} · {provider.name if provider else 'no provider'}"
            f" / {model or 'default'} · {modes.autonomy_for(agent)} · step {steps}/{modes.step_limit(profile)}\n"
            f"{len(usage)} model calls · {prompt:,} tokens in ({cached:,} cached) · {completion:,} out"
        )
    )


@command("export", "/export", "Save this chat as a markdown note in the vault.")
def export(session, agent, args):
    rows = session.exec(
        select(AgentMessage).where(AgentMessage.session_id == agent.id).order_by(AgentMessage.id)
    ).all()
    if not rows:
        return Result(notice="Nothing to export yet.")
    title = agent.title or f"Chat {agent.id}"
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "chat"
    base = f"notes/{datetime.now(UTC):%Y-%m-%d}-{slug}"
    path, n = f"{base}.md", 2
    while path in vault.listing("notes"):
        path = f"{base}-{n}.md"
        n += 1
    lines = [f"# {title}", "", f"Chat {agent.id}, exported {datetime.now(UTC):%Y-%m-%d %H:%M} UTC.", ""]
    for m in rows:
        if m.kind == "user" and not (m.data or {}).get("auto"):
            lines += ["## You", "", m.content.strip(), ""]
        elif m.kind == "assistant" and m.content.strip():
            lines += ["## EDITH", "", m.content.strip(), ""]
        elif m.kind in ("notice", "error") and m.content.strip():
            lines += ["> " + m.content.strip().replace("\n", "\n> "), ""]
    try:
        vault.write(path, "\n".join(lines))
    except ValueError as exc:
        return Result(notice=f"Could not export: {exc}")
    return Result(notice=f"Saved to {path}.")
