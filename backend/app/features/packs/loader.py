"""Capability packs: a group of tools plus the words that explain them, shown to the model as one line until it needs them.

A pack is a folder with PACK.md (built in: app/features/packs/builtin/, or the owner's vault: packs/<name>/PACK.md), or a
playbook: a pack with no tools, either a plain note (vault skills/<name>.md) or a SKILL.md in the agentskills/Hermes format
(vault packs/<name>/SKILL.md or skills/<name>/SKILL.md; front matter name, description, optional version, platforms,
prerequisites). /pack <name> runs either kind. PACK.md is a tiny header, then the usage notes:

    ---
    name: ssh
    summary: One line the model always sees.
    tools: ssh_run, ssh_hosts          # existing tools this pack unlocks
    requires_env: SOME_KEY             # optional: hidden when a variable is missing
    ---
    Usage notes, shown when the pack is unlocked.

The model unlocks a pack with use(pack). That is recorded as a pack.unfurled event, so the pack's tools appear from the
next step on and the usage notes come back in the tool result (appended, so the conversation's cached prefix is never
rewritten). A profile can open some packs from the start (Profile.open_packs); `settings.packs_unfurl_all` opens all.
"""

import os
import re
import shlex
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from sqlmodel import Session

from app.agent.context import section
from app.agent.registry import PROFILES, RUNTIME, TOOLS, Tool, drop_runtime_tool, runtime_tool
from app.core import Event
from app.features.tokens.receipts import FETCH_TOOL
from app.features.vault import store as vault
from app.foundation.config import settings
from app.foundation.models import AgentSession
from app.foundation.nodebin import node_bin

BUILTIN_DIR = Path(__file__).parent / "builtin"
OWNER = "packs"  # the plugin that owns pack scripts and MCP tools: switching it off takes them away
USE = "use"
USE_SCHEMA = {
    "type": "function",
    "function": {
        "name": USE,
        "description": "Unlock a capability pack listed under 'More capabilities'. Its tools become available on your next step and you get its usage notes.",
        "parameters": {
            "type": "object",
            "properties": {"pack": {"type": "string", "description": "the pack's name"}},
            "required": ["pack"],
        },
    },
}
MAX_LISTED_SKILLS = 40
SCRIPT_FILE = re.compile(r"[a-z0-9_-]+\.(py|sh|js)")
INTERPRETERS = {".py": "python3 -I", ".sh": "sh", ".js": "node"}

DYNAMIC: set[str] = (
    set()
)  # tools that packs bring with them (scripts, MCP servers); offered to profiles that have skills
_script_tools: set[str] = set()


@dataclass
class Pack:
    name: str
    summary: str
    tools: list[str] = field(default_factory=list)
    prompt: str = ""
    requires_env: list[str] = field(default_factory=list)
    source: str = "builtin"  # builtin | vault | skill | mcp
    scripts: dict[str, str] = field(
        default_factory=dict
    )  # tool suffix -> script file in the pack's folder (vault packs only)
    dir: Path | None = None


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def parse(text: str, fallback: str, source: str) -> Pack | None:
    """PACK.md text to a Pack; None when it has no usable name or summary."""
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
    summary = head.get("summary", "")
    if not name.replace("-", "").replace("_", "").isalnum() or not summary:
        return None
    scripts = {}
    for item in _csv(head.get("scripts", "")):
        key, _, file = item.partition("=")
        if re.fullmatch(r"[a-z0-9_]+", key.strip()) and SCRIPT_FILE.fullmatch(file.strip()):
            scripts[key.strip()] = file.strip()
    return Pack(
        name, summary, _csv(head.get("tools", "")), body.strip(), _csv(head.get("requires_env", "")), source, scripts
    )


PLATFORM = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(sys.platform, sys.platform)


def _front_matter(text: str) -> tuple[dict[str, str | list[str]], str]:
    """The YAML-ish front matter a SKILL.md opens with (scalars, [a, b] lists and "- item" lists), and the body after it."""
    if not text.startswith("---"):
        return {}, text.strip()
    raw, _, body = text[3:].partition("\n---")
    head: dict[str, str | list[str]] = {}
    key = ""
    for line in raw.splitlines():
        item = line.strip()
        if item.startswith("- ") and key:
            prev = head.get(key)
            head[key] = [*(prev if isinstance(prev, list) else []), item[2:].strip().strip("'\"")]
            continue
        k, sep, value = line.partition(":")
        if not sep or line[:1].isspace():
            continue
        key, value = k.strip(), value.strip()
        if value.startswith("[") and value.endswith("]"):
            head[key] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
        else:
            head[key] = value.strip("'\"") if value else []
    return head, body.strip()


