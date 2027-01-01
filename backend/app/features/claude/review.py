"""Reviews on Claude (settings.orchestra_review_engine = "claude"): a review attempt runs Claude Code headless on the
review model (Sonnet by default) inside the ticket's worktree, instead of the crew reviewer's own model.

Claude gets the whole review in one prompt (the ticket, its criteria, the last findings, the diff range), may read and
run commands but never edit (Edit/Write are denied, and it is told not to change files), and ends its answer with a
JSON verdict that becomes the ticket's review_verdict. No MCP server and no Sanctuary tools: it cannot touch tickets,
the team or anything outside the worktree's commands.

When Claude Code cannot run (not installed, logged out, out of usage), `run` returns None and the scheduler falls back
to the crew reviewer, so a usage limit slows reviews down instead of stopping the mission."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import signal

from app.agent.adapters import rows
from app.features.claude import accounts, policy
from app.features.orchestra import tickets as ticketlib
from app.features.orchestra.models import AgentTask, Ticket
from app.foundation.config import settings

log = logging.getLogger("orchestra.claude_review")

DENIED = ("Edit", "Write", "MultiEdit", "NotebookEdit", "WebFetch", "WebSearch", "Task")
BRIEF = (
    "You are a code reviewer inside Sanctuary's orchestra. You review a change you did not write, in its git worktree"
    " (your working directory). Never modify, create or delete files and never commit: you only read and run checks."
    " Be blunt and fair, never rubber-stamp: name real concerns with file and line, or say exactly what you checked and"
    " why you found none."
)
VERDICT_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)

# task id -> the running Claude process, so stopping the task stops the review.
PROCS: dict[int, asyncio.subprocess.Process] = {}


def prompt_for(ticket: Ticket, task: AgentTask) -> str:
    spec = task.spec or {}
    lines = [
        f"Review ticket {ticket.key}: {ticket.title}",
        "",
        ticket.description.strip() or "(no description)",
    ]
    criteria = [c for c in ticket.criteria or [] if isinstance(c, dict)]
    if criteria:
        lines += ["", "Acceptance criteria:"]
        for c in criteria:
            run = f"  (run: {c['run']})" if c.get("run") else ""
            lines.append(f"- {c.get('text', '')}{run}")
    findings = (ticket.review or {}).get("findings") or []
    if findings:
        lines += ["", "The previous review's findings (check each one is really fixed):"]
        lines += [f"- [{f.get('severity', 'should')}] {f.get('file', '')}:{f.get('line', 0)} {f.get('text', '')}" for f in findings]
    if owns := spec.get("owns") or ticket.owns:
        lines += ["", "The change may only touch: " + ", ".join(map(str, owns))]
    if acceptance := spec.get("acceptance"):
        lines += ["", "Run these:", *[f"- {a}" for a in acceptance]]
    if constraints := str(spec.get("constraints") or "").strip():
        lines += ["", f"Constraints: {constraints}"]
    base = ticket.base_commit or "the base branch"
    lines += [
        "",
        f"The change is `git diff {base}` (committed and uncommitted). Read it and the code around it, run the build"
        " and tests, and check it against what was asked: nothing less, nothing more.",
        "",
        "End your answer with exactly one fenced JSON block, the verdict:",
        '```json\n{"verdict": "approve" | "changes", "findings": [{"severity": "blocking" | "should" | "nit",'
        ' "file": "path", "line": 0, "text": "what is wrong and why"}]}\n```',
        "approve only when nothing blocking is left. Your time is limited: write the verdict before you run out.",
    ]
    return "\n".join(lines)


def parse_verdict(text: str) -> tuple[str, list[dict]] | None:
    """The last ```json block's verdict and findings, cleaned like review_verdict cleans them; None when there is none."""
    for raw in reversed(VERDICT_RE.findall(text or "")):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        verdict = str(data.get("verdict") or "")
        if verdict not in ("approve", "changes"):
            continue
        findings = []
        for f in data.get("findings") or []:
            if isinstance(f, dict):
                line = f.get("line")
                findings.append(
                    {
                        "severity": str(f.get("severity") or "should"),
                        "file": str(f.get("file") or ""),
                        "line": int(line) if isinstance(line, int | float) else 0,
                        "text": str(f.get("text") or "")[:1000],
                    }
                )
        return verdict, findings
    return None


def argv(prompt: str) -> list[str]:
    out = [
        settings.claude_bin,
        "-p",
        prompt,
        "--output-format",
        "json",
        "--permission-prompts",
        "none",
        "--strict-mcp-config",
        "--settings",
        policy.deny_policy_json(),
        "--append-system-prompt",
        BRIEF,
        "--permission-mode",
        "bypassPermissions",
        "--disallowedTools",
        *DENIED,
    ]
    if settings.orchestra_review_model:
        out += ["--model", settings.orchestra_review_model]
    if settings.claude_max_budget_usd > 0:
        out += ["--max-budget-usd", f"{settings.claude_max_budget_usd:g}"]
    return out


async def run(task: AgentTask, ticket: Ticket, chat_id: int, timeout_s: float) -> str | None:
    """Run the review; its answer (the verdict is already recorded on the ticket), or None when Claude could not run."""
    if not os.path.isfile(settings.claude_bin) or not task.worktree:
        return None
    account = accounts.active()
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv(prompt_for(ticket, task)),
            cwd=task.worktree,
            env=policy.build_env(account_env=accounts.env_for(account)),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=8 * 1024 * 1024,
        )
    except OSError as exc:
        log.warning("could not start the Claude reviewer: %s", exc)
        return None
    PROCS[task.id] = proc
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout_s)
    except TimeoutError:
        kill(task.id)
        await proc.wait()
        return "The Claude review ran out of time before giving a verdict."
    finally:
        PROCS.pop(task.id, None)
    try:
        result = json.loads(out.decode(errors="replace").strip().splitlines()[-1])
    except (json.JSONDecodeError, IndexError):
        result = {}
    text = str(result.get("result") or "")
    if proc.returncode != 0 or result.get("is_error") or not result:
        # Logged out, out of usage, a CLI error: the crew reviewer takes the review instead. A usage limit also moves
        # Claude runs to the next free account (docs/49), so the next review can be Claude's again.
        if hit := accounts.limit_text(f"{text}\n{err.decode(errors='replace')}"):
            with contextlib.suppress(Exception):
                await accounts.failover(account, hit)
        log.warning("the Claude reviewer failed (exit %s): %s", proc.returncode, (text or err.decode(errors="replace"))[-300:])
        return None
    model = settings.orchestra_review_model or "Claude"
    cost = result.get("total_cost_usd")
    answer = f"Reviewed by Claude ({model}){f', ${cost:.2f}' if isinstance(cost, int | float) else ''}.\n\n{text}"
    rows.add(chat_id, "assistant", answer, {"engine": "claude", "model": model})
    parsed = parse_verdict(text)
    if parsed is not None:
        fresh = ticketlib.find(ticket.key) or ticket
        ticketlib.set_verdict(fresh, parsed[0], parsed[1], task.id)
    return answer


def kill(task_id: int) -> bool:
    proc = PROCS.get(task_id)
    if proc is None or proc.returncode is not None:
        return False
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGTERM)  # its own session: the review's builds and tests go with it
    return True
