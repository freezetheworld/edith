"""Vault tools: read and write the agent's markdown notes and playbooks."""

from app.agent.registry import tool
from app.agent.types import ACT, READ, ToolContext, ToolResult
from app.features.vault import store as vault
from app.foundation import journal
from app.foundation.models import ActivityEntry


@tool(
    "vault_list",
    "List the notes and playbooks in the vault (optionally inside a folder such as notes or skills).",
    {"type": "object", "properties": {"folder": {"type": "string"}}},
)
async def vault_list(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        files = vault.listing(str(args.get("folder", "")))
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False)
    return ToolResult(text="\n".join(files) or "(empty)", summary=f"Listed vault ({len(files)} files)")


@tool(
    "vault_read",
    "Read a vault file, e.g. notes/ideas.md or skills/linkedin-research.md. For a growing log, read only its end with "
    "tail (the last N lines) instead of the whole file.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "head": {"type": "integer", "description": "only the first N lines"},
            "tail": {"type": "integer", "description": "only the last N lines"},
        },
        "required": ["path"],
    },
)
async def vault_read(args: dict, ctx: ToolContext) -> ToolResult:
    """`head`/`tail` (docs/42 step 7): job 4 read its whole cleanup log every 90 minutes and kept it for the whole run."""
    try:
        text = vault.read(str(args["path"]))
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary=str(exc))
    lines = text.splitlines()
    head, tail = int(args.get("head") or 0), int(args.get("tail") or 0)
    if (head or tail) and len(lines) > head + tail:
        cut = len(lines) - head - tail
        text = "\n".join([*lines[:head], f"[… {cut} lines not read …]", *(lines[len(lines) - tail :] if tail else [])])
        return ToolResult(text=text, summary=f"Read {args['path']} ({head + tail} of {len(lines)} lines)")
    return ToolResult(text=text, summary=f"Read {args['path']}")


async def _write_risk(args: dict, ctx: ToolContext) -> str:
    """The charter is the owner's: changing it needs approval. Skills and packs she writes on her own (the owner wants
    her to grow them), except after the chat read something that tried to instruct her: a skill is followed later, so
    that is how a hostile page would plant one. Judged on the resolved path, so `notes/../CHARTER.md` is the charter."""
    from app.features.safety import injection

    try:
        target = vault.resolve(str(args.get("path", "")))
        rel = target.relative_to(vault.root().resolve())
    except ValueError:
        return READ  # vault_write refuses it anyway
    if rel.as_posix().lower() == vault.CHARTER.lower():
        return ACT
    if rel.parts[0].lower() in {"skills", "packs"} and injection.taint_of(ctx.session.id):
        return ACT
    return READ


async def _write_describe(args: dict, ctx: ToolContext) -> str:
    return f"{'Append to' if args.get('append') else 'Write'} {args.get('path')} ({len(str(args.get('content', '')))} characters)"


@tool(
    "vault_write",
    "Write or append to a markdown note in the vault. Use notes/ for knowledge and skills/ for reusable playbooks "
    "(a playbook is step-by-step instructions you or the owner can rerun with /pack). Changing CHARTER.md needs the owner's approval.",
    {
        "type": "object",
        "properties": {"path": {"type": "string"}, "content": {"type": "string"}, "append": {"type": "boolean"}},
        "required": ["path", "content"],
    },
    risk=_write_risk,
    describe=_write_describe,
)
async def vault_write(args: dict, ctx: ToolContext) -> ToolResult:
    path = str(args["path"])
    try:
        before = vault.read(path) if vault.resolve(path).exists() else None
        vault.write(path, str(args["content"]), bool(args.get("append")))
        after = vault.read(path)
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False, summary=str(exc))
    rel = vault.resolve(path).relative_to(vault.root().resolve()).as_posix()
    kind = "skill" if rel.split("/")[0] in ("skills", "packs") else "vault"
    journal.record(
        kind, "wrote" if before is not None else "added", rel, subject=f"vault:{rel}", before=before, after=after,
        session=ctx.session, undo={"path": rel, "content": before},
    )  # fmt: skip
    from app.features.review.claims import file_receipt

    return ToolResult(text="Saved.", summary=f"Saved {args['path']}", extra={"receipt": file_receipt(vault.resolve(rel))})


def _undo_file(entry: ActivityEntry) -> str:
    """Put a vault file back as it was before EDITH wrote it (or remove it if she created it). The vault's git keeps both."""
    path, content = entry.undo["path"], entry.undo.get("content")
    if vault.resolve(path).exists() and vault.read(path) != (entry.after or ""):
        raise ValueError(f"{path} changed since, so it was left as it is.")
    if content is None:
        vault.delete(path)
        return f"Removed {path}."
    vault.write(path, content)
    return f"Put {path} back as it was."


journal.undoer("vault")(_undo_file)
journal.undoer("skill")(_undo_file)