def parse_skill(text: str, fallback: str) -> Pack | None:
    """A SKILL.md (agentskills format) as a playbook: a pack with no tools. None when it has no description, or when it
    lists platforms and this machine's is not one of them."""
    head, body = _front_matter(text)
    as_list = lambda v: v if isinstance(v, list) else _csv(v)  # noqa: E731
    name = str(head.get("name") or fallback)
    summary = " ".join(str(head.get("description") or "").split())[:200]
    platforms = [p.lower() for p in as_list(head.get("platforms", []))]
    if not summary or not name.replace("-", "").replace("_", "").isalnum() or (platforms and PLATFORM not in platforms):
        return None
    needs = as_list(head.get("prerequisites", []))
    notes = (f"Prerequisites: {', '.join(needs)}.\n\n" if needs else "") + body
    return Pack(name, summary, [], notes, [], "skill")


_builtin: dict[str, Pack] | None = None


def builtin() -> dict[str, Pack]:
    global _builtin
    if _builtin is None:
        _builtin = {}
        for path in sorted(BUILTIN_DIR.glob("*/PACK.md")):
            if p := parse(path.read_text(), path.parent.name, "builtin"):
                _builtin[p.name] = p
    return _builtin


def owned() -> dict[str, Pack]:
    """Packs the owner (or the agent, in their vault) wrote. They cannot replace a built-in pack's name."""
    out: dict[str, Pack] = {}
    try:
        root = vault.root()
    except OSError:
        return out
    for path in sorted((root / "packs").glob("*/PACK.md")):
        if (p := parse(path.read_text(), path.parent.name, "vault")) and p.name not in builtin():
            p.dir = path.parent
            out[p.name] = p
            _attach_scripts(p)
    _forget_scripts({t for p in out.values() for t in p.tools})
    for path in [*sorted((root / "packs").glob("*/SKILL.md")), *sorted((root / "skills").glob("*/SKILL.md"))]:
        if (path.parent / "PACK.md").exists():
            continue  # a folder with both: PACK.md is the pack
        if (p := parse_skill(path.read_text(), path.parent.name)) and p.name not in builtin() and p.name not in out:
            p.dir = path.parent
            out[p.name] = p
    for path in sorted((root / "skills").glob("*.md")):
        text = path.read_text().strip()
        first = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.strip()), "")
        if first and path.stem not in builtin() and path.stem not in out:
            out[path.stem] = Pack(path.stem, first[:140], [], text, [], "skill")
    return out


def _attach_scripts(p: Pack) -> None:
    """Turn a vault pack's scripts into tools. They are always DANGER risk: asked in ask mode, refused in read-only."""
    from app.agent.types import DANGER, Tool, ToolResult
    from app.features.shell.shell_run import run_shell

    for key, file in p.scripts.items():
        name = f"pk_{p.name.replace('-', '_')}_{key}"
        script = (p.dir / file) if p.dir else None
        if not script or not script.is_file() or name in TOOLS and name not in RUNTIME:
            continue
        interpreter = INTERPRETERS[script.suffix]
        if script.suffix == ".js":
            interpreter = shlex.quote(node_bin() or "node")
        cmd = f"{interpreter} {shlex.quote(str(script))}"

        async def handler(args: dict, ctx, cmd=cmd, cwd=str(p.dir)) -> ToolResult:
            payload = shlex.quote(json_dumps(args.get("input", {})))
            return await run_shell(f"PACK_INPUT={payload} {cmd}", cwd, int(args.get("timeout", 30)), show=cmd)

        async def describe(args: dict, ctx, name=name, script=script) -> str:
            return f"Run {script.name} from pack {p.name} with input {json_dumps(args.get('input', {}))[:200]}"

        runtime_tool(
            OWNER,
            Tool(
                name,
                f"{p.summary} (script {file} in the pack {p.name}; the input object arrives as JSON in $PACK_INPUT)",
                {"type": "object", "properties": {"input": {"type": "object"}, "timeout": {"type": "integer"}}},
                handler,
                DANGER,
                describe,
            ),
        )
        _script_tools.add(name)
        DYNAMIC.add(name)
        if name not in p.tools:
            p.tools.append(name)


def _forget_scripts(keep: set[str]) -> None:
    for name in list(_script_tools - keep):
        drop_runtime_tool(name)
        _script_tools.discard(name)
        DYNAMIC.discard(name)


def json_dumps(obj) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False)


def all_packs() -> dict[str, Pack]:
    return {**owned(), **mcp_packs(), **builtin()}


def mcp_packs() -> dict[str, Pack]:
    """Packs made from connected MCP servers (see app/features/packs/mcp.py)."""
    from app.features.packs import mcp

    return mcp.packs()


def _allowed(prof, tool: str) -> bool:
    return tool in prof.tools or (prof.skills and tool in DYNAMIC)


def available(p: Pack) -> bool:
    return all(os.environ.get(v) for v in p.requires_env)


def _pack_tools(p: Pack) -> list[str]:
    return [t for t in p.tools if t in TOOLS]


