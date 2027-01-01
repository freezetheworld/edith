"""What an agent may do alone. A veto on tool.call: allow, refuse, or ask the person first (see features/safety/decide.py)."""

import json
from collections.abc import Awaitable, Callable
from weakref import WeakKeyDictionary

from app.agent import modes
from app.agent.adapters import rows
from app.agent.adapters.tools_registry import detached
from app.agent.registry import TOOLS
from app.agent.types import READ, ToolContext
from app.core import Deny, Event
from app.features.safety import decide as policy
from app.features.safety import injection

# Asks the person; returns True if approved. The runner provides it, so the extension stays testable.
Approver = Callable[[int, str], Awaitable[bool]]


def install(scope, approve: Approver) -> None:
    async def check(e: Event):
        tool = TOOLS.get(e.data["name"])
        if not tool:
            return None  # the tool port reports unknown tools
        args = e.data["args"]
        agent = detached(e.session)  # the mode can change mid-turn; never trust a copy taken when the turn began
        risk = await tool.risk_of(args, ToolContext(session=agent))
        verdict = policy.decide(risk, modes.autonomy_for(agent), tool.name)
        if refused := policy.outside_scope(job_scope(agent), tool.name):
            return Deny(refused, "Blocked (outside the job's scope)")
        taint = injection.taint_of(e.session)
        if taint and verdict == policy.ALLOW and (risk != READ or tool.name in injection.TAINT_GATED_READS):
            # This chat read text that tried to instruct the agent. Whatever the mode (yolo, "runs without asking"), a person decides now.
            verdict = policy.NEEDS_APPROVAL
            if getattr(agent, "job_id", None):
                # A scheduled run: nobody is there to decide, so waiting would hang the run. Refuse instead (docs/53 Phase 4).
                return Deny(
                    f"Refused: this unattended run read suspicious content from {taint['source']}, so nothing but reading "
                    "is allowed for the rest of it. Do not retry; report what you found and what you could not do.",
                    "Blocked (tainted unattended run)",
                )
        if verdict == policy.DENY:
            return Deny(
                "Refused: this session is read-only. Do not retry; say what you would have done.", "Blocked (read-only)"
            )
        if verdict == policy.NEEDS_APPROVAL:
            rows.set_status(e.session, "waiting")
            what = (
                await tool.describe(args, ToolContext(session=agent))
                if tool.describe
                else f"{e.data['name']} {_args_text(args)}"
            )
            if taint:
                what = f"⚠ Suspicious content came from {taint['source']} ({', '.join(taint['rules'])}). Check this is what YOU want:\n{what}"
            allowed = await approve(e.session, what)
            rows.set_status(e.session, "running")
            if not allowed:
                return Deny("The user declined this action. Do not retry it.", "You declined")
        return None

    scope.on("tool.call", check, phase="policy", timeout=None)  # waiting for a person has no deadline

    def citations(e: Event) -> None:
        """A reply that cites a fence id instead of its [n] is corrected before it is stored (docs/43 follow-up)."""
        text = e.data.get("content")
        if text:
            e.data["content"] = injection.fix_citations(text)

    scope.on("model.reply", citations, phase="rewrite")  # before the projector stores it (observe)


# Per kernel: how to lift the refusal this plugin left behind when it was unloaded.
_lifts: "WeakKeyDictionary[object, Callable[[], None]]" = WeakKeyDictionary()


def refuse(_: Event) -> Deny:
    return Deny("The safety check is not loaded, so no tool may run.", "Blocked (no safety check)")


def setup(scope) -> None:
    """The policy plugin. Unloading it leaves `refuse` on tool.call: removing the check must never mean removing the
    limits. Coming back lifts that refusal first. Cleanups run newest first, so the check goes before the refusal arrives."""
    kernel = scope.kernel
    _lifts.pop(kernel, lambda: None)()

    def fail_closed() -> None:
        _lifts[kernel] = kernel.bus.on("tool.call", refuse, phase="policy")

    scope.add(fail_closed)
    install(scope, scope.service("approve"))


def job_scope(agent) -> dict:
    """The scope of the scheduled job this chat is a run of, or {} (no job, or no scope)."""
    job_id = getattr(agent, "job_id", None)
    if not job_id:
        return {}
    from sqlmodel import Session

    from app.foundation.db import engine
    from app.foundation.models import ScheduledJob

    with Session(engine) as s:
        job = s.get(ScheduledJob, job_id)
        return dict(job.scope or {}) if job else {}


def _args_text(args: dict, limit: int = 1500) -> str:
    """Enough of the arguments that a harmful second task or the tail of a prompt is visible before you approve."""
    text = json.dumps(args, ensure_ascii=False, indent=1)
    return text if len(text) <= limit else text[:limit] + f"\n… ({len(text) - limit:,} more characters)"
