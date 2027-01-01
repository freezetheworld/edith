"""selfedit tools: stage an edit as a diff, then apply it only after owner approval.

Pedagogy:
  * self_edit_propose — READ risk: renders the exact diff of a proposed change
    against the file as it is on disk. It writes nothing. It stores a pending
    Proposal (with the computed diff) in the session store and returns the diff
    and a proposal id so the owner can review it in the panel before approving.
  * self_edit_apply — ACT risk: writes an approved Proposal to disk, reusing the
    code feature's snapshot + atomic write helpers. The door is the same one
    code_patch uses (risk=ACT + owner approval), so self-edit can never change
    code more freely than ordinary code edits.
"""

from __future__ import annotations

from pathlib import Path

from app.agent.registry import tool
from app.agent.types import ToolContext, ToolResult
from app.features.code import codekit
from app.features.code.tools import _remember, _snapshot, _write
from app.features.selfedit.store import Proposal, SelfEditError, store

_EDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "op": {"type": "string", "enum": ["replace", "delete", "insert_before", "insert_after"]},
        "symbol": {"type": "string"},
        "part": {"type": "string", "enum": ["body"]},
        "lines": {"type": "array", "items": {"type": "integer"}},
        "text": {"type": "string"},
        "new": {"type": "string"},
    },
}


def _fail(exc: Exception) -> ToolResult:
    return ToolResult(text=str(exc), summary=str(exc)[:80], ok=False)


def _describe_propose(args: dict, ctx: ToolContext) -> str:
    try:
        p = codekit.guard(str(args["path"]))
        return f"Stage an edit to {p}"
    except Exception as exc:  # noqa: BLE001
        return f"Stage an edit: {exc}"


@tool(
    "self_edit_propose",
    "Stage a proposed edit to EDITH's own source (backend or frontend) as a diff WITHOUT writing it. "
    "Pass path plus edits (anchors) OR a unified diff. Returns the exact diff and a proposal id. "
    "The change is not applied until you approve it via self_edit_apply or the panel. "
    "Use this to change the agent's code/UI in a reviewable, reversible way.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "edits": {"type": "array", "items": _EDIT_SCHEMA},
            "diff": {"type": "string", "description": "alternative to edits: a unified diff (@@ hunks) for this one file"},
            "allow_broken": {"type": "boolean"},
        },
        "required": ["path"],
    },
    risk="read",
    describe=_describe_propose,
)
async def self_edit_propose(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        prop = store.stage(
            ctx.session.id,
            str(args["path"]),
            edits=args.get("edits"),
            diff_input=args.get("diff"),
            allow_broken=bool(args.get("allow_broken")),
        )
    except (SelfEditError, KeyError, codekit.CodeError) as exc:
        return _fail(exc)
    return ToolResult(
        text=(
            f"Staged proposal {prop.id} for {prop.path}\n"
            f"{prop.diff[:6000]}\n\n"
            f"Approve with self_edit_apply(proposal_id='{prop.id}') or in the panel."
        ),
        summary=f"Staged {prop.summary} (proposal {prop.id})",
        diff=prop.diff,
    )


def apply_proposal_to_disk(prop: Proposal, session_id: int) -> ToolResult:
    """Write an approved Proposal to disk using the code feature's atomic write + snapshot.

    Called by self_edit_apply and by the panel's approve endpoint so both paths
    share identical write semantics.
    """
    p = Path(prop.path)
    _snapshot(session_id, p, prop.old, prop.new)
    _write(p, prop.new)
    _remember(session_id, p, codekit.sha(prop.new))
    add, rem = prop.summary.count("+"), 0
    try:
        rem = sum(1 for ln in prop.diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))
        add = sum(1 for ln in prop.diff.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    except Exception:  # noqa: BLE001
        pass
    return ToolResult(
        text=f"Applied proposal {prop.id} to {p} (+{add} −{rem}), now {len(prop.new.splitlines())} lines, version {codekit.sha(prop.new)}.\n{prop.diff[:4000]}",
        summary=f"Applied {prop.summary}",
        diff=prop.diff,
        path=str(p),
    )


def _describe_apply(args: dict, ctx: ToolContext) -> str:
    prop = store.get(str(args.get("proposal_id", "")))
    if not prop:
        return f"Apply staged proposal {args.get('proposal_id')} (not found)"
    diff = prop.diff if len(prop.diff) <= 3000 else prop.diff[:3000] + "\n… (diff continues in the Self-edit page)"
    return f"Change EDITH's own source: {prop.path}\n{diff}"


@tool(
    "self_edit_apply",
    "Apply a previously staged self-edit proposal (see self_edit_propose) to disk. "
    "This WRITES the file and requires your approval (risk=ACT), same as code_patch. "
    "Pass the proposal_id returned by self_edit_propose.",
    {
        "type": "object",
        "properties": {"proposal_id": {"type": "string"}},
        "required": ["proposal_id"],
    },
    risk="act",
    describe=_describe_apply,
)
async def self_edit_apply(args: dict, ctx: ToolContext) -> ToolResult:
    prop = store.get(str(args.get("proposal_id", "")))
    if not prop:
        return _fail(SelfEditError("No such proposal."))
    if prop.session_id != ctx.session.id:
        return _fail(SelfEditError("This proposal belongs to another session."))
    try:
        store.apply(prop.id)  # status guard + on-disk staleness check
    except SelfEditError as exc:
        return _fail(exc)
    return apply_proposal_to_disk(prop, ctx.session.id)
