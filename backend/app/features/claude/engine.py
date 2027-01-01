"""Run Claude Code for one chat, one turn at a time, and keep the session it continues.

One Claude session belongs to a root chat (a crew member shares its parent's). Every entry point — `claude_ask` and the
panel's `/say` — takes the same lock, because two `--resume` runs at once would fork or corrupt the session. The process
gets its own process group, a minimal environment and the Agent workspace as cwd, and it is killed as a group on a
timeout, Stop or a cancelled chat turn.

A lead run (docs/31 §5, `run(..., lead_mission=…)`) is the same machinery: the mission repo's main checkout as cwd and
exactly one MCP server, the sanctuary one, attached with the LEAD_BRIEF.
"""

import asyncio
import contextlib
import json
import os
import signal
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from sqlmodel import Session, col, select

from app.agent import live_bus
from app.agent.adapters.store_sql import SqlStore
from app.core import Event
from app.features.claude import accounts, live, policy, stream
from app.features.code import workspace
from app.foundation.config import settings
from app.foundation.db import engine as db_engine
from app.foundation.models import AgentEvent, AgentSession

SESSION, TURN, RUNNING = "claude.session", "claude.turn", "claude.running"
PREFS = "claude.prefs"  # docs/50 B: the chat's own Claude settings, latest row wins
PREF_DEFAULTS = {"model": "", "effort": "", "account": "auto", "tier": "", "plan": False, "cwd": "", "add_dirs": []}
MAX_ADD_DIRS = 5
PID = "claude.pid"  # the process group of a running turn, so a restart can stop what it orphaned
PROMPT_CAP = 32_000
RESULT_CAP = 12_000
ERROR_TAIL = 8 * 1024  # only the end of stderr is kept
STOP_GRACE_S = 5


@dataclass
class Running:
    root: int
    n: int
    by: str
    prompt: str
    session_id: str
    model: str
    tier: str
    at: int
    stopped: bool = False
    proc: asyncio.subprocess.Process | None = None


_running: dict[int, Running] = {}
_locks: dict[int, asyncio.Lock] = {}


def lock(root: int) -> asyncio.Lock:
    """The one lock for a root chat's Claude session, shared by EDITH, her crew and the owner's panel."""
    return _locks.setdefault(int(root), asyncio.Lock())


def root_chat(session_id: int) -> int:
    """Walk parent_id to the top chat: a crew member shares the conversation's Claude session."""
    with Session(db_engine) as s:
        seen: set[int] = set()
        row = s.get(AgentSession, session_id)
        while row and row.parent_id and row.id not in seen:
            seen.add(row.id)
            parent = s.get(AgentSession, row.parent_id)
            if parent is None:
                break
            row = parent
        return row.id if row else int(session_id)


def _rows(root: int, types: tuple[str, ...]) -> list[AgentEvent]:
    with Session(db_engine) as s:
        return list(
            s.exec(
                select(AgentEvent)
                .where(AgentEvent.session_id == root, col(AgentEvent.type).in_(types))
                .order_by(col(AgentEvent.id))
            ).all()
        )


def session_for(root: int) -> dict | None:
    """The latest Claude session for this root chat."""
    rows = _rows(root, (SESSION,))
    return dict(rows[-1].data or {}) if rows else None


def turns(root: int) -> list[dict]:
    return [dict(row.data or {}) for row in _rows(root, (TURN,))]


def new_session(
    root: int, model: str = "", cwd: str | None = None, account: str | None = None, fork_from: str = ""
) -> dict:
    """Append a fresh Claude session (a new `--session-id`) and return it. Lead sessions carry the mission repo as cwd.
    `fork_from` (docs/50 D): the session whose history this one starts from (`--fork-session`)."""
    existing = _rows(root, (SESSION,))
    data = {
        "session_id": str(uuid.uuid4()),
        "seq": len(existing) + 1,
        "cwd": cwd or str(workspace.root()),
        "model": model or settings.claude_model,
        "account": account or accounts.active(),  # docs/49: the transcript lives in this account's folder
        "at": int(time.time() * 1000),
    }
    if fork_from:
        data["fork_from"] = fork_from
    SqlStore().append(Event(SESSION, root, data))
    return data


# ---- per-chat settings and past sessions (docs/50 B, D) ------------------------------------------------------------


