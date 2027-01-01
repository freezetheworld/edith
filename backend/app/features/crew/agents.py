"""Agents as data: a named specialist (role, voice, the tools it may use, which models it prefers, a budget) that `delegate` can start.

An agent is a folder with AGENT.md, built in (app/features/crew/definitions/) or the owner's (vault/agents/<name>/AGENT.md):

    ---
    name: arkhic
    role: the Builder: writes the code in small, tested steps
    voice: Terse. Ships small diffs. Says what changed and what it ran.
    packs: code                 # capability packs this agent starts with
    tools: code_read, code_patch  # optional allowlist; without it, every tool of its packs
    tier: paid                  # providers it prefers: paid | free | any
    autonomy: yolo              # the most it may do alone when the chat is not YOLO: read_only | ask | yolo (a YOLO chat means YOLO for all)
    max_steps: 30               # model/tool rounds
    max_seconds: 900            # wall-clock budget for one task
    max_tokens: 800000          # tokens one task may spend
    ---
    What this agent does and how, in a few lines.

Each agent becomes a hidden profile, `agent-<name>`, so everything that works for chats (tools, packs, routing, Stop) works for it.
"""

from dataclasses import dataclass, field, replace
from pathlib import Path

from app.agent.profiles import FORMATTING
from app.agent.registry import PROFILES, TOOLS, profile
from app.agent.types import Profile
from app.features.packs import loader as packs
from app.features.vault import store as vault

BUILTIN_DIR = Path(__file__).parent / "definitions"
AUTONOMY_ORDER = {"read_only": 0, "ask": 1, "yolo": 2}
TIERS = ("paid", "free", "any")
# The crew's first names. Chats, tasks and team members made before the rename still say these; they resolve to the
# agent that replaced them, so an old mission keeps running and its history keeps its numbers.
ALIASES = {"forge": "arkhic", "grit": "kritarch", "muse": "morphe", "nova": "mythos", "pilot": "kybernet", "scout": "argonaut"}


class Roster(dict):
    """name -> Agent. Iterating gives the current names only; looking up an old name finds its successor."""

    def _key(self, key):
        return key if dict.__contains__(self, key) else ALIASES.get(key, key)

    def __getitem__(self, key):
        return dict.__getitem__(self, self._key(key))

    def __contains__(self, key):
        return dict.__contains__(self, self._key(key))

    def get(self, key, default=None):
        return dict.get(self, self._key(key), default)

COMMON = (
    "You are one specialist in a small crew, started by the lead agent for one self-contained task. Nobody can answer questions "
    "while you work, so do not ask any: make the sensible assumption, say what you assumed, and carry on. Use only the tools you "
    "were given; if the task needs something you do not have, say exactly what is missing instead of improvising. Finish with a "
    "short, factual answer the lead can use directly: findings first, then what you used or changed. If you could not finish, say "
    "what you did and what is left."
)


