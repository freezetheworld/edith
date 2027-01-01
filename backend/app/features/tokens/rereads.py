"""Re-reads are model calls with full arguments: capped per turn, with a denial that says what to do instead.

Receipts make old results short on purpose, so a model keeps its context small by buying a big one back — but one that
buys the same result again and again, or re-reads the same file in ever-different ranges, burns steps and context on
nothing new (session 348: 225 fetches; session 385: 113 reads of two files). Two fetches of one result and five reads
of one path cover honest work; a third and a sixth are refused with advice.
"""

import os

from app.core import Deny, Event
from app.foundation.config import settings

FETCH_TOOL = "tool_result"
PATH_TOOLS = ("code_read", "vault_read")
# After one of these succeeds the files are new: reading them again is checking the change, not a loop.
MUTATIONS = frozenset({"code_patch", "code_write", "code_undo", "self_edit_apply", "vault_write", "code_run", "shell_run"})


def _path_key(name: str, path: str) -> str:
    """`a.py`, `./a.py` and the absolute path are one file."""
    if name == "code_read":
        try:
            from app.features.code import codekit

            return str(codekit.guard(path))
        except Exception:  # noqa: BLE001 — the tool itself reports a bad path
            pass
    return os.path.normpath(path.strip())


def install(scope) -> None:
    fetches: dict[int, dict[str, int]] = {}
    totals: dict[int, int] = {}
    reads: dict[int, dict[str, int]] = {}

    def on_call(e: Event) -> Deny | None:
        name, args = e.data["name"], e.data.get("args") or {}
        if name == FETCH_TOOL:
            rid = str(args.get("id") or "")
            totals[e.session] = totals.get(e.session, 0) + 1
            if totals[e.session] > settings.reread_fetch_total:
                return Deny(
                    f"You have bought back {totals[e.session]} results this turn. Stop re-reading and answer from "
                    "what you have; if a fact is missing, read the file again or search for it.",
                    "Re-read cap",
                )
            done = fetches.setdefault(e.session, {})
            done[rid] = done.get(rid, 0) + 1
            if done[rid] > settings.reread_fetch_max:
                return Deny(
                    f"You have read {rid} {done[rid]} times this turn; it has not changed. "
                    "Summarise it once and move on.",
                    "Re-read cap",
                )
        if name in PATH_TOOLS:
            raw = [str(args.get("path") or ""), *[str(x) for x in args.get("paths") or []]]  # code_read reads several
            done = reads.setdefault(e.session, {})
            for path in dict.fromkeys(_path_key(name, r) for r in raw if r.strip()):
                done[path] = done.get(path, 0) + 1
                if done[path] > settings.reread_path_max:
                    return Deny(
                        f"You have read {path} {done[path]} times this turn. Re-reading will not add anything: "
                        "work from what the earlier results said, or read it once with wider ranges.",
                        "Re-read cap",
                    )
        return None

    def changed(e: Event) -> None:
        if e.data.get("ok") and e.data.get("name") in MUTATIONS:
            reads.pop(e.session, None)

    def forget(e: Event) -> None:
        fetches.pop(e.session, None)
        totals.pop(e.session, None)
        reads.pop(e.session, None)

    scope.on("tool.call", on_call, phase="rewrite")
    scope.on("tool.result", changed)
    scope.on("turn.start", forget)
    scope.on("turn.end", forget)
