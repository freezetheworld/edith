"""A budget is a runway, not a wall: warn the model in time, extend real progress, end with a handoff instead of an error.

The core only reports step.start, step.end and budget.limit; every decision about them lives here.
"""

import json
import re
import time
from collections import deque
from dataclasses import dataclass, field

from app.core import Continue, Deny, Event
from app.foundation.config import settings

SOFT_STEPS = 0.75
SOFT_TIME = 0.8
EXTENSIONS = 3
FREE_ROUNDS = 8  # bookkeeping is free, but a model that only plans must still end
RECENT_CALLS = 6
BOOKKEEPING = frozenset({"use", "plan_set", "goal_complete", "goal_blocked"})
# Looking back, however fresh its arguments: buying a receipt back or re-reading a file revisits old ground.
# A run whose whole recent window is these earns no extension, unique arguments included (docs/14: sessions 348 and 385).
REPEAT_READS = frozenset({"tool_result", "vault_read", "code_list", "code_read", "code_search", "code_diff", "session_search"})
# The same looking-around through a shell: browsing and reading with ls/cat/find/grep is still a re-read, even though
# the tool name is code_run or shell_run (docs/14: a coding agent burned 66 of them without one code_search).
SHELL_READS = frozenset({"ls", "cat", "head", "tail", "find", "grep", "rg", "sed", "awk", "wc", "pwd", "tree", "stat", "cd", "pushd", "popd"})
SHELL_GIT_READS = frozenset({"status", "log", "diff", "show", "branch", "remote", "config"})
HANDOFF = (
    "Your step or time budget is used up and no more tools are available. Write the handoff for whoever continues this "
    "work, in exactly these four lines and nothing else:\n"
    "DONE: what is finished.\n"
    "FILES: the files changed and their current state.\n"
    "NEXT: the one next action, naming the exact file and edit.\n"
    "BLOCKED: what only the owner can provide, or none.\n"
    "Report only what actually happened. Do not use tools."
)
# A browser turn that runs out answers the owner instead (docs/42 E): chat 98 had five checked listings and ended in a
# DONE/FILES/NEXT/BLOCKED note whose NEXT line was "deliver the table to the owner". The collected items go with it.
ANSWER = (
    "Your step budget is used up and no more tools are available. Answer the owner now, in your normal voice: give what "
    "you found (use the collected items below: a short table or list with links when there are several), say plainly "
    "what is not finished or not checked, and offer to continue. Report only what actually happened. Do not use tools."
)
BROWSER_READS = frozenset(
    {"browser_read", "browser_scroll", "browser_open", "browser_tab_new", "browser_tab_switch", "browser_tabs", "browser_wait", "browser_screenshot"}
)
BROWSER_ACTS = frozenset({"browser_click", "browser_type", "browser_press", "browser_download"})
BROWSER_FREE = frozenset({"browser_items", "browser_note"})  # her own notes: never a look, never progress


@dataclass
class _Run:
    used: int = 0
    limit: int = 0
    base: int = 0
    extensions: int = 0
    free: int = 0
    warned_limit: int = 0
    warned_time: bool = False
    recent: deque = field(default_factory=lambda: deque(maxlen=RECENT_CALLS))
    looks: int = 0  # information-only calls since the last successful change
    browser: bool = False  # this turn used the browser: it ends with an answer, not a handoff
    browser_looks: int = 0  # browser steps in a row that brought nothing new (docs/42 step 4)
    browser_noted: bool = False
    opens: dict = field(default_factory=dict)  # page key -> opens this turn
    reopen_note: str = ""
    notes: dict[str, str] = field(
        default_factory=dict
    )  # tool_call_id -> note, re-applied so the sent prefix never changes


_runs: dict[int, _Run] = {}
_deadlines: dict[int, tuple[float, float]] = {}
_token_limits: dict[int, int] = {}
_tokens_used = None  # how many tokens a chat has spent: set by install, so this module needs no database


def _now() -> float:
    return time.monotonic()


def set_deadline(session: int, seconds: float) -> None:
    """Tell the model when time is running out. Enforcing the limit stays with whoever started the run."""
    start = _now()
    _deadlines[session] = (start, start + seconds)


def set_token_limit(session: int, tokens: int) -> None:
    _token_limits[session] = tokens


def forget(session: int) -> None:
    """A run cut off from outside never reaches turn.end."""
    _deadlines.pop(session, None)
    _token_limits.pop(session, None)
    _runs.pop(session, None)


def _segment_is_read(segment: str) -> bool:
    """One shell segment (split on &&, ||, ; or |) that only reads. Anything mutating makes the whole call real work."""
    if any(token in segment for token in (" -delete", " -i ", " -exec", ">", ">>")):
        return False
    parts = segment.strip().split()
    if not parts:
        return True
    head = parts[0].rsplit("/", 1)[-1]
    if head in SHELL_READS:
        return True
    return head == "git" and len(parts) > 1 and parts[1] in SHELL_GIT_READS