def check_folder(path: str) -> str:
    """A folder Claude may work in: an existing directory inside the Agent workspace, never a credentials or VCS
    folder. Relative paths are taken from the workspace root. Raises ValueError with a message for the owner."""
    base = workspace.root().resolve()
    raw = str(path or "").strip()
    if not raw:
        return ""
    target = (base / raw).resolve() if not os.path.isabs(raw) else Path(raw).resolve()
    if target != base and base not in target.parents:
        raise ValueError(f"{raw} is outside the Agent workspace ({base}).")
    if any(part in workspace.DENY for part in target.relative_to(base).parts):
        raise ValueError(f"{raw} is a credentials or version-control folder.")
    if not target.is_dir():
        raise ValueError(f"{raw} is not a folder.")
    return str(target)


def prefs(root: int) -> dict:
    rows = _rows(root, (PREFS,))
    return {**PREF_DEFAULTS, **(dict(rows[-1].data or {}) if rows else {})}


def save_prefs(root: int, changes: dict) -> dict:
    """Validate and store the chat's Claude settings. Unknown keys are ignored; a bad value raises ValueError."""
    current = prefs(root)
    out = dict(current)
    if "model" in changes:
        model = str(changes["model"] or "").strip()
        if len(model) > 100 or any(c.isspace() for c in model):
            raise ValueError("A model is an alias (sonnet, opus, haiku) or a model id without spaces.")
        out["model"] = model
    if "effort" in changes:
        effort = str(changes["effort"] or "")
        if effort and effort not in policy.EFFORTS:
            raise ValueError(f"Effort is one of {', '.join(policy.EFFORTS)}.")
        out["effort"] = effort
    if "account" in changes:
        account = str(changes["account"] or "auto")
        if account != "auto" and account not in accounts.names():
            raise ValueError(f"There is no Claude account called {account!r}.")
        out["account"] = account
    if "tier" in changes:
        tier = str(changes["tier"] or "")
        if tier and tier not in policy.TIERS:
            raise ValueError(f"The tier is one of {', '.join(policy.TIERS)}.")
        out["tier"] = tier
    if "plan" in changes:
        out["plan"] = bool(changes["plan"])
    if "cwd" in changes:
        out["cwd"] = check_folder(str(changes["cwd"] or ""))
    if "add_dirs" in changes:
        dirs = [check_folder(str(d)) for d in list(changes["add_dirs"] or [])[:MAX_ADD_DIRS] if str(d or "").strip()]
        out["add_dirs"] = list(dict.fromkeys(dirs))
    if out != current:
        SqlStore().append(Event(PREFS, root, out))
    return out


def chat_tier(root: int, autonomy: str) -> str:
    """The tier a chat's own Claude run gets: its chosen tier (or the owner's default), capped by the chat's autonomy."""
    return policy.tier_for(autonomy, prefs(root).get("tier") or settings.claude_tier)


def allowed_tiers(autonomy: str) -> list[str]:
    return [t for t in policy.TIERS if policy.tier_for(autonomy, t) == t]


def chat_account(root: int) -> str:
    """The account the chat's next session uses: its pinned one, or the active one (with failover)."""
    pinned = str(prefs(root).get("account") or "auto")
    return pinned if pinned != "auto" and pinned in accounts.names() else accounts.active()


def sessions(root: int) -> list[dict]:
    """Every Claude session of the chat, oldest first, with what the panel shows about each."""
    history = turns(root)
    current = (session_for(root) or {}).get("session_id")
    seen: dict[str, dict] = {}
    for row in _rows(root, (SESSION,)):
        data = dict(row.data or {})
        sid = str(data.get("session_id") or "")
        if sid and sid not in seen:
            seen[sid] = data
    out = []
    for sid, data in seen.items():
        mine = [t for t in history if t.get("session_id") == sid]
        out.append(
            {
                "session_id": sid,
                "at": data.get("at"),
                "cwd": data.get("cwd"),
                "account": data.get("account") or accounts.DEFAULT,
                "model": data.get("model") or "",
                "fork_from": data.get("fork_from") or "",
                "turns": len(mine),
                "cost_usd": round(sum(float(t.get("cost_usd") or 0) for t in mine), 6),
                "first_prompt": str(mine[0].get("prompt") or "")[:200] if mine else "",
                "current": sid == current,
            }
        )
    return out


