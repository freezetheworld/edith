"""pack_write / pack_remove: the agent writes itself new capability packs into the vault.

A pack can regroup existing tools with better notes, be a playbook, or bring small scripts of its own. Script tools always
need the owner's approval (or YOLO), so a new script is never run unseen.
"""

import re
import shutil

from app.agent.registry import TOOLS, tool
from app.agent.types import ACT, READ, ToolContext, ToolResult
from app.features.vault import store as vault
from app.foundation import journal
from app.foundation.models import ActivityEntry

NAME = re.compile(r"[a-z][a-z0-9-]{1,30}")
MAX_SCRIPT = 20000


def write_pack(name: str, summary: str, notes: str, tools: list[str], scripts: list[dict] | None = None) -> str | None:
    """Write one vault pack: the only path that puts a PACK.md on disk (pack_write and the grown routes). Returns the
    PACK.md it replaced, or None for a new pack, so the caller can journal the change."""
    from app.features.packs import loader as packs  # late: the packs extension imports the harness

    scripts = scripts or []
    d = vault.root() / "packs" / name
    before = (d / "PACK.md").read_text() if (d / "PACK.md").is_file() else None
    d.mkdir(parents=True, exist_ok=True)
    for sc in scripts:
        (d / sc["filename"]).write_text(str(sc["content"]))
    header = [f"name: {name}", f"summary: {summary}"]
    if tools:
        header.append("tools: " + ", ".join(tools))
    if scripts:
        header.append("scripts: " + ", ".join(f"{sc['name']}={sc['filename']}" for sc in scripts))
    (d / "PACK.md").write_text("---\n" + "\n".join(header) + "\n---\n" + notes.strip() + "\n")
    packs.owned()  # registers the script tools now
    return before


def journal_pack(name: str, action: str, before: str | None, *, session=None, origin: str = "agent", reason: str = "") -> None:
    """One Activity entry for a pack change, with what it takes to put the PACK.md back."""
    d = vault.root() / "packs" / name
    after = (d / "PACK.md").read_text() if (d / "PACK.md").is_file() else None
    journal.record("pack", action, name, subject=f"pack:{name}", before=before, after=after, reason=reason,
                   session=session, origin=origin, undo={"name": name, "content": before})  # fmt: skip


@journal.undoer("pack")
def _undo_pack(entry: ActivityEntry) -> str:
    from app.features.packs import loader as packs

    name, content = entry.undo["name"], entry.undo.get("content")
    d = vault.root() / "packs" / name
    now_text = (d / "PACK.md").read_text() if (d / "PACK.md").is_file() else None
    if now_text != entry.after:
        raise ValueError(f"The {name} pack changed since, so it was left as it is.")
    if content is None:
        shutil.rmtree(d, ignore_errors=True)
        message = f"Removed the {name} pack."
    else:
        d.mkdir(parents=True, exist_ok=True)
        (d / "PACK.md").write_text(content)
        message = f"Put the {name} pack back as it was" + (" (its scripts are not restored)." if "scripts:" in content and entry.action == "removed" else ".")
    packs.owned()
    return message


async def _pack_write_risk(args: dict, ctx: ToolContext) -> str:
    """A pack of notes and existing tools she saves on her own; scripts are new code, so those need approval (and each
    run of one does too), as does any pack written after the chat read something that tried to instruct her."""
    from app.features.safety import injection

    return ACT if args.get("scripts") or injection.taint_of(ctx.session.id) else READ


@tool(
    "pack_write",
    "Create or replace a capability pack in the owner's vault: a name, a one-line summary, usage notes, optionally existing tools to "
    "group (tools) and small scripts of your own (scripts: [{name, filename, content}] with filename like fetch.py, run.sh or tool.js). "
    "A script runs with its input in $PACK_INPUT (JSON) and always needs the owner's approval. Use it to save a workflow you will repeat.",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "summary": {"type": "string"},
            "notes": {"type": "string"},
            "tools": {"type": "array", "items": {"type": "string"}},
            "scripts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "filename": {"type": "string"},
                        "content": {"type": "string"},
                    },
                    "required": ["name", "filename", "content"],
                },
            },
        },
        "required": ["name", "summary", "notes"],
    },
    risk=_pack_write_risk,
)
async def pack_write(args: dict, ctx: ToolContext) -> ToolResult:
    from app.features.packs import loader as packs  # late: the packs extension imports the harness

    name = str(args["name"]).strip()
    if not NAME.fullmatch(name):
        return ToolResult(text="Pack names are lowercase letters, digits and dashes, starting with a letter.", ok=False)
    if name in packs.builtin():
        return ToolResult(text=f"{name} is a built-in pack and cannot be replaced.", ok=False)
    summary = " ".join(str(args["summary"]).split())[:200]
    unknown = [t for t in args.get("tools") or [] if t not in TOOLS]
    if not summary or unknown:
        return ToolResult(
            text=f"Needs a summary{'; unknown tools: ' + ', '.join(unknown) if unknown else ''}.", ok=False
        )
    scripts = args.get("scripts") or []
    for sc in scripts:
        if not re.fullmatch(r"[a-z0-9_]+", str(sc["name"])) or not packs.SCRIPT_FILE.fullmatch(str(sc["filename"])):
            return ToolResult(
                text="Script names are a-z0-9_ and filenames look like fetch.py, run.sh or tool.js.", ok=False
            )
        if len(str(sc["content"])) > MAX_SCRIPT:
            return ToolResult(text=f"Scripts are limited to {MAX_SCRIPT} characters.", ok=False)
    before = write_pack(name, summary, str(args["notes"]), [str(t) for t in args.get("tools") or []], scripts)
    journal_pack(name, "wrote" if before else "added", before, session=ctx.session, reason=summary)
    made = f" with {len(scripts)} script tool(s) (they need approval to run)" if scripts else ""
    return ToolResult(text=f"Saved pack {name}{made}. Unlock it with use('{name}').", summary=f"Saved pack {name}")


@tool(
    "pack_remove",
    "Delete a pack you or the owner wrote in the vault (built-in packs cannot be removed).",
    {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    risk=ACT,
)
async def pack_remove(args: dict, ctx: ToolContext) -> ToolResult:
    from app.features.packs import loader as packs

    name = str(args["name"]).strip()
    d = vault.root() / "packs" / name
    if not NAME.fullmatch(name) or name in packs.builtin() or not (d / "PACK.md").is_file():
        return ToolResult(text="No such vault pack.", ok=False)
    before = (d / "PACK.md").read_text()
    shutil.rmtree(d)
    packs.owned()
    journal_pack(name, "removed", before, session=ctx.session)
    return ToolResult(text=f"Removed pack {name}.", summary=f"Removed pack {name}")
