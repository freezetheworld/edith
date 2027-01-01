"""A search, page fetch or command already done this turn is not run again: the model is pointed at the result it has.

Commands (code_run, shell_run) count as repeats only while nothing has changed the files: after an edit, running the same
tests again is checking the change, not a loop. Chat 16 ran `git show HEAD` six times in a row.

Cycles are caught too: a different command in between may have written files, so it lets one re-run through, but the
same command a third time since the last real edit is refused whatever ran in between. Chat 66 alternated two
`python3 -c` probes 60 times (A B A B), which the in-a-row check never saw.
"""

import json
import re

from app.core import Deny, Event
from app.features.tokens.receipts import FETCH_TOOL

REPEATABLE_AT_NO_COST = frozenset({"web_search", "web_fetch"})
COMMANDS = frozenset({"code_run", "shell_run"})  # the same command twice with no edit between gives the same answer
# Commands whose answer changes with time, not with the files: waiting for a server, polling a process, the network.
VOLATILE = re.compile(r"\b(sleep|curl|wget|ping|ps|top|tail|journalctl|systemctl|docker|kubectl|watch|date|uptime|nvidia-smi|fetch|pull|ssh|adb)\b")
EDITS = frozenset({"code_patch", "code_write", "code_undo", "self_edit_apply", "vault_write", "py_run", "proc_start"})


def _command(data: dict) -> str:
    args = data.get("args") or {}
    return str(args.get("command") or args.get("cmd") or "")


LOOP_AFTER = 3  # refused repeat commands in one turn: the model is stuck, end the turn with a handoff
CYCLE_AT = 3  # the same command this many times since the last real edit is a cycle, whatever ran in between
SHOWN = 6000  # characters of the earlier output given back with a repeat


def install(scope) -> None:
    seen: dict[int, dict[tuple[str, str], str]] = {}
    outputs: dict[int, dict[str, str]] = {}  # result id -> its text, for commands: a repeat gets the answer back
    runs: dict[int, dict[tuple[str, str], int]] = {}  # command -> times run since the last real edit
    last: dict[int, dict[tuple[str, str], str]] = {}  # command -> its latest result id
    refused: dict[int, int] = {}  # repeat commands refused this turn
    stuck: set[int] = set()

    def key(data: dict) -> tuple[str, str]:
        return data["name"], json.dumps(data.get("args") or {}, sort_keys=True, default=str)

    def on_call(e: Event) -> Deny | None:
        name = e.data["name"]
        if name in COMMANDS and VOLATILE.search(_command(e.data)):
            return None
        first = seen.get(e.session, {}).get(key(e.data)) if name in REPEATABLE_AT_NO_COST | COMMANDS else None
        if first is None and name in COMMANDS and runs.get(e.session, {}).get(key(e.data), 0) >= CYCLE_AT - 1:
            first = last[e.session][key(e.data)]  # a cycle: answered with its latest output
        if first is None:
            return None
        if name in COMMANDS:
            # Give the answer back with the refusal: a model that lost track of it gets unstuck instead of retrying. The
            # third refusal in a turn ends it (chat 31 sent one command 17 times with thinking off; chat 66 cycled two).
            refused[e.session] = refused.get(e.session, 0) + 1
            if refused[e.session] >= LOOP_AFTER:
                stuck.add(e.session)
                return Deny(
                    "You have sent this same command several times and nothing changed. Stop repeating it: say what you "
                    "found so far and what is blocking you.",
                    "Stopped a repeat loop",
                )
            earlier = outputs.get(e.session, {}).get(first, "")
            shown = earlier if len(earlier) <= SHOWN else earlier[:SHOWN] + f"\n… (rest: {FETCH_TOOL}(\"{first}\"))"
            return Deny(
                "Not run again: you ran exactly this command and nothing has changed since. Its output was:\n"
                f"{shown}\n\nUse this, or change something before running it again.",
                "Same command again",
            )
        return Deny(
            f'Already done this turn with the same arguments. Read it with {FETCH_TOOL}("{first}") instead of repeating it.',
            "Already done",
        )

    def on_result(e: Event) -> None:
        name = e.data["name"]
        if (name in EDITS and e.data.get("ok")) or (name in COMMANDS and key(e.data) not in seen.get(e.session, {})):
            # Files may have changed (an edit, or a different command that could write): commands may answer differently.
            for k in [k for k in seen.get(e.session, {}) if k[0] in COMMANDS]:
                seen[e.session].pop(k, None)
        if name in EDITS and e.data.get("ok"):
            runs.pop(e.session, None)  # a real edit: every command may answer differently now
        if name in REPEATABLE_AT_NO_COST and e.data.get("ok"):
            seen.setdefault(e.session, {}).setdefault(key(e.data), e.data["id"])
        if name in COMMANDS and e.data.get("status") in ("ok", "error"):  # a failed run is an answer too (tests failing)
            seen.setdefault(e.session, {}).setdefault(key(e.data), e.data["id"])
            outputs.setdefault(e.session, {})[e.data["id"]] = str(e.data.get("text") or "")
            k = key(e.data)
            runs.setdefault(e.session, {})[k] = runs.get(e.session, {}).get(k, 0) + 1
            last.setdefault(e.session, {})[k] = e.data["id"]

    def end_if_stuck(e: Event) -> Event | None:
        if e.session in stuck:
            stuck.discard(e.session)
            e.data["stop_budget"] = True  # the loop writes a handoff instead of another round
            return e
        return None

    def forget(e: Event) -> None:
        seen.pop(e.session, None)
        outputs.pop(e.session, None)
        runs.pop(e.session, None)
        last.pop(e.session, None)
        refused.pop(e.session, None)
        stuck.discard(e.session)

    scope.on("tool.call", on_call, phase="rewrite")
    scope.on("tool.result", on_result)
    scope.on("step.end", end_if_stuck, phase="rewrite")
    scope.on("turn.start", forget)  # a page may change between turns
    scope.on("turn.end", forget)