def resume_session(root: int, session_id: str, fork: bool = False) -> dict:
    """Make an earlier session current again, or start a fork of it (docs/50 D)."""
    known = {s["session_id"]: s for s in sessions(root)}
    old = known.get(session_id)
    if old is None:
        raise ValueError("No such Claude session in this chat.")
    if not any(t.get("session_id") == session_id for t in turns(root)):
        raise ValueError("That session has no turns yet, so there is nothing to resume.")
    if fork:
        return new_session(root, old["model"], old["cwd"], account=old["account"], fork_from=session_id)
    data = {**{k: old[k] for k in ("session_id", "cwd", "model", "account")}, "at": int(time.time() * 1000)}
    data["seq"] = len(_rows(root, (SESSION,))) + 1
    SqlStore().append(Event(SESSION, root, data))
    return data


def running(root: int) -> dict | None:
    run = _running.get(int(root))
    if not run:
        return None
    return {
        "n": run.n,
        "by": run.by,
        "prompt": run.prompt,
        "session_id": run.session_id,
        "model": run.model,
        "tier": run.tier,
        "at": run.at,
        "pid": run.proc.pid if run.proc else None,
    }


def is_running(root: int) -> bool:
    return int(root) in _running


def status(root: int, autonomy: str, tier: str | None = None) -> dict:
    current = session_for(root)
    history = turns(root)
    model = (
        (current or {}).get("model")
        or next((str(turn.get("model") or "") for turn in reversed(history) if turn.get("model")), "")
        or settings.claude_model
    )
    return {
        "session": current,
        "cwd": (current or {}).get("cwd") or str(workspace.root()),
        "model": model,
        "tier": tier or policy.tier_for(autonomy, settings.claude_tier),
        "running": running(root),
        "turn_count": len(history),
        "total_cost_usd": round(sum(float(turn.get("cost_usd") or 0) for turn in history), 6),
    }


async def stop(root: int) -> bool:
    """Interrupt the run for this root chat (the CLI's own interrupt: the session and its process stay). A lead run,
    which has no live process, is ended. The turn is recorded as stopped by the run itself."""
    run = _running.get(int(root))
    if not run:
        return False
    run.stopped = True
    if await live.interrupt(root):
        return True
    if run.proc:
        await _terminate(run.proc)
        return True
    return False


async def kill(root: int) -> bool:
    """End the chat's Claude process group outright (a hung process); the next message resumes the session."""
    run = _running.get(int(root))
    if run:
        run.stopped = True
    had = live.get(root) is not None
    await live.close(root, kill=True)
    if run and run.proc and run.proc.returncode is None:
        await _terminate(run.proc)
    return had or run is not None


def shutdown() -> None:
    """Unloading the plugin: no Claude process may outlive us. Sync, so the kernel cleanup can call it."""
    for run in list(_running.values()):
        run.stopped = True
        if run.proc and run.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(run.proc.pid, signal.SIGKILL)
    live.kill_all()