def _is_look(name: str, args: dict) -> bool:
    """True when a call only gathers information: the tools and shell commands a model uses to read instead of act."""
    if name in REPEAT_READS:
        return True
    if name in ("code_run", "shell_run"):
        command = str(args.get("command") or "")
        segments = [s for s in re.split(r"&&|\|\||[;|]", command) if s.strip()]
        return bool(segments) and all(_segment_is_read(s) for s in segments)
    return False


CODE_ACTIONS = frozenset({"code_patch", "code_write", "code_undo", "self_edit_apply"})  # a successful one resets the read fuse
# Any successful mutation is progress, not just a code edit. A research turn that writes its findings with
# vault_write or remembers a fact has done real work; otherwise the fuse would punish it for acting.
MUTATING = CODE_ACTIONS | frozenset({"vault_write", "remember", "forget"})


def _is_code_look(name: str, args: dict) -> bool:
    """Reading code, not reading a note or a web page: the fuse scopes to code work so research stays open.

    `tool_result` is deliberately not here. Buying back a stored receipt is recovery, not exploration, and after a
    compaction it is the only way to recover a result the summary dropped. Counting it turned the fuse into a trap.
    """
    if name in ("code_list", "code_read", "code_search", "code_diff"):
        return True
    return name in ("code_run", "shell_run") and _is_look(name, args)


def _look(key: tuple[str, str]) -> bool:
    name, raw = key
    try:
        args = json.loads(raw)
    except (TypeError, ValueError):
        args = {}
    return _is_look(name, args if isinstance(args, dict) else {})


def _progressing(run: _Run) -> bool:
    """Recent calls mostly worked, none of them repeats, and at least one did new work: a window that is only
    re-reads — buying results back, re-reading files, browsing with ls/cat — is a loop whatever its arguments say."""
    calls = list(run.recent)
    if not calls or sum(ok for _, ok in calls) * 3 < len(calls) * 2:
        return False
    if len({key for key, _ in calls}) != len(calls):
        return False
    return any(not _look(key) for key, _ in calls)


def _on_tool_call(e: Event) -> Deny | None:
    """The read fuse. The prompt asks a coding agent to stop exploring after a handful; a weak model ignores that,
    so after `agent_look_limit` looks since the last change, read-only code tools are refused until it patches,
    writes, tests or answers. The limit is a high fuse (40 by default), not a reading ration: a normal review should
    never reach it. Receipts (`tool_result`) and mutations are handled elsewhere and never trip it."""
    name = str(e.data.get("name") or "")
    if name in BOOKKEEPING:
        return None
    if name in BROWSER_READS:
        run = _runs.setdefault(e.session, _Run())
        limit = settings.browser_look_limit
        if limit and run.browser_looks >= limit:
            return Deny(
                f"Your last {run.browser_looks} browser steps found nothing new (no new text, no new items, no action). "
                "Reading the browser is blocked for this turn. Call browser_items for what you collected and answer the "
                "owner now: what you found, what is unfinished. Clicking and typing still work if a form is half done.",
                "Blocked (browser loop)",
            )
    args = e.data.get("args") or {}
    if not _is_code_look(name, args if isinstance(args, dict) else {}):
        return None
    run = _runs.setdefault(e.session, _Run())
    run.looks += 1
    limit = settings.agent_look_limit
    if limit and run.looks > limit:
        return Deny(
            f"You have read {run.looks} code files or search results since your last change. Reading is now blocked "
            "for this turn: call code_patch, code_write or vault_write with the best result you can, or answer with "
            "what you have. Receipts (tool_result) stay available. Do not search or read another file.",
            "Blocked (read limit)",
        )
    return None


def _on_tool_result(e: Event) -> None:
    """A successful mutation (or a real check) resets the read fuse. A receipt re-fetch, a web page, or a note
    read does not count as exploration in the first place, so it can never prolong the turn by itself."""
    name = str(e.data.get("name") or "")
    if name.startswith("browser_") and name not in BROWSER_FREE:
        _browser_step(_runs.setdefault(e.session, _Run()), name, e.data)
    if not e.data.get("ok"):
        return
    args = e.data.get("args") or {}
    if name in MUTATING or (name in ("code_run", "shell_run") and not _is_code_look(name, args if isinstance(args, dict) else {})):
        _runs.setdefault(e.session, _Run()).looks = 0


