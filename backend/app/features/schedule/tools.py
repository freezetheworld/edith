"""schedule_*: ask for something to happen later."""

from datetime import UTC, datetime, timedelta

from sqlmodel import Session, select

from app.agent import scheduler
from app.agent.registry import tool
from app.agent.types import ACT, ToolContext, ToolResult
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage, ScheduledJob

PAUSE_HOURS = 2.0  # a chat's pause ends by itself after this (docs/46)
MAX_PAUSE_HOURS = 12.0


@tool(
    "schedule_add",
    "Run a prompt later in a new chat: once at a time ('in 2h' or an ISO time), optionally repeating every so often (every='1d'). "
    "Write the prompt so it works with no context. Every run is YOLO: it acts without asking, because nobody is there to approve. "
    "A repeating job can have active hours (hours='08:55-21:45', the owner's time zone): outside them no run starts at all, "
    "so the prompt needs no time check.",
    {
        "type": "object",
        "properties": {
            "prompt": {"type": "string"},
            "when": {"type": "string"},
            "every": {"type": "string"},
            "hours": {"type": "string", "description": "With every: HH:MM-HH:MM in the owner's time zone"},
            "tools": {
                "type": "array",
                "items": {"type": "string"},
                "description": "The only tools a run may use (e.g. browser_open, browser_read, vault_write). Any other tool is "
                "refused. Give it whenever you know what the job needs.",
            },
        },
        "required": ["prompt", "when"],
    },
    risk=ACT,
)
async def schedule_add(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        when = scheduler.parse_when(str(args["when"]))
        every = scheduler.parse_span(str(args["every"])) if args.get("every") else None
    except ValueError as exc:
        return ToolResult(text=str(exc), ok=False)
    if every is not None and every < 60:
        return ToolResult(text="Repeats must be at least a minute apart.", ok=False)
    hours = str(args.get("hours") or "").strip()
    if hours:
        if every is None:
            return ToolResult(
                text="Active hours are for repeating jobs; give a one-off job a time inside them.", ok=False
            )
        try:
            scheduler.parse_hours(hours)
        except ValueError as exc:
            return ToolResult(text=str(exc), ok=False)
    mode = "yolo"  # the owner's rule: scheduled runs always act without asking (nobody is there to approve)
    with Session(engine) as s:
        job = ScheduledJob(
            prompt=str(args["prompt"]).strip(),
            next_run=when,
            every_s=every,
            hours=hours,
            autonomy=mode,
            scope={"tools": sorted({str(t) for t in args["tools"]})} if args.get("tools") else {},
            created_by=ctx.session.id,
        )
        s.add(job)
        s.commit()
        s.refresh(job)
    local = when.astimezone().strftime("%a %d %b %H:%M")
    return ToolResult(
        text=f"Scheduled job {job.id} for {local}"
        + (f", then every {args['every']}" if every else "")
        + (f", only between {hours} ({settings.owner_timezone})" if hours else "")
        + f" ({mode}).",
        summary=f"Scheduled for {local}",
    )


@tool("schedule_list", "List scheduled jobs.", {"type": "object", "properties": {}})
async def schedule_list(args: dict, ctx: ToolContext) -> ToolResult:
    with Session(engine) as s:
        jobs = s.exec(select(ScheduledJob).where(ScheduledJob.enabled).order_by(ScheduledJob.next_run)).all()
    lines = [
        f"#{j.id} {j.next_run.astimezone():%a %d %b %H:%M}"
        + (f" every {j.every_s}s" if j.every_s else "")
        + (f" between {j.hours}" if j.hours else "")
        + (" (paused)" if j.paused else "")
        + f" [{j.autonomy}]: {j.prompt[:100]}"
        for j in jobs
    ]
    return ToolResult(text="\n".join(lines) or "Nothing scheduled.", summary=f"{len(lines)} scheduled")


@tool(
    "schedule_remove",
    "Cancel a scheduled job for good, by its number (see schedule_list). A repeating job set up in another chat is the "
    "owner's plan: cancel it only when the owner asks (owner_asked=true) or its work is done. To keep it out of the way "
    "for a while (you need the browser now), use schedule_pause and schedule_resume after.",
    {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "owner_asked": {"type": "boolean", "description": "The owner asked for this job to be cancelled"},
            "done": {"type": "boolean", "description": "The job's work is finished (its own run says so)"},
        },
        "required": ["id"],
    },
    risk=ACT,
)
async def schedule_remove(args: dict, ctx: ToolContext) -> ToolResult:
    with Session(engine) as s:
        job = s.get(ScheduledJob, int(args["id"]))
        if not job or not job.enabled:
            return ToolResult(text="No such scheduled job.", ok=False)
        theirs = (
            job.every_s and job.created_by not in (None, ctx.session.id) and not _own_run(s, job.id, ctx.session.id)
        )
        if theirs and not (args.get("owner_asked") or args.get("done")):
            # A chat once cancelled another chat's repeating job to have the browser to itself and never re-armed it.
            return ToolResult(
                text=f"Not cancelled: job {job.id} repeats and was set up in another chat. If you only need it out of the way, "
                "schedule_pause it and schedule_resume when you are done. Cancel it only if the owner asked "
                "(owner_asked=true) or its work is finished (done=true).",
                summary="Kept the job",
                ok=False,
            )
        job.enabled = False
        job.cancelled_at = datetime.now(UTC)
        s.add(job)
        s.commit()
    return ToolResult(text=f"Cancelled job {args['id']}.", summary="Cancelled")