def _kill_orphan(pid: int) -> None:
    """A restart cut the turn off but its Claude process (its own session, start_new_session) can live on, unseen and
    still spending. Stop its whole group (Claude and its MCP server), only if that pid is still a Claude process."""
    if pid <= 0:
        return
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            if b"claude" not in fh.read():
                return
        os.killpg(pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        return
    for _ in range(30):
        time.sleep(0.1)
        if not os.path.exists(f"/proc/{pid}"):
            return
    with contextlib.suppress(OSError, ProcessLookupError):
        os.killpg(pid, signal.SIGKILL)


SESSIONS_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "sessions"
FREE_WAIT_S = 10.0


def session_holder(session_id: str, sessions_dir: Path | None = None) -> int | None:
    """The live process that has this Claude session open, if any. Claude Code registers each running session as
    <pid>.json there and refuses a second process on the same session ("Session ID … is already in use")."""
    if not session_id:
        return None
    for path in (sessions_dir or SESSIONS_DIR).glob("*.json"):
        try:
            if json.loads(path.read_text()).get("sessionId") != session_id:
                continue
            pid = int(path.stem)
            with open(f"/proc/{pid}/stat") as fh:
                if fh.read().rsplit(")", 1)[1].split()[0] == "Z":
                    continue  # exited, waiting to be reaped: it holds nothing
            return pid
        except (OSError, ValueError, IndexError):
            continue  # unreadable, or the process is gone
    return None


async def wait_until_free(session_id: str, timeout: float = FREE_WAIT_S, sessions_dir: Path | None = None) -> bool:
    """Resuming right after a restart: the cut-off process may still be dying. Wait for it, briefly."""
    deadline = time.monotonic() + timeout
    while session_holder(session_id, sessions_dir) is not None:
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(0.25)
    return True


def recover() -> None:
    """Startup: a turn left `running` by a restart becomes `interrupted`, once, so the panel never shows a ghost."""
    with Session(db_engine) as s:
        starts = list(
            s.exec(select(AgentEvent).where(AgentEvent.type == RUNNING).order_by(col(AgentEvent.id))).all()
        )
        for start in starts:
            root = start.session_id
            if root in _running:
                continue
            n = (start.data or {}).get("n")
            later = s.exec(
                select(AgentEvent).where(
                    AgentEvent.session_id == root,
                    AgentEvent.type == TURN,
                    AgentEvent.id > start.id,
                )
            ).all()
            if any((row.data or {}).get("n") == n for row in later):
                continue
            pids = s.exec(
                select(AgentEvent).where(AgentEvent.session_id == root, AgentEvent.type == PID, AgentEvent.id > start.id)
            ).all()
            for row in pids:
                if (row.data or {}).get("n") == n:
                    _kill_orphan(int((row.data or {}).get("pid") or 0))
            data = dict(start.data or {})
            SqlStore().append(
                Event(
                    TURN,
                    root,
                    {
                        "n": n,
                        "by": data.get("by", "edith"),
                        "session_id": data.get("session_id", ""),
                        "prompt": data.get("prompt", ""),
                        "result": "",
                        "status": "interrupted",
                        "error": "The backend restarted while this was running.",
                        "duration_ms": 0,
                        "cost_usd": 0.0,
                        "model": data.get("model", ""),
                        "tier": data.get("tier", ""),
                        "tools": [],
                        "files": [],
                        "events": [],
                    },
                )
            )


async def run(
    root: int,
    prompt: str,
    *,
    by: str = "edith",
    autonomy: str = "ask",
    model: str = "",
    fresh: bool = False,
    tier: str | None = None,
    lead_mission: int | None = None,
    cwd: Path | None = None,
    images: list[dict] | None = None,
) -> dict:
    """One Claude turn. Waits for the session's lock; returns the turn record plus `notes` for the caller.

    Lead mode (docs/31 §5, `lead_mission` set): the run gets exactly one MCP server (the sanctuary one for that
    mission), the LEAD_BRIEF instead of CLAUDE_BRIEF, and works in `cwd` — the mission repo's main checkout. Without
    them, the run is what EDITH's claude_ask always did."""
    root = int(root)
    prompt = str(prompt or "")
    notes: list[str] = []
    if len(prompt) > PROMPT_CAP:
        prompt = prompt[:PROMPT_CAP]
        notes.append("prompt truncated")
    tier = tier or (chat_tier(root, autonomy) if lead_mission is None else policy.tier_for(autonomy, settings.claude_tier))
    if tier == policy.REFUSED:
        return {
            "ok": False,
            "status": "refused",
            "error": "Claude Code is not available in a read-only chat.",
            "notes": notes,
        }
    mcp_config_json = (
        policy.lead_mcp_config(int(lead_mission), token=settings.api_token or "") if lead_mission is not None else None
    )
    async with lock(root):
        return await _run_locked(
            root,
            prompt,
            by=by,
            model=model,
            fresh=fresh,
            tier=tier,
            notes=notes,
            cwd=str(cwd) if cwd is not None else None,
            mcp_config_json=mcp_config_json,
            brief=policy.LEAD_BRIEF if lead_mission is not None else "",
            mission=lead_mission,
            images=images,
        )


def launch(root: int, prompt: str, **kwargs) -> asyncio.Task:
    """One turn as a background task: the caller answers 202 at once and progress goes out over SSE.

    The tasks are held here so they are never garbage-collected mid-run; a failure is already in the turn record."""
    task = asyncio.create_task(run(root, prompt, **kwargs))
    _bg.add(task)
    task.add_done_callback(_bg_done)
    return task


_bg: set[asyncio.Task] = set()


def _bg_done(task: asyncio.Task) -> None:
    _bg.discard(task)
    with contextlib.suppress(asyncio.CancelledError, Exception):
        task.exception()


async def _run_locked(
    root: int,
    prompt: str,
    *,
    by: str,
    model: str,
    fresh: bool,
    tier: str,
    notes: list[str],
    cwd: str | None = None,
    mcp_config_json: str | None = None,
    brief: str = "",
    mission: int | None = None,
    images: list[dict] | None = None,
) -> dict:
    # docs/50 B: a chat's own run uses its settings; a lead run (mission) keeps its own cwd and the defaults.
    chosen = prefs(root) if mission is None else dict(PREF_DEFAULTS)
    if not cwd and chosen.get("cwd"):
        try:
            cwd = check_folder(chosen["cwd"])
        except ValueError:
            notes.append(f"the chosen folder {chosen['cwd']} is gone, so Claude works in the Agent workspace")
            cwd = None
    cwd = cwd or str(workspace.root())
    model = model or str(chosen.get("model") or "")
    pinned = mission is None and str(chosen.get("account") or "auto") != "auto"
    options = {
        "effort": str(chosen.get("effort") or ""),
        "plan": bool(chosen.get("plan")),
        "add_dirs": [d for d in chosen.get("add_dirs") or [] if os.path.isdir(d)],
        "images": images,
    }
    brief = brief or policy.CLAUDE_BRIEF
    wanted = bool(fresh)
    first, resume_retried = True, False
    tried: set[str] = set()  # accounts that hit a usage limit during this call (docs/49): each is left at most once
    while True:
        history = turns(root)
        current = None if wanted else session_for(root)
        account = chat_account(root) if mission is None else accounts.active()
        if wanted:
            session = new_session(root, model, cwd, account=account)
            resume = False
            if first:
                notes.append("started a fresh Claude session")
        elif current is None:
            session = new_session(root, model, cwd, account=account)
            resume = False
        elif current.get("cwd") != cwd:
            session = new_session(root, model, cwd, account=account)
            resume = False
            notes.append("workspace changed, started a fresh Claude session")
        elif (current.get("account") or accounts.DEFAULT) != account:
            session = new_session(root, model, cwd, account=account)
            resume = False
            notes.append("Claude account changed, started a fresh Claude session")
        else:
            session = current
            # A session the owner just created with "New session" has no turn yet: give it --session-id, not --resume.
            resume = any(turn.get("session_id") == current.get("session_id") for turn in history)
        n = max((int(turn.get("n") or 0) for turn in history), default=0) + 1
        turn, record = await _run_once(
            root,
            prompt,
            n=n,
            by=by,
            tier=tier,
            session=session,
            resume=resume,
            model=model,
            cwd=cwd,
            mcp_config_json=mcp_config_json,
            brief=brief,
            mission=mission,
            **options,
        )
        first = False
        if resume and not resume_retried and _resume_failed(turn, record):
            resume_retried = True
            notes.append("the earlier Claude session could not be resumed, so a fresh one was started")
            wanted = True
            continue
        _finish(root, turn)
        hit = accounts.limit_text(f"{turn.get('error') or ''}\n{turn.get('result') or ''}") if turn["status"] != "ok" else ""
        if hit:  # docs/49: a usage limit moves Claude to the next free account and the same prompt runs there once
            account = str(session.get("account") or accounts.DEFAULT)
            tried.add(account)
            if pinned:  # the owner chose this account for the chat: record the limit, never move the chat off it
                accounts.note_limit(account, hit)
                notes.append(f"Claude account {account} (chosen for this chat) hit its limit ({hit})")
                return {**turn, "notes": notes, "ok": False}
            if switched := await accounts.failover(account, hit, exclude=tried):
                notes.append(f"Claude account {account} hit its limit ({hit}); switched to {switched}, fresh session")
                wanted = True
                continue
            notes.append(f"Claude account {account} hit its limit ({hit}); no other logged-in Claude account is free")
        return {**turn, "notes": notes, "ok": turn["status"] == "ok"}


def _resume_failed(turn: dict, record: dict) -> bool:
    if turn.get("status") != "error":
        return False
    if not record.get("ended"):
        return True
    text = f"{turn.get('error', '')}".lower()
    return "no conversation found" in text or ("session" in text and "not found" in text) or "could not find session" in text


async def _run_once(
    root: int,
    prompt: str,
    *,
    n: int,
    by: str,
    tier: str,
    session: dict,
    resume: bool,
    model: str,
    cwd: str | None = None,
    mcp_config_json: str | None = None,
    brief: str = "",
    mission: int | None = None,
    effort: str = "",
    plan: bool = False,
    add_dirs: list[str] | None = None,
    images: list[dict] | None = None,
) -> tuple[dict, dict]:
    session_id = str(session.get("session_id") or "")
    account = str(session.get("account") or accounts.DEFAULT)
    cwd = cwd or str(workspace.root())
    at = int(time.time() * 1000)
    limit_s = policy.LEAD_TIMEOUT_S if mission is not None else settings.claude_timeout_s  # a lead runs its whole mission
    resolved_model = model or settings.claude_model
    run = Running(
        root=root,
        n=n,
        by=by,
        prompt=prompt,
        session_id=session_id,
        model=resolved_model,
        tier=tier,
        at=at,
    )
    _running[root] = run
    SqlStore().append(
        Event(
            RUNNING,
            root,
            {
                "n": n,
                "by": by,
                "prompt": prompt,
                "session_id": session_id,
                "model": resolved_model,
                "tier": tier,
                "at": at,
            },
        )
    )
    live_bus.publish(
        {
            "type": "claude",
            "session_id": root,
            "phase": "start",
            "n": n,
            "by": by,
            "prompt": _cap(prompt, settings.claude_event_text_cap),
            "model": resolved_model,
            "tier": tier,
            "at": at,
        }
    )

    record = stream.Reducer(cap=settings.claude_event_text_cap, cwd=cwd)
    started = time.monotonic()
    timed_out = False
    stderr_tail = b""
    pending = {"text": [], "thinking": []}
    publish_lock = asyncio.Lock()

    def publish_live(event: dict) -> None:
        live_bus.publish({"type": "claude", "session_id": root, **event})

    async def flush() -> None:
        async with publish_lock:
            for kind in ("text", "thinking"):
                if not pending[kind]:
                    continue
                piece = "".join(pending[kind])
                pending[kind].clear()
                publish_live({"phase": kind, "text": _cap(piece, settings.claude_event_text_cap)})

    async def flusher() -> None:
        tick = max(float(settings.claude_live_tick_s or 0), 0.02)
        while True:
            await asyncio.sleep(tick)
            await flush()

    proc: asyncio.subprocess.Process | None = None
    reader: asyncio.Task | None = None
    errreader: asyncio.Task | None = None
    ticker: asyncio.Task | None = None
    try:
        if not os.path.isfile(settings.claude_bin):
            return _turn(
                n,
                by,
                session_id,
                prompt,
                model=resolved_model,
                tier=tier,
                status="error",
                error=f"Claude Code is not installed at {settings.claude_bin}.",
                started=started,
            ), record.record()
        if mission is None:  # docs/50 A: the chat's live process; a lead run stays one process per turn
            ticker = asyncio.create_task(flusher())
            return await _live_turn(
                run,
                record,
                started,
                flush=flush,
                pending=pending,
                publish_live=publish_live,
                root=root,
                prompt=prompt,
                n=n,
                by=by,
                tier=tier,
                session=session,
                resume=resume,
                model=resolved_model,
                cwd=cwd,
                brief=brief,
                account=account,
                limit_s=limit_s,
                effort=effort,
                plan=plan,
                add_dirs=add_dirs,
                images=images,
            )
        argv = [
            settings.claude_bin,
            *policy.build_argv(
                prompt,
                tier,
                session_id=session_id,
                resume=resume,
                model=resolved_model,
                max_budget_usd=settings.claude_max_budget_usd,
                allowed_bash=settings.claude_allowed_bash,
                brief=brief,
                mcp_config_json=mcp_config_json,
            ),
        ]
        if resume:
            await wait_until_free(session_id, sessions_dir=accounts.sessions_dir(account))  # a turn the restart cut off may still be exiting; Claude refuses two at once
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=policy.build_env(
                    lead_api_key=settings.orchestra_lead_api_key if mission is not None else "",
                    account_env=accounts.env_for(account),
                ),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
                limit=8 * 1024 * 1024,
            )
            SqlStore().append(Event(PID, root, {"n": n, "pid": proc.pid}))
        except OSError as exc:
            return _turn(
                n,
                by,
                session_id,
                prompt,
                model=resolved_model,
                tier=tier,
                status="error",
                error=f"Could not start Claude Code at {settings.claude_bin}: {exc}",
                started=started,
            ), record.record()
        run.proc = proc

        async def read_stdout() -> None:
            assert proc.stdout is not None
            try:
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    for event in record.feed(line.decode(errors="replace")):
                        if event["phase"] in pending:
                            pending[event["phase"]].append(event["text"])
                        else:
                            await flush()
                            if event["phase"] == "subagent" and mission:  # the node names its mission (§8.3)
                                event = {**event, "mission": int(mission)}
                            publish_live(event)
            except (OSError, ValueError):
                return
            finally:
                await flush()

        async def read_stderr() -> None:
            nonlocal stderr_tail
            assert proc.stderr is not None
            try:
                while chunk := await proc.stderr.read(4096):
                    stderr_tail = (stderr_tail + chunk)[-ERROR_TAIL:]
            except (OSError, ValueError):
                return

        reader = asyncio.create_task(read_stdout())
        errreader = asyncio.create_task(read_stderr())
        ticker = asyncio.create_task(flusher())
        try:
            await asyncio.wait_for(proc.wait(), timeout=limit_s)
        except TimeoutError:
            timed_out = True
            await _terminate(proc)
        except asyncio.CancelledError:
            run.stopped = True
            await _terminate(proc)
            await _drain(reader, errreader)
            turn, rec = _completed(
                run,
                record,
                proc,
                stderr_tail,
                started,
                timed_out=False,
                prompt=prompt,
                n=n,
                by=by,
                session_id=session_id,
                model=resolved_model,
                tier=tier,
            )
            _finish(root, turn)
            raise
        await _drain(reader, errreader)
    finally:
        if ticker:
            ticker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await ticker
        if proc and proc.returncode is None:
            await _terminate(proc)
        _running.pop(root, None)
        await flush()

    turn, rec = _completed(
        run,
        record,
        proc,
        stderr_tail,
        started,
        timed_out=timed_out,
        limit_s=limit_s,
        prompt=prompt,
        n=n,
        by=by,
        session_id=session_id,
        model=resolved_model,
        tier=tier,
    )
    return turn, rec