def _browser_step(run: _Run, name: str, data: dict) -> None:
    """Progress on the browser is something new: a new page-text line or item (the tool's `fresh` count) or an action
    that worked. Scrolling, opening and waiting over ground already covered is a look, whatever the arguments."""
    run.browser = True
    args = data.get("args") or {}
    acted = bool(data.get("ok")) and (
        name in BROWSER_ACTS
        or (
            name == "browser_act"
            and any(str((s or {}).get("do", "")) in ("click", "type", "press") for s in args.get("steps") or [])
        )
    )
    if acted or int(data.get("fresh") or 0) > 0:
        run.browser_looks, run.browser_noted = 0, False
    else:
        run.browser_looks += 1
    if name == "browser_open" and args.get("url"):
        from app.features.browser.items import page_key

        key = page_key(str(args["url"]))
        run.opens[key] = run.opens.get(key, 0) + 1
        if run.opens[key] == settings.browser_reopen_note:
            run.reopen_note = (
                f"[You have opened {key} {run.opens[key]} times this turn (sorting and tracking ignored). Its items are "
                "already collected: scroll it once to the end, or answer from browser_items.]"
            )


def _on_step_start(e: Event) -> None:
    run = _runs.setdefault(e.session, _Run())
    run.used, run.limit = e.data["used"], e.data["limit"]
    run.base = run.base or run.limit
    note = _warnings(run, e.session)
    if note:
        e.data["note"] = note


def _on_step_end(e: Event) -> Event:
    run = _runs.setdefault(e.session, _Run())
    calls = e.data["calls"]
    for c in calls:
        if c["name"] not in BOOKKEEPING:
            run.recent.append(((c["name"], json.dumps(c["args"], sort_keys=True, default=str)), c["ok"]))
    if calls and all(c["name"] in BOOKKEEPING for c in calls) and run.free < FREE_ROUNDS:
        run.free += 1
        e.data["free"] = True
    ceiling = _token_limits.get(e.session)
    if ceiling and _tokens_used and _tokens_used(e.session) >= ceiling:
        e.data["stop_budget"] = True
    return e


def _on_limit(e: Event) -> Event | Continue:
    run = _runs.setdefault(e.session, _Run())
    e.data["handoff"] = _answer(e.session) if run.browser else HANDOFF
    if not e.data.get("hard") and run.extensions < EXTENSIONS and _progressing(run):
        run.extensions += 1
        extra = max(1, (run.base or e.data["limit"]) // 2)
        return Continue(f"Still making progress: budget extended to {e.data['limit'] + extra} steps.", {"extra": extra})
    return e


def _answer(session: int) -> str:
    """The answer instruction, with the collected items in an untrusted envelope: their text was written by websites."""
    try:
        from app.features.browser import items
        from app.features.safety import injection

        found = items.listing(session)
        if not found:
            return ANSWER
        shown = found[-80:]
        body = "\n".join(it.line() for it in shown)
        head = f"Collected items ({len(found)}{', the last 80' if len(found) > 80 else ''}):"
        return ANSWER + "\n\n" + head + "\n" + injection.envelope("browser_items", body, injection.scan(body))
    except Exception:  # noqa: BLE001 — the browser or safety feature is not installed here: the plain instruction
        return ANSWER


def _warnings(run: _Run, session: int) -> str:
    # One fuse for exploring (the look limit in _on_tool_call), not a nudge on top of it: a batch of six parallel
    # reads is good work, and a second "stop exploring" voice contradicted the prompt (review docs/18 §6).
    notes = []
    if run.used and run.warned_limit != run.limit and run.used >= int(run.limit * SOFT_STEPS):
        run.warned_limit = run.limit
        notes.append(
            f"[Budget: {run.used} of {run.limit} steps used, {run.limit - run.used} left. "
            + (
                "Start writing the answer now: collect only what is still missing, then answer from browser_items.]"
                if run.browser
                else "Save what you have found and move toward the deliverable.]"
            )
        )
    if run.browser and settings.browser_look_note and run.browser_looks >= settings.browser_look_note and not run.browser_noted:
        run.browser_noted = True
        notes.append(
            f"[Your last {run.browser_looks} browser steps found nothing new. Answer from what you have (browser_items), "
            "or say what is missing. Re-reading the same pages will not add anything.]"
        )
    if run.reopen_note:
        notes.append(run.reopen_note)
        run.reopen_note = ""
    window = _deadlines.get(session)
    if window and run.used and not run.warned_time and _now() >= window[0] + (window[1] - window[0]) * SOFT_TIME:
        run.warned_time = True
        notes.append(
            f"[Time: about {max(int(window[1] - _now()), 0)} s left. Stop discovering and write up what you have.]"
        )
    return "\n".join(notes)


def _reset(e: Event) -> None:
    _runs.pop(e.session, None)


def install(scope, tokens_used=None) -> None:
    global _tokens_used
    _tokens_used = tokens_used
    scope.on("step.start", _on_step_start)
    scope.on("step.end", _on_step_end, phase="rewrite")
    scope.on("budget.limit", _on_limit, phase="rewrite")
    scope.on("tool.call", _on_tool_call, phase="policy")
    scope.on("tool.result", _on_tool_result)
    scope.on("turn.start", _reset)  # also clears what a crashed run left behind
    scope.on("turn.end", _reset)


def setup(scope) -> None:
    """The budget plugin, reading token use from the host."""
    install(scope, scope.service("tokens_used"))