def open_names(profile_id: str, unfurled: Iterable[str]) -> set[str]:
    """Packs whose tools this chat can use now: opened by its profile, unlocked in the chat, or everything by setting.

    An unlock is state in the log, not a property of the pack: after a mode switch it only counts if the new mode
    still allows that pack, so one mode's unlocked pack never follows the chat into another mode.
    """
    packs = all_packs()
    prof = PROFILES[profile_id]
    if settings.packs_unfurl_all:
        return {n for n, p in packs.items() if available(p)}

    def allowed(name: str) -> bool:
        p = packs[name]
        return name in prof.open_packs or any(_allowed(prof, t) for t in _pack_tools(p)) or (not p.tools and prof.skills)

    return {n for n in set(prof.open_packs) | set(unfurled) if n in packs and available(packs[n]) and allowed(n)}


def stubs(profile_id: str) -> list[Pack]:
    """Packs this profile could unlock but has not opened: the one-liners the model always sees."""
    prof = PROFILES[profile_id]
    out = []
    for p in all_packs().values():
        if p.name in prof.open_packs or not available(p):
            continue
        if p.tools:
            if any(_allowed(prof, t) for t in _pack_tools(p)):
                out.append(p)
        elif prof.skills:
            out.append(p)
    return out


def visible_tools(profile_id: str, unfurled: Iterable[str]) -> list[Tool]:
    prof = PROFILES[profile_id]
    packs = all_packs()
    pack_owned = {t for p in packs.values() for t in p.tools}
    active = {t for n in open_names(profile_id, unfurled) for t in packs[n].tools}
    candidates = [*prof.tools, *(sorted(DYNAMIC) if prof.skills else [])]
    return [TOOLS[n] for n in candidates if n in TOOLS and (n not in pack_owned or n in active)]


def schemas(profile_id: str, unfurled: Iterable[str], extra: Iterable[str] = ()) -> list[dict]:
    """Tools a chat always has come first, then each pack in the order it was unlocked. The list is the front of every
    request, so unlocking must only add at the end or everything cached behind it is lost.

    `extra` is per-chat tools beyond the profile (an orchestrated attempt gets plan_set/goal_complete/ticket_*).
    """
    shown = visible_tools(profile_id, set())
    out = [t.schema() for t in shown]
    have = {t.name for t in shown}
    for name in extra:
        if name in TOOLS and name not in have:
            out.append(TOOLS[name].schema())
            have.add(name)
    if FETCH_TOOL in TOOLS and FETCH_TOOL not in have:
        out.append(TOOLS[FETCH_TOOL].schema())  # receipts point at it, so every chat and crew member can follow them
        have.add(FETCH_TOOL)
    if not settings.packs_unfurl_all and stubs(profile_id):
        out.append(USE_SCHEMA)
        have.add(USE_SCHEMA["function"]["name"])
    opened: set[str] = set()
    for pack in unfurled:
        opened.add(pack)
        for t in visible_tools(profile_id, opened):
            if t.name not in have:
                have.add(t.name)
                out.append(t.schema())
    return out


def unfurled_from(events: list[Event]) -> list[str]:
    """Packs unlocked in this chat, in unlock order: asked for with use, or (older chats) implied by a tool already called."""
    owner = {t: p.name for p in all_packs().values() for t in p.tools}
    out: dict[str, None] = {}
    for e in events:
        if e.type == "pack.unfurled":
            out[e.data["name"]] = None
        elif e.type == "tool.result" and e.data.get("name") in owner:
            out[owner[e.data["name"]]] = None
    return list(out)


def unlock_text(p: Pack) -> str:
    names = ", ".join(_pack_tools(p)) or "none (this is a playbook)"
    return f"Unlocked {p.name}. Tools now available: {names}.\n\n{p.prompt}".strip()


@section("packs", 35, tier="stable")
def packs_section(session: Session, agent: AgentSession) -> str:
    """Static for a profile, so the cached prompt prefix never changes when a pack is unlocked mid-chat."""
    if agent.profile not in PROFILES:
        return ""
    prof = PROFILES[agent.profile]
    packs = all_packs()
    opened = [
        packs[n]
        for n in (prof.open_packs if not settings.packs_unfurl_all else packs)
        if n in packs and available(packs[n])
    ]
    parts = [f"### {p.name}\n{p.prompt}" for p in opened if p.prompt]
    lines = (
        [f"- {p.name}: {p.summary}" for p in stubs(agent.profile)[:MAX_LISTED_SKILLS]]
        if not settings.packs_unfurl_all
        else []
    )
    out = []
    if parts:
        out.append("## How to use your tools\n" + "\n\n".join(parts))
    if lines:
        out.append("## More capabilities (unlock one with use(pack) before you need it)\n" + "\n".join(lines))
    return "\n\n".join(out)