async def _live_turn(
    run: Running,
    record: stream.Reducer,
    started: float,
    *,
    flush,
    pending: dict,
    publish_live,
    root: int,
    prompt: str,
    n: int,
    by: str,
    tier: str,
    session: dict,
    resume: bool,
    model: str,
    cwd: str,
    brief: str,
    account: str,
    limit_s: int,
    effort: str,
    plan: bool,
    add_dirs: list[str] | None,
    images: list[dict] | None,
) -> tuple[dict, dict]:
    """One turn on the chat's live Claude process (live.turn), recorded exactly like a one-shot turn."""
    session_id = str(session.get("session_id") or "")
    fork_from = "" if resume else str(session.get("fork_from") or "")
    argv = [
        settings.claude_bin,
        *policy.build_argv(
            "",
            tier,
            session_id=session_id,
            resume=resume,
            model=model,
            max_budget_usd=settings.claude_max_budget_usd,
            allowed_bash=settings.claude_allowed_bash,
            brief=brief,
            stream_input=True,
            effort=effort,
            plan=plan,
            add_dirs=add_dirs,
            fork_from=fork_from,
        ),
    ]
    # Everything the CLI reads only at start: a change ends the process after this turn and the next one resumes.
    key = (account, cwd, tier, model, effort, plan, tuple(add_dirs or ()), brief)
    if (resume or fork_from) and live.get(root) is None:
        await wait_until_free(fork_from or session_id, sessions_dir=accounts.sessions_dir(account))

    async def on_line(line: str) -> None:
        for event in record.feed(line):
            if event["phase"] in pending:
                pending[event["phase"]].append(event["text"])
            else:
                await flush()
                publish_live(event)

    def on_start(proc: asyncio.subprocess.Process) -> None:
        run.proc = proc
        SqlStore().append(Event(PID, root, {"n": n, "pid": proc.pid}))

    fields = {"prompt": prompt, "n": n, "by": by, "session_id": session_id, "model": model, "tier": tier}
    try:
        out = await live.turn(
            root,
            key=key,
            argv=argv,
            cwd=cwd,
            env=policy.build_env(account_env=accounts.env_for(account)),
            session_id=session_id,
            payload=live.message(prompt, images),
            on_line=on_line,
            on_start=on_start,
            limit_s=limit_s,
        )
    except OSError as exc:
        return _turn(
            n, by, session_id, prompt, model=model, tier=tier, status="error",
            error=f"Could not start Claude Code at {settings.claude_bin}: {exc}", started=started,
        ), record.record()
    except asyncio.CancelledError:
        run.stopped = True
        await flush()
        turn, _ = _completed(run, record, SimpleNamespace(returncode=-9), b"", started, timed_out=False, **fields)
        _finish(root, turn)
        raise
    await flush()
    if out.interrupted and not out.timed_out:
        run.stopped = True
    proc = SimpleNamespace(returncode=out.returncode)
    turn, rec = _completed(
        run, record, proc, out.stderr_tail, started, timed_out=out.timed_out, limit_s=limit_s, **fields
    )
    turn["cost_usd"] = rec["cost_usd"] = round(float(out.cost), 6)  # a live process reports its running total
    if images:
        turn["images"] = len(images)
    budget = float(settings.claude_max_budget_usd or 0)
    if budget > 0 and out.total >= budget / 2:  # --max-budget-usd counts the whole process: start a fresh one
        await live.close(root)
    return turn, rec


