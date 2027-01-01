"""What an agent may do unattended. One decision point, so changing the rules means changing this file."""

from app.agent.types import ACT, DANGER

READ_ONLY, ASK, YOLO = "read_only", "ask", "yolo"
AUTONOMY = (READ_ONLY, ASK, YOLO)

ALLOW, DENY, NEEDS_APPROVAL = "allow", "deny", "needs_approval"

# Tools the owner approves every time, YOLO included: EDITH changing her own source is the one action where
# "runs without asking" must not apply, because the change outlives the chat that made it.
OWNER_ONLY = frozenset({"self_edit_apply"})


def decide(risk: str, autonomy: str, tool: str = "") -> str:
    if autonomy == "auto":  # the mode's old name, for chats saved before the rename
        autonomy = YOLO
    if tool in OWNER_ONLY:
        return DENY if autonomy == READ_ONLY else NEEDS_APPROVAL
    if autonomy == YOLO:  # yolo means yolo: nothing asks, not even the shell
        return ALLOW
    if risk == DANGER:
        return DENY if autonomy == READ_ONLY else NEEDS_APPROVAL
    if risk != ACT:
        return ALLOW
    return {READ_ONLY: DENY, ASK: NEEDS_APPROVAL}.get(autonomy, NEEDS_APPROVAL)


# Tools a scoped run may always use: they change nothing outside the chat itself.
SCOPE_FREE = frozenset({"ask_user", "plan_set", "plan_update", "note", "memory_recall", "think"})


def outside_scope(scope: dict, tool: str) -> str:
    """A refusal when a scheduled job's scope does not list this tool (docs/53 Phase 4); "" when it may run."""
    allowed = scope.get("tools") if scope else None
    if not allowed or tool in allowed or tool in SCOPE_FREE:
        return ""
    return (
        f"Refused: this scheduled job may only use {', '.join(sorted(allowed))}; {tool} is outside its scope. Do not "
        "retry; do the job with those tools, or report that it needs more."
    )