@dataclass
class Agent:
    name: str
    role: str
    emoji: str = ""  # kept for old vault files; agents show by name only
    voice: str = ""
    prompt: str = ""
    packs: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    tier: str = ""
    autonomy: str = "read_only"
    max_steps: int = 0
    max_seconds: int = 0
    max_tokens: int = 0
    source: str = "builtin"

    @property
    def profile_id(self) -> str:
        return f"agent-{self.name}"

    @property
    def label(self) -> str:
        return self.name.capitalize()


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _int(value: str, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except ValueError:
        return default


def parse(text: str, fallback: str, source: str) -> Agent | None:
    """AGENT.md text to an Agent; None when it has no usable name or role."""
    head: dict[str, str] = {}
    body = text.strip()
    if text.startswith("---"):
        _, _, rest = text.partition("---")
        raw, _, body = rest.partition("\n---")
        for line in raw.splitlines():
            key, sep, value = line.partition(":")
            if sep:
                head[key.strip()] = value.split(" #")[0].strip()
    name = head.get("name") or fallback
    if not name.replace("-", "").replace("_", "").isalnum() or not head.get("role"):
        return None
    tier = head.get("tier", "")
    autonomy = head.get("autonomy", "read_only")
    return Agent(
        name=name.lower(),
        role=head["role"],
        emoji="",
        voice=head.get("voice", ""),
        prompt=body.strip(),
        packs=_csv(head.get("packs", "")),
        tools=_csv(head.get("tools", "")),
        tier=tier if tier in TIERS else "",
        autonomy=autonomy if autonomy in AUTONOMY_ORDER else "read_only",
        max_steps=_int(head.get("max_steps", "")),
        max_seconds=_int(head.get("max_seconds", "")),
        max_tokens=_int(head.get("max_tokens", "")),
        source=source,
    )


_builtin: dict[str, Agent] | None = None


def builtin() -> dict[str, Agent]:
    global _builtin
    if _builtin is None:
        _builtin = {}
        for path in sorted(BUILTIN_DIR.glob("*/AGENT.md")):
            if a := parse(path.read_text(), path.parent.name, "builtin"):
                _builtin[a.name] = a
    return _builtin


def owned() -> dict[str, Agent]:
    """Agents the owner (or EDITH, in their vault) wrote. They cannot take a built-in agent's name."""
    out: dict[str, Agent] = {}
    try:
        root = vault.root()
    except OSError:
        return out
    for path in sorted((root / "agents").glob("*/AGENT.md")):
        if (a := parse(path.read_text(), path.parent.name, "vault")) and a.name not in builtin():
            out[a.name] = a
    return out


def to_profile(a: Agent) -> Profile:
    """The hidden profile an agent's chats run as. Its tool allowlist is `tools`, or every tool of its packs."""
    known = packs.all_packs()
    allowed = a.tools or [t for name in a.packs if name in known for t in known[name].tools]
    system = f"You are {a.name.capitalize()}, {a.role}."
    if a.voice:
        system += f" {a.voice}"
    system += f"\n\n{a.prompt}\n\n{COMMON}\n\n{FORMATTING}".replace("\n\n\n", "\n\n")
    return Profile(
        id=a.profile_id,
        label=a.label,
        description=a.role,
        system=system,
        tools=[t for t in dict.fromkeys(allowed) if t in TOOLS],
        open_packs=[n for n in a.packs if n in known],
        hidden=True,
        tier=a.tier,
        max_steps=a.max_steps,
        max_seconds=a.max_seconds,
        max_tokens=a.max_tokens,
    )


def all_agents() -> Roster:
    return Roster({**owned(), **builtin()})


def sync() -> dict[str, Agent]:
    """Make every agent's profile current (vault agents can change at any time). Returns the roster."""
    roster = all_agents()
    for a in roster.values():
        profile(to_profile(a))
    for old, new in ALIASES.items():
        if dict.__contains__(roster, new) and not dict.__contains__(roster, old):
            profile(replace(to_profile(roster[new]), id=f"agent-{old}"))  # an old chat runs as its successor
    for pid in [p for p in PROFILES if p.startswith("agent-") and p[6:] not in roster]:
        del PROFILES[pid]  # an agent that was deleted from the vault
    return roster


def clamp_autonomy(chat_mode: str, ceiling: str) -> str:
    """What an agent may do alone. In a YOLO chat, everything: YOLO means no approvals at all, for the agents too. Otherwise never
    more than the chat that started it and never more than the agent's own ceiling (Kybernet asks first, Mythos only reads)."""
    mode = "yolo" if chat_mode == "auto" else chat_mode  # the old name for yolo
    if mode == "yolo":
        return "yolo"
    order = AUTONOMY_ORDER
    return mode if order.get(mode, 0) <= order.get(ceiling, 0) else ceiling


def autonomy_for(chat_mode: str, profile_id: str) -> str:
    """The autonomy a chat's agent should have now. The general worker (no agent file) only acts in a YOLO chat."""
    who = all_agents().get(profile_id.removeprefix("agent-")) if profile_id.startswith("agent-") else None
    if who:
        return clamp_autonomy(chat_mode, who.autonomy)
    return "yolo" if chat_mode in ("yolo", "auto") else "read_only"


def retarget(session, parent_id: int, chat_mode: str) -> list:
    """The chat's mode changed: its agents follow at once (running ones too: the policy reads the mode at every tool call).
    Returns the agent chats that changed, so the caller can announce them."""
    from sqlmodel import select

    from app.foundation.models import AgentSession

    changed = []
    for kid in session.exec(select(AgentSession).where(AgentSession.parent_id == parent_id)).all():
        mode = autonomy_for(chat_mode, kid.profile)
        if kid.autonomy != mode:
            kid.autonomy = mode
            session.add(kid)
            changed.append(kid)
    return changed


def roster_text() -> str:
    return "\n".join(f"- {a.name}: {a.role}" for a in all_agents().values())