def _completed(
    run: Running,
    record: stream.Reducer,
    proc: asyncio.subprocess.Process,
    stderr_tail: bytes,
    started: float,
    *,
    timed_out: bool,
    limit_s: int = 0,
    prompt: str,
    n: int,
    by: str,
    session_id: str,
    model: str,
    tier: str,
) -> tuple[dict, dict]:
    rec = record.record()
    elapsed_ms = int((time.monotonic() - started) * 1000)
    duration_ms = rec["duration_ms"] or elapsed_ms
    error = ""
    if timed_out:
        status = "timeout"
        error = f"Timed out after {limit_s}s and was stopped."
    elif run.stopped:
        status = "stopped"
        error = "Stopped."
    elif proc.returncode not in (0, None):
        status = "error"
        error = _error_text(rec, stderr_tail, proc.returncode)
    elif rec["is_error"] or not rec["ended"]:
        status = "error"
        error = rec["result"] or "Claude Code ended without a result."
    elif rec["subtype"] not in ("success", ""):
        status = "error"
        error = rec["result"] or f"Claude Code ended with {rec['subtype']}."
    else:
        status = "ok"
    result = rec["result"] or rec["text"]
    if status == "error" and error and result and error not in result:
        result = f"{result}\n\n{error}"
    turn = _turn(
        n,
        by,
        session_id,
        prompt,
        model=rec["model"] or model,
        tier=tier,
        status=status,
        error=error,
        started=started,
        result=result,
    )
    turn.update(
        duration_ms=duration_ms,
        cost_usd=rec["cost_usd"],
        tools=rec["tools"],
        files=rec["files"],
        events=rec["events"],
    )
    return turn, rec


