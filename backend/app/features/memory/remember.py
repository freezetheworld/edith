"""Memory: the few facts EDITH carries into every conversation, in two stores with a character budget each.

    owner        who the owner is, how they like things done, the people in their life
    environment  this machine and its setup, and standing conventions that belong to no single task

Task know-how (a procedure, a fix, a pitfall, how a project's tests run) is not memory: it goes in a vault skill
(skills/<name>.md), which loads only when it is relevant. Memory is the narrow exception for what matters in EVERY
chat. Entries are facts, not orders ("The owner prefers short answers", never "Always answer briefly"): an order is
re-read later as if the owner had just given it. When a store is full, EDITH consolidates (replace) instead of adding.
The idea and the budgets come from Hermes Agent's MEMORY.md / USER.md.
"""

from datetime import timedelta

from sqlmodel import Session, select

from app.agent.registry import tool
from app.agent.types import ACT, READ, ToolContext, ToolResult
from app.foundation import journal
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import ActivityEntry, Memory, now

KINDS = ["fact", "preference", "person", "lesson"]
SCOPES = ["owner", "environment"]
REVIEW_DAYS = 180  # docs/53 Phase 6: after this a fact is shown as unchecked until it is confirmed or replaced
BUDGET = {"owner": lambda: settings.memory_owner_chars, "environment": lambda: settings.memory_environment_chars}


def used(s: Session, scope: str, without: int | None = None) -> int:
    rows = s.exec(select(Memory).where(Memory.scope == scope)).all()
    return sum(len(m.text) for m in rows if m.id != without)


async def _remember_risk(args: dict, ctx: ToolContext) -> str:
    """A memory goes into every future prompt. After the chat read something that tried to instruct her, saving one
    needs the owner's approval: that is exactly how a hostile page would plant a standing instruction."""
    from app.features.safety import injection

    return ACT if injection.taint_of(ctx.session.id) else READ


async def _remember_describe(args: dict, ctx: ToolContext) -> str:
    what = "Replace a memory with" if args.get("replace") else "Remember in every future conversation"
    return f"{what}: “{str(args.get('text', ''))[:200]}” ({args.get('scope') or 'environment'})"


@tool(
    "remember",
    "Save a FACT that matters in every future conversation, whatever the task. scope=owner: about the owner (who they are, "
    "their preferences, their people). scope=environment: this machine, its setup, standing conventions. Not for task "
    "know-how: a procedure, a fix, a pitfall or how a project works goes in a vault skill (vault_write skills/<name>.md). "
    "Write it as a fact ('The owner prefers short answers'), never an order to yourself. One sentence. Each store has a "
    "small budget: when it is full, use replace to merge or update an entry that says something similar.",
    {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "the fact, one sentence"},
            "scope": {"type": "string", "enum": SCOPES},
            "kind": {"type": "string", "enum": KINDS},
            "replace": {"type": "string", "description": "optional: a few words of an existing entry to overwrite with text"},
        },
        "required": ["text", "scope"],
    },
    risk=_remember_risk,
    describe=_remember_describe,
)
async def remember(args: dict, ctx: ToolContext) -> ToolResult:
    text = str(args.get("text") or "").strip()
    scope = args.get("scope") if args.get("scope") in SCOPES else "environment"
    kind = args.get("kind") if args.get("kind") in KINDS else "fact"
    if not text:
        return ToolResult(text="Nothing to remember.", ok=False)
    budget = BUDGET[scope]()
    with Session(engine) as s:
        if s.exec(select(Memory).where(Memory.text == text)).first():
            return ToolResult(text="Already remembered. Nothing to do.", summary="Already remembered")
        target = None
        if needle := str(args.get("replace") or "").strip():
            hits = [m for m in s.exec(select(Memory).where(Memory.scope == scope)).all() if needle.lower() in m.text.lower()]
            if len(hits) != 1:
                return ToolResult(
                    text=f"replace must match exactly one {scope} entry; {len(hits)} contain {needle!r}. Use more of its words.",
                    summary="Replace matched nothing" if not hits else "Replace matched several",
                    ok=False,
                )
            target = hits[0]
        after = used(s, scope, target.id if target else None) + len(text)
        if after > budget:
            rows = s.exec(select(Memory).where(Memory.scope == scope).order_by(Memory.id)).all()
            listing = "\n".join(f"- [{m.id}] {m.text}" for m in rows)
            return ToolResult(
                text=(
                    f"The {scope} memory is full ({after:,} of {budget:,} characters with this one). Consolidate instead: "
                    f"use replace to merge this into an entry that covers something close, or forget one that no longer "
                    f"matters. Current entries:\n{listing}"
                ),
                summary=f"{scope.capitalize()} memory full",
                ok=False,
            )
        before = target.text if target else None
        review = now() + timedelta(days=REVIEW_DAYS)
        if target:  # the old text stays in the journal entry below: a replaced fact keeps its history
            target.text, target.kind = text, kind
            target.source_session_id, target.review_at = ctx.session.id, review
            s.add(target)
            row = target
        else:
            row = Memory(text=text, kind=kind, scope=scope, source="agent", source_session_id=ctx.session.id, review_at=review)
            s.add(row)
        s.commit()
        s.refresh(row)
    from app.agent import context

    context.bump()
    journal.record(
        "memory", "replaced" if target else "added", text, subject=f"memory:{row.id}", before=before, after=text,
        reason=f"{'About you' if scope == 'owner' else 'Environment'} · {kind}", session=ctx.session,
        undo={"id": row.id, "text": before} if target else {"id": row.id, "delete": True},
    )  # fmt: skip
    verb = "Updated" if target else "Remembered"
    return ToolResult(
        text=f"{verb} as #{row.id} ({scope}, {after:,}/{budget:,} characters). Saved; it will be in your next conversation.",
        summary=f"{verb}: {text[:70]}",
    )


async def _forget_describe(args: dict, ctx: ToolContext) -> str:
    with Session(engine) as s:
        row = s.get(Memory, int(args.get("id", 0)))
    return f"Forget memory #{args.get('id')}: “{row.text[:80]}”" if row else f"Forget memory #{args.get('id')}"


@tool(
    "forget",
    "Delete one memory by its number.",
    {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    risk=ACT,
    describe=_forget_describe,
)
async def forget(args: dict, ctx: ToolContext) -> ToolResult:
    with Session(engine) as s:
        row = s.get(Memory, int(args["id"]))
        if not row:
            return ToolResult(text="No such memory.", ok=False)
        gone = {"text": row.text, "kind": row.kind, "scope": row.scope, "source": row.source}
        s.delete(row)
        s.commit()
    from app.agent import context

    context.bump()
    journal.record("memory", "forgot", gone["text"], subject=f"memory:{args['id']}", before=gone["text"], session=ctx.session, undo={"restore": gone})
    return ToolResult(text="Forgotten.", summary=f"Forgot #{args['id']}")


@journal.undoer("memory")
def _undo(entry: ActivityEntry) -> str:
    u = entry.undo
    with Session(engine) as s:
        if "restore" in u:
            s.add(Memory(**u["restore"]))
            message = "Memory restored."
        else:
            row = s.get(Memory, u["id"])
            if row is None or row.text != entry.after:
                raise ValueError("That memory changed since, so it was left as it is.")
            if u.get("delete"):
                s.delete(row)
                message = "Memory removed."
            else:
                row.text = u["text"]
                s.add(row)
                message = "Memory put back as it was."
        s.commit()
    from app.agent import context

    context.bump()
    return message
