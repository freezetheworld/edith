"""The verifier (§14.5): Sanctuary runs a ticket's command checks itself, and checks `owns` against the real diff.

The agent's own report is not proof. Commands are lead-authored strings, so they go through `bash -lc` in the ticket's
worktree with a small environment and a hard 10-minute limit; the whole process group is killed on timeout. A `review`
criterion comes from the reviewer's verdict and an `owner` one from the owner's tick; the verifier only fills command and
owns results. In ask autonomy the first run of each distinct command needs the owner's approval.
"""

import asyncio
import contextlib
import os
import signal
import time
from fnmatch import fnmatch
from pathlib import Path

from sqlmodel import Session, select

from app.features.orchestra import progress, worktree
from app.features.orchestra import tickets as ticketlib
from app.features.orchestra.models import Mission, Ticket
from app.foundation.db import engine
from app.foundation.models import AgentSession

TIMEOUT_S = 600
TAIL = 1500


async def _run(command: str, cwd: str) -> dict:
    """Run one lead-authored check through bash in the worktree; exit 0 means passed."""
    started = time.monotonic()
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", str(Path.home())),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TERM": "dumb",
        "GIT_TERMINAL_PROMPT": "0",
    }
    proc = await asyncio.create_subprocess_exec(
        "bash",
        "-lc",
        command,
        cwd=cwd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
        env=env,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=TIMEOUT_S)
        exit_code, text = proc.returncode, out.decode(errors="replace")
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        await proc.wait()
        exit_code, text = None, "Timed out after 600 s and was killed."
    return {
        "passed": exit_code == 0,
        "exit": exit_code,
        "ms": int((time.monotonic() - started) * 1000),
        "tail": text[-TAIL:],
    }


def _autonomy(mission_id: int) -> str:
    with Session(engine) as s:
        mission = s.get(Mission, mission_id)
        chat = s.get(AgentSession, mission.session_id) if mission else None
    return chat.autonomy if chat else "ask"


def _ran_before(ticket: Ticket, command: str) -> bool:
    return any(
        isinstance(c, dict) and c.get("check") == "command" and c.get("run") == command and c.get("result")
        for c in ticket.criteria or []
    )


async def _allowed(ticket: Ticket, command: str) -> bool:
    """In yolo a check runs directly; in ask the first run of each distinct command is the owner's decision."""
    if _autonomy(ticket.mission_id) == "yolo" or _ran_before(ticket, command):
        return True
    from app.agent import runner

    mission = None
    with Session(engine) as s:
        mission = s.get(Mission, ticket.mission_id)
        if mission:
            s.expunge(mission)
    if mission is None:
        return False
    return await runner._approve(mission.session_id, f"Run checks for {ticket.key}: {command}")


async def verify(ticket: Ticket, mission: Mission) -> dict:
    """Fill the command and owns results, record one criteria event, and return {passed, results}."""
    repo = mission.repo or ""
    files: list[str] | None = None
    results = []
    for criterion in list(ticket.criteria or []):
        if not isinstance(criterion, dict):
            continue
        check = criterion.get("check")
        cid = str(criterion.get("id") or "")
        if check == "command":
            command = str(criterion.get("run") or "")
            if not command:
                result = {"passed": False, "exit": None, "ms": 0, "tail": "This criterion has no run command."}
            elif not ticket.worktree or not Path(ticket.worktree).exists():
                result = {"passed": False, "exit": None, "ms": 0, "tail": "This ticket has no worktree to run in."}
            elif not await _allowed(ticket, command):
                result = {"passed": False, "exit": None, "ms": 0, "tail": "The owner declined to run this check."}
            else:
                result = await _run(command, ticket.worktree)
            ticketlib.set_criteria_result(ticket, cid, result)
            results.append({"id": cid, "check": check, **result})
        elif check == "owns":
            if files is None:
                with contextlib.suppress(worktree.WorktreeError):
                    files = (
                        await worktree.changed_files(repo, ticket.base_commit, ticket.branch)
                        if ticket.worktree and ticket.base_commit and ticket.branch
                        else []
                    )
            outside = [] if not ticket.owns else [f for f in files or [] if not any(fnmatch(f, g) for g in ticket.owns)]
            result = {"passed": not outside, "exit": 0 if not outside else 1, "ms": 0, "files": outside}
            ticketlib.set_criteria_result(ticket, cid, result)
            results.append({"id": cid, "check": check, **result})
    ticketlib.record(
        ticket,
        "criteria",
        "system",
        {"results": [{k: v for k, v in r.items() if k != "tail"} for r in results]},
    )
    failed = [r for r in results if not r["passed"]]
    return {"passed": not failed, "results": results}


def decide(ticket: Ticket) -> None:
    """After the verifier: in_review when the checks pass, changes_requested when one failed, approved when no review is
    needed and every criterion (owner included) has passed."""
    if ticket.state != "verifying":
        return
    total, passed, _ = progress.criteria_counts(ticket)
    verifiable = [
        c
        for c in ticket.criteria or []
        if isinstance(c, dict) and c.get("check") in ("command", "owns")
    ]
    bad = [
        c
        for c in verifiable
        if (c.get("result") or {}).get("passed") is not True
    ]
    if bad:
        names = ", ".join(str(c.get("id") or c.get("text") or "?") for c in bad)
        ticketlib.transition(ticket, "changes_requested", "system", f"checks failed: {names}")
        return
    if not progress.review_required(ticket) and progress.all_passed(ticket):
        ticketlib.transition(ticket, "approved", "system", "checks passed and no review is needed")
        return
    ticketlib.transition(ticket, "in_review", "system", "checks passed" if total else "nothing to check")


def apply_verdict(ticket: Ticket, verdict: str, findings: list, by_task: int) -> None:
    """A reviewer's approve/changes decision, with findings. Applied when the review attempt finishes."""
    ticketlib.set_verdict(ticket, verdict, findings, by_task)
    ticketlib.record(ticket, "verdict", "reviewer", {"verdict": verdict, "findings": findings, "by_task": by_task})
    if ticket.state == "changes_requested":
        # Left there by a failed attempt (an outage, a step limit), then reviewed again: the new verdict decides.
        ticketlib.transition(ticket, "in_review", "reviewer", "a new review ran")
    if verdict == "approve":
        if progress.all_passed(ticket):
            ticketlib.transition(ticket, "approved", "reviewer", "the reviewer approved")
        # otherwise it stays in_review: an owner criterion is still open
    else:
        ticketlib.transition(ticket, "changes_requested", "reviewer", "the reviewer asked for changes")


def tick_owner(ticket: Ticket, criterion_id: str, passed: bool, actor: str = "owner") -> None:
    """The owner ticks an owner criterion; when everything is in, the ticket is approved."""
    ticketlib.set_criteria_result(
        ticket, criterion_id, {"passed": bool(passed), "by": actor}
    )
    ticketlib.record(ticket, "criteria", actor, {"criterion": criterion_id, "passed": bool(passed)})
    if passed and progress.all_passed(ticket) and ticket.state in ("in_review", "verifying"):
        ticketlib.transition(ticket, "approved", actor, "every criterion passed")


def latest_for(ticket_id: int) -> dict:
    """The last criteria event, for the inspector and the board."""
    from app.features.orchestra.models import TicketEvent

    with Session(engine) as s:
        row = s.exec(
            select(TicketEvent)
            .where(TicketEvent.ticket_id == ticket_id, TicketEvent.kind == "criteria")
            .order_by(TicketEvent.id.desc())
        ).first()
    return dict(row.data or {}) if row else {}