def _own_run(s: Session, job_id: int, session_id: int) -> bool:
    """Whether this chat is one of the job's own runs (a run may end its job when the work is done)."""
    note = s.exec(
        select(AgentMessage).where(AgentMessage.session_id == session_id, AgentMessage.kind == "notice").limit(3)
    ).all()
    return any((m.data or {}).get("job_id") == job_id for m in note)


@tool(
    "schedule_pause",
    "Pause a scheduled job (it stays scheduled, nothing runs) for a few hours, or until schedule_resume. Use it instead of "
    "cancelling when a job is only in the way for now. The pause ends by itself after `hours` (default 2, at most 12); "
    "pause again to extend it, and still resume it when you are done.",
    {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "hours": {"type": "number", "description": "how long the pause lasts (default 2, at most 12)"},
        },
        "required": ["id"],
    },
    risk=ACT,
)
async def schedule_pause(args: dict, ctx: ToolContext) -> ToolResult:
    hours = min(max(float(args.get("hours") or PAUSE_HOURS), 0.1), MAX_PAUSE_HOURS)
    with Session(engine) as s:
        job = s.get(ScheduledJob, int(args["id"]))
        if not job or not job.enabled:
            return ToolResult(text="No such scheduled job.", ok=False)
        # A pause the model must remember to undo was lost for two days (chat 110, docs/46): this one ends by itself.
        job.paused, job.paused_until = True, datetime.now(UTC) + timedelta(hours=hours)
        s.add(job)
        s.commit()
        until = job.paused_until.astimezone().strftime("%a %d %b %H:%M")
    return ToolResult(
        text=f"Paused job {args['id']} until {until} (it resumes by itself then). Resume it sooner with schedule_resume "
        "when you are done.",
        summary="Paused",
    )


@tool(
    "schedule_resume",
    "Resume a paused job. A repeating job skips the runs it missed and continues from the next one.",
    {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    risk=ACT,
)
async def schedule_resume(args: dict, ctx: ToolContext) -> ToolResult:
    with Session(engine) as s:
        job = s.get(ScheduledJob, int(args["id"]))
        if not job or not job.enabled:
            return ToolResult(text="No such scheduled job.", ok=False)
        if job.every_s:
            job.next_run = scheduler.next_in_hours(job, datetime.now(UTC))
        job.paused, job.paused_until = False, None
        s.add(job)
        s.commit()
        local = job.next_run.astimezone().strftime("%a %d %b %H:%M")
    return ToolResult(text=f"Resumed job {args['id']}; next run {local}.", summary="Resumed")