def _turn(
    n: int,
    by: str,
    session_id: str,
    prompt: str,
    *,
    model: str,
    tier: str,
    status: str,
    error: str = "",
    started: float | None = None,
    result: str = "",
) -> dict:
    return {
        "n": n,
        "by": by,
        "session_id": session_id,
        "prompt": _cap(prompt, PROMPT_CAP),
        "result": _cap(result, RESULT_CAP),
        "status": status,
        "error": error,
        "duration_ms": int((time.monotonic() - (started or time.monotonic())) * 1000),
        "cost_usd": 0.0,
        "model": model,
        "tier": tier,
        "tools": [],
        "files": [],
        "events": [],
    }


def _error_text(rec: dict, stderr_tail: bytes, code: int) -> str:
    if rec["result"]:
        return rec["result"]
    tail = stderr_tail.decode(errors="replace").strip()
    if tail:
        return tail[-2000:]
    return f"Claude Code exited with code {code}."


def _finish(root: int, turn: dict) -> None:
    """Store one finished turn and tell the panel, so live state and replay agree."""
    SqlStore().append(Event(TURN, root, turn))
    live_bus.publish(
        {
            "type": "claude",
            "session_id": root,
            "phase": "end",
            "n": turn["n"],
            "status": turn["status"],
            "result": _cap(str(turn.get("result") or ""), settings.claude_event_text_cap),
            "cost_usd": turn["cost_usd"],
            "duration_ms": turn["duration_ms"],
            "tools": turn["tools"],
            "files": turn["files"],
        }
    )
    _running.pop(root, None)


async def _terminate(proc: asyncio.subprocess.Process) -> None:
    """SIGTERM the whole group, five seconds of grace, then SIGKILL. Safe to call twice."""
    if proc.returncode is not None:
        return
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        await asyncio.wait_for(proc.wait(), STOP_GRACE_S)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError):
            await proc.wait()
    except ProcessLookupError:
        return


async def _drain(*tasks: asyncio.Task | None) -> None:
    """Let the pipe readers finish after the process is gone."""
    for task in tasks:
        if task is None:
            continue
        try:
            await asyncio.wait_for(task, 5)
        except (TimeoutError, asyncio.CancelledError):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def _cap(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit]
