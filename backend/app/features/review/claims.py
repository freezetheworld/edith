"""Claims check: a final answer that says a file was written must be backed by a tool call that touched it.

Why: on 2026-11-14 EDITH answered "I've written the trick up at skills/facebook-web-ui.md". The turn made no tool call;
her reasoning had only weighed offering to write it. The prompt already says every claim must rest on tool output, and
a weaker model ignored it. So the harness checks, and it costs no model call.

What counts as a claim: a sentence with a done-verb (wrote, saved, created, updated…) and a file path, not hedged as a
plan or an offer ("I'll save it to…", "say the word and I can write…"). It is backed when any tool call that succeeded
since the person last spoke has that path (or its file name) in its arguments. An unbacked claim sends the agent back
once per request: do it now, or correct the answer.
"""

import json
import re

from app.core import Continue, Event, Store

PATH = re.compile(r"`?((?:[\w.~-]+/)*[\w.-]+\.(?:md|txt|py|json|toml|ya?ml|ts|tsx|js|mjs|sh|csv|html|css))`?")
DONE = re.compile(
    r"\b(wrote|written|saved|created|added|updated|recorded|stored|noted|logged|put|edited|patched|fixed|changed)\b",
    re.I,
)
# Words just before the verb that make it a plan, an offer or a condition rather than something done.
HEDGE = re.compile(
    r"\b(will|shall|can|could|would|should|might|may|if|to|want|going|plan|offer|let me|i'?ll|we'?ll|not|never|didn'?t|haven'?t)\b"
    r"[^.!?\n]{0,30}$",
    re.I,
)
# Only the agent's own claims: "I've written…", "we saved…", or a sentence/bullet that opens with the verb ("Saved to x.md").
# "The files are being edited by something else" describes the world, not work done.
MINE = re.compile(r"\b(i|i'?ve|i have|we|we'?ve|we have)\b", re.I)
BARE = re.compile(r"[\s\-*•#>`_0-9.):]*")  # only list markers and markdown before the verb
SENTENCE = re.compile(r"[^.!?\n]+(?:[.!?](?!\w)|\n|$)")


def _own(before: str) -> bool:
    """The words before a done-verb make it the agent's own finished work, not a plan or someone else's doing."""
    if HEDGE.search(before):
        return False
    return bool(MINE.search(before)) or bool(BARE.fullmatch(before))


def claims(answer: str) -> list[tuple[str, str]]:
    """(verb, path) for every sentence that says a file was written."""
    out = []
    # A path's own dots must not end a sentence, so protect them before splitting.
    text = PATH.sub(lambda m: m.group(0).replace(".", "․"), answer)
    for sentence in SENTENCE.findall(text):
        sentence = sentence.replace("․", ".")
        verb = next((m for m in DONE.finditer(sentence) if _own(sentence[: m.start()])), None)
        if not verb:
            continue
        for m in PATH.finditer(sentence):
            path = m.group(1)
            if "/" in path or m.group(0).startswith("`"):  # a bare word with a dot ("Node.js") is not a file
                out.append((verb.group(1).lower(), path))
    return out


def touched(events: list[Event]) -> str:
    """The arguments of every tool call that succeeded since the person last spoke, as one searchable string."""
    parts = []
    for e in reversed(events):
        if e.type == "input" and not e.data.get("auto"):
            break
        if e.type == "tool.result" and e.data.get("ok"):
            parts.append(json.dumps(e.data.get("args", {}), ensure_ascii=False))
    return "\n".join(parts)


def file_receipt(path) -> dict:
    """A write's receipt, read back from the disk: the file's path, size and sha256, or exists=False (docs/53 Phase 5)."""
    import hashlib
    from pathlib import Path

    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError:
        return {"path": str(p), "exists": False}
    return {"path": str(p), "exists": True, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def gone(events: list[Event]) -> set[str]:
    """Files a write since the owner's message left a receipt for that are no longer on disk, or no longer what was written."""
    out = set()
    for e in reversed(events):
        if e.type == "input" and not e.data.get("auto"):
            break
        r = (e.data.get("receipt") or {}) if e.type == "tool.result" and e.data.get("ok") else {}
        if r.get("path") and r.get("exists"):
            now = file_receipt(r["path"])
            if not now["exists"]:
                out.add(r["path"])
    return out


def unbacked(answer: str, events: list[Event]) -> list[tuple[str, str]]:
    done = touched(events)
    missing = gone(events)
    seen, out = set(), []
    for verb, path in claims(answer):
        name = path.rsplit("/", 1)[-1]
        lost = any(m.endswith("/" + name) or m == path for m in missing)
        if ((path in done or name in done) and not lost) or path in seen:
            continue
        seen.add(path)
        out.append((verb, path))
    return out


def install(scope, store: Store) -> None:
    checked: set[int] = set()

    def reset(e: Event) -> None:
        if not e.data.get("auto"):
            checked.discard(e.session)

    def check(e: Event):
        if e.data["reason"] != "answered" or e.data.get("continued") or e.session in checked:
            return None
        events = store.read(e.session)
        answer = next(
            (x.data.get("content", "") for x in reversed(events) if x.type == "model.reply" and x.data.get("content")),
            "",
        )
        missing = unbacked(answer, events)
        if not missing:
            return None
        checked.add(e.session)  # once per request: a second miss is left for the person to see
        listed = "; ".join(f"you {verb} `{path}`" for verb, path in missing[:5])
        return Continue(
            f"Your answer says {listed}, but no tool call since the owner's message touched "
            f"{'that file' if len(missing) == 1 else 'those files'}. Either do it now with the right tool, or correct "
            "the answer so it only claims what was done. Then give the final answer.",
            {"claims": True, "display": "Checking claims…"},
        )

    scope.on("input", reset)
    scope.on("turn.end", check)


def setup(scope) -> None:
    install(scope, scope.service("store"))
