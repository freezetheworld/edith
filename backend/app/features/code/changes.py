"""The files a chat (and its crew) changed, folded from its stored tool results.

The Changes panel needs the whole chat, not only the newest page of messages the dashboard has loaded, so the API
reads every tool message and this pure helper turns them into one entry per file. The latest call's diff wins;
`edits` counts every successful call that touched the file.
"""

from collections.abc import Iterable
from typing import Any

from app.foundation.models import AgentMessage

CHANGING = frozenset({"code_patch", "code_write", "code_undo", "self_edit_apply"})


def _stats(diff: str) -> tuple[int, int]:
    additions = sum(1 for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
    removals = sum(1 for line in diff.splitlines() if line.startswith("-") and not line.startswith("---"))
    return additions, removals


def _kind(name: str, content: str) -> str:
    if name == "code_undo":
        return "undone"
    if name == "code_write" and content.startswith("Created"):
        return "created"
    return "modified"


def of(rows: Iterable[AgentMessage]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        data = row.data or {}
        name = data.get("name")
        if row.kind != "tool" or name not in CHANGING:
            continue
        if data.get("status") not in (None, "ok"):  # a denied or failed call changed nothing
            continue
        path = data.get("path") or (data.get("args") or {}).get("path")
        if not isinstance(path, str) or not path:
            continue
        counts[path] = counts.get(path, 0) + 1
        have = latest.get(path)
        if have and have["message_id"] > row.id:
            continue
        diff = data.get("diff") or ""
        additions, removals = _stats(diff)
        latest[path] = {
            "path": path,
            "kind": _kind(str(name), row.content),
            "diff": diff,
            "additions": additions,
            "removals": removals,
            "edits": counts[path],
            "at": row.created_at.isoformat(),
            "message_id": row.id,
            "session_id": row.session_id,
        }
    for path, change in latest.items():
        change["edits"] = counts[path]
    return sorted(latest.values(), key=lambda c: (c["at"], c["message_id"]), reverse=True)
