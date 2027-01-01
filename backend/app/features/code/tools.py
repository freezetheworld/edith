"""Code tools: read, search, patch, write, diff, undo and run, inside the workspace folder (Settings → Agent workspace).

Edits name an anchor (a symbol, a line range, or a unique snippet) instead of asking the model to retype old text; the
pure logic is in app/features/code/codekit.py. Safety: a file must be read in this chat before it is changed, and must not have
changed on disk since; new Python/JSON that does not parse is refused; every change keeps a snapshot for code_undo.
"""

import json
import os
import re
import tempfile
import time
from pathlib import Path

from app.agent.registry import tool
from app.agent.types import ACT, DANGER, ToolContext, ToolResult
from app.features.code import codekit
from app.features.code.codekit import CodeError
from app.features.shell.shell_run import run_shell
from app.foundation.config import settings

_reads: dict[tuple[int, str], str] = {}  # (chat, path) -> sha of the file as last read or written by this chat
WINDOW = 400
MAX_REPLY = 20000


def _fail(exc: Exception) -> ToolResult:
    return ToolResult(text=str(exc), summary=str(exc)[:80], ok=False)


def _undo_dir(session_id: int) -> Path:
    return Path(settings.code_undo_dir) / str(session_id)


def _reads_file(session_id: int) -> Path:
    """Where a chat's read receipts live, so a backend reload does not turn a legal patch into “Read first”."""
    return _undo_dir(session_id) / "reads.json"


def _saved_reads(session_id: int) -> dict[str, str]:
    try:
        data = json.loads(_reads_file(session_id).read_text())
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


_folders: dict[int, Path] = {}  # the project folder a chat last listed or read in: where its relative paths point


def _resolve(session_id: int, raw: str, base: Path | None = None) -> Path:
    """A path for reading. Relative paths are relative to `base` (the folder given with paths), else to the workspace
    root; when that file does not exist, to the folder this chat last listed or read in. Models write `shop/cart.py`
    after listing a project, and the workspace root is the whole Desktop."""
    if base is not None and not Path(raw).expanduser().is_absolute():
        return codekit.guard(str(base / raw))
    p = codekit.guard(raw)
    if p.exists() or Path(raw).expanduser().is_absolute():
        return p
    near = _folders.get(session_id)
    if near is not None:
        candidate = codekit.guard(str(near / raw))
        if candidate.exists():
            return candidate
    return p


def _remember(session_id: int, p: Path, sha: str) -> None:
    _reads[(session_id, str(p))] = sha
    data = _saved_reads(session_id)
    data[str(p)] = sha
    path = _reads_file(session_id)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
    except OSError:
        pass


def _remembered(session_id: int, p: Path) -> str | None:
    key = (session_id, str(p))
    return _reads[key] if key in _reads else _saved_reads(session_id).get(str(p))


def _snapshot(session_id: int, p: Path, before: str | None, after: str) -> None:
    d = _undo_dir(session_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{time.time_ns()}.json").write_text(
        json.dumps({"path": str(p), "before": before, "after_sha": codekit.sha(after)})
    )


def _snapshots(session_id: int, p: Path) -> list[tuple[Path, dict]]:
    d = _undo_dir(session_id)
    out = []
    for f in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or "path" not in data:
            continue  # reads.json is a receipt sidecar, not an undo snapshot
        if data["path"] == str(p):
            out.append((f, data))
    return out


def _write(p: Path, text: str) -> None:
    if rel := codekit.protected(p):  # the last door: every agent write goes through here
        raise CodeError(f"Refused: {rel} enforces EDITH's approvals and refusals, so no agent tool may change it.")
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = p.stat().st_mode if p.exists() else None
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.")
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, p)


def _stats(d: str) -> tuple[int, int]:
    add = sum(1 for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
    rem = sum(1 for ln in d.splitlines() if ln.startswith("-") and not ln.startswith("---"))
    return add, rem


MAX_PATHS = 8  # files one code_read may return at once


def _project_of(p: Path) -> Path:
    """The nearest folder above a file that looks like a project root (git, a package file), else the file's folder."""
    for d in [p.parent, *p.parent.parents]:
        if any((d / m).exists() for m in (".git", "package.json", "pyproject.toml", "setup.py")):
            return d
        if d == codekit.root():
            break
    return p.parent


def _read_one(session_id: int, raw: str, args: dict, limit: int, base: Path | None = None) -> tuple[str, str]:
    """One file as code_read shows it: (text, short name). Raises CodeError for a bad path."""
    p = _resolve(session_id, raw, base)
    if not p.is_file():
        near = _folders.get(session_id)
        raise CodeError(
            f"{p} is not a file. Give the full path as code_list shows it"
            + (f", or paths relative to a folder with path=<folder> (last folder used here: {near})" if near else ", or pass path=<project folder> with relative paths")
            + "."
        )
    text = codekit.read_text(p)
    _folders[session_id] = _project_of(p)
    _remember(session_id, p, codekit.sha(text))
    n = len(text.splitlines())
    head = f"{p} ({n} lines, version {codekit.sha(text)})"
    if args.get("outline"):
        syms = codekit.symbols(p, text)
        body = "\n".join(f"{s.start:>5}-{s.end:<5} {s.kind} {s.name}" for s in syms) or "(no symbols found)"
        return f"{head}\n{body}", p.name
    start = int(args.get("start") or 1)
    end = int(args["end"]) if args.get("end") else (start + WINDOW - 1 if n > WINDOW and "start" not in args else None)
    body = codekit.numbered(text, start, end)
    last = min(end or n, n)
    if len(body) > limit:  # cut on a line boundary and say exactly what was shown, never mid-line and silent
        body = body[: max(body.rfind("\n", 0, limit), 0)]
        last = start + body.count("\n")
    more = f"\n… showing lines {start}-{last} of {n}; pass start={last + 1} to read on." if last < n else ""
    return f"{head}\n{body}{more}", p.name


@tool(
    "code_read",
    "Read files in the workspace with line numbers. Pass paths to read several files in ONE call (up to 8): do that "
    "instead of one call per file. Long files show the first 400 lines; pass start/end for a range (single path), or "
    "outline=true for functions and classes with line numbers. You must read a file before you can change it.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "one file; with paths, the folder they are relative to"},
            "paths": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_PATHS, "description": "several files at once: full paths, or relative to path"},
            "start": {"type": "integer"},
            "end": {"type": "integer"},
            "outline": {"type": "boolean"},
        },
    },
)
async def code_read(args: dict, ctx: ToolContext) -> ToolResult:
    paths = [str(x) for x in (args.get("paths") or []) if str(x).strip()]
    base = None
    if args.get("path") and paths:
        given = _resolve(ctx.session.id, str(args["path"]))
        if given.is_dir():  # path names the folder that the relative paths are in
            base = given
        else:
            paths = [str(args["path"]), *[x for x in paths if x != args["path"]]]
    elif args.get("path"):
        paths = [str(args["path"])]
    if not paths:
        return ToolResult(text="Give path (one file) or paths (several).", summary="No file given", ok=False)
    if len(paths) > MAX_PATHS:
        return ToolResult(text=f"At most {MAX_PATHS} files per call; read the rest in a second call.", summary="Too many files", ok=False)
    one = len(paths) == 1
    ranged = args if one else {"outline": args.get("outline")}  # a range only makes sense for one file
    limit = MAX_REPLY if one else max(MAX_REPLY // len(paths), settings.round_cap_chars // len(paths))
    parts, names, failed = [], [], []
    for raw in paths:
        try:
            text, name = _read_one(ctx.session.id, raw, ranged, limit, base)
        except CodeError as exc:
            if one:
                return _fail(exc)
            failed.append(raw)
            parts.append(f"{raw}: {exc}")
            continue
        parts.append(text)
        names.append(name)
    if one:
        return ToolResult(text=parts[0], summary=f"{'Outline of' if args.get('outline') else 'Read'} {names[0]}")
    summary = f"Read {len(names)} files: {', '.join(names)}" + (f" ({len(failed)} could not be read)" if failed else "")
    return ToolResult(text="\n\n".join(parts), summary=summary[:160], ok=bool(names))


@tool(
    "code_list",
    "List a folder in the workspace as a tree: files with their line counts, skipping node_modules, .git, virtualenvs and "
    "secrets. Start here in an unfamiliar project. depth defaults to 2; glob (such as *.py) filters files.",
    {
        "type": "object",
        "properties": {"path": {"type": "string"}, "depth": {"type": "integer"}, "glob": {"type": "string"}},
    },
)
async def code_list(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        base = codekit.guard(str(args.get("path") or "."))
    except CodeError as exc:
        return _fail(exc)
    if not base.is_dir():
        return _fail(CodeError(f"{base} is not a folder; use code_read for a file."))
    if base != codekit.root():
        _folders[ctx.session.id] = base  # relative paths read after this point here
    depth = max(1, min(int(args.get("depth") or 2), 6))
    glob = str(args.get("glob") or "*")
    rows: list[str] = []
    limit = 400

    def walk(folder: Path, level: int) -> None:
        try:
            entries = sorted(folder.iterdir(), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError:
            return
        for entry in entries:
            if len(rows) >= limit:
                return
            if entry.is_symlink() or entry.name in codekit.SKIP_DIRS or codekit.is_secret(entry):
                continue
            pad = "  " * level
            if entry.is_dir():
                rows.append(f"{pad}{entry.name}/")
                if level + 1 < depth:
                    walk(entry, level + 1)
            elif entry.match(glob):
                try:
                    size = entry.stat().st_size
                    lines = entry.read_bytes().count(b"\n") if size <= codekit.MAX_BYTES else None
                except OSError:
                    continue
                rows.append(f"{pad}{entry.name}" + (f"  ({lines} lines)" if lines is not None else "  (large)"))

    walk(base, 0)
    more = f"\n… stopped at {limit} entries; list a subfolder." if len(rows) >= limit else ""
    return ToolResult(text=f"{base}\n" + ("\n".join(rows) or "(empty)") + more, summary=f"Listed {base.name or base}")


@tool(
    "code_search",
    "Search the workspace for a regular expression. Returns path:line:text. Skips node_modules, .git, virtualenvs and binaries. "
    "Narrow with path (a folder or file) and glob (such as *.py).",
    {
        "type": "object",
        "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string"},
            "glob": {"type": "string"},
            "max_results": {"type": "integer"},
        },
        "required": ["pattern"],
    },
)
async def code_search(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        rx = re.compile(str(args["pattern"]))
        base = codekit.guard(str(args.get("path") or "."))
    except (re.error, CodeError) as exc:
        return _fail(exc)
    glob = str(args.get("glob") or "*")
    limit = max(1, min(int(args.get("max_results") or 60), 200))
    files = [base] if base.is_file() else []
    if base.is_dir():
        for dirpath, dirs, names in os.walk(base):  # os.walk does not follow symlinked folders
            dirs[:] = sorted(d for d in dirs if d not in codekit.SKIP_DIRS and d not in codekit.DENY_DIRS)
            files += [Path(dirpath) / n for n in sorted(names) if Path(n).match(glob)]
    hits: list[str] = []
    for f in files:
        try:
            f = codekit.guard(str(f))  # every hit is checked like a read: no symlink out, no secrets file
            if f.stat().st_size > codekit.MAX_BYTES:
                continue
            for i, line in enumerate(codekit.read_text(f).splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{f.relative_to(codekit.root())}:{i}:{line.strip()[:160]}")
                    if len(hits) >= limit:
                        break
        except (CodeError, OSError):
            continue
        if len(hits) >= limit:
            break
    more = f"\n… stopped at {limit} results; narrow the search." if len(hits) >= limit else ""
    return ToolResult(
        text=("\n".join(hits) or "No matches.") + more, summary=f"{len(hits)} match(es) for {args['pattern'][:30]}"
    )


_EDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "symbol": {
            "type": "string",
            "description": "function, class or method name, e.g. Class.method. Replaces the WHOLE definition including its signature",
        },
        "part": {
            "type": "string",
            "enum": ["body"],
            "description": "with symbol: replace only the body, keeping the signature line",
        },
        "lines": {"type": "array", "items": {"type": "integer"}, "description": "[first, last], 1-based inclusive"},
        "old": {
            "type": "string",
            "description": "EXACT text to replace, copied from code_read without the line-number column (unique in the file). "
            "The most reliable anchor: use it with op replace",
        },
        "text": {"type": "string", "description": "a snippet that occurs exactly once (indentation may differ)"},
        "expect": {"type": "string", "description": "with lines: what the first line holds now, so a stale line number is refused"},
        "op": {"type": "string", "enum": list(codekit.OPS)},
        "new": {
            "type": "string",
            "description": "the new code (include its indentation). For insert_before/insert_after give ONLY the added lines, never the anchor line again",
        },
    },
}


def _plan(args: dict, ctx: ToolContext) -> tuple[Path, str, str]:
    """Resolve a patch against the file as it is now: (path, old text, new text). Raises CodeError."""
    p = codekit.guard_write(str(args["path"]))
    old = codekit.read_text(p)
    edits = args.get("edits")
    if args.get("diff") and not edits:
        new = codekit.apply_unified(old, str(args["diff"]))
    elif isinstance(edits, list):
        new = codekit.apply_edits(p, old, edits)
    else:
        raise CodeError("Give edits (anchors) or a unified diff.")
    if not args.get("allow_broken"):
        bad = codekit.check_syntax(p, new)
        if bad and not codekit.check_syntax(p, old):
            raise CodeError(
                f"Refused: the result would be broken. {bad}. Nothing was written. Fix the edit, or pass allow_broken=true if intended."
            )
    return p, old, new



THEN_RUN = {
    "type": "string",
    "description": "optional: a check to run right after the edit succeeds (the tests, a linter), so the edit and its "
    "check are one step. Runs like code_run, in the project folder unless cwd is given.",
}


async def _edit_risk(args: dict, ctx: ToolContext) -> str:
    """An edit that also runs a command is as risky as the command: it asks wherever code_run would ask."""
    return DANGER if str(args.get("then_run") or "").strip() else ACT


def _then_run_line(args: dict) -> str:
    cmd = str(args.get("then_run") or "").strip()
    return f"\nThen run in {args.get('cwd') or 'the project folder'}: {cmd[:300]}" if cmd else ""


async def _with_check(args: dict, ctx: ToolContext, p: Path, res: ToolResult) -> ToolResult:
    """After a successful edit, run the check the model asked for and report both in one result."""
    cmd = str(args.get("then_run") or "").strip()
    if not cmd or not res.ok:
        return res
    run = await code_run({"command": cmd, "cwd": args.get("cwd") or str(_project_of(p)), "timeout": args.get("timeout", 120)}, ctx)
    verdict = "check passed" if run.ok else "check FAILED"
    res.text = f"{res.text}\n\nThen ran `{cmd}` ({verdict}):\n{run.text}"
    res.summary = f"{res.summary} · {verdict}"
    return res

async def _describe_patch(args: dict, ctx: ToolContext) -> str:
    try:
        p, old, new = _plan(args, ctx)
    except (CodeError, KeyError) as exc:
        return f"Edit {args.get('path')}: {exc}"
    d = codekit.diff(p.name, old, new)
    return f"Edit {p}\n{d[:1800]}{_then_run_line(args)}"


@tool(
    "code_patch",
    "Change a file. Each edit names WHERE — best: old (the exact text to replace, copied from code_read); or symbol, "
    "lines (+expect), or a unique text snippet — and "
    "WHAT (op replace/delete/insert_before/insert_after, with new code). All edits apply together or not at all. Instead of edits you may pass a unified diff for the one file. You must have read "
    "the file in this chat, and it must not have changed since. Python and JSON that would stop parsing are refused. Returns the diff.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "edits": {"type": "array", "items": _EDIT_SCHEMA},
            "diff": {
                "type": "string",
                "description": "alternative to edits: a unified diff (@@ hunks) for this one file",
            },
            "allow_broken": {"type": "boolean"},
            "then_run": THEN_RUN,
            "cwd": {"type": "string"},
        },
        "required": ["path"],
    },
    risk=_edit_risk,
    describe=_describe_patch,
)
async def code_patch(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        p, old, new = _plan(args, ctx)
    except (CodeError, KeyError) as exc:
        return _fail(exc)
    if _remembered(ctx.session.id, p) != codekit.sha(old):
        return _fail(
            CodeError(
                f"Read {args['path']} first: it was not read in this chat, or it changed on disk since. Use code_read."
            )
        )
    if new == old:
        return ToolResult(text="The edits change nothing.", summary="No change")
    _snapshot(ctx.session.id, p, old, new)
    _write(p, new)
    _remember(ctx.session.id, p, codekit.sha(new))
    d = codekit.diff(p.name, old, new)
    add, rem = _stats(d)
    res = ToolResult(
        text=f"Patched {p} (+{add} -{rem}), now {len(new.splitlines())} lines, version {codekit.sha(new)}.\n{d[:6000]}",
        summary=f"Edited {p.name} (+{add} −{rem})",
        diff=d,
    )
    res.extra["receipt"] = receipt(p)
    return await _with_check(args, ctx, p, res)


def receipt(p) -> dict:
    """What is on disk after a write, read back from the disk (docs/53 Phase 5): the claim checker holds answers to it."""
    from app.features.review.claims import file_receipt

    return file_receipt(p)


async def _describe_write(args: dict, ctx: ToolContext) -> str:
    n = len(str(args.get("content", "")).splitlines())
    return f"{'Overwrite' if args.get('overwrite') else 'Create'} {args.get('path')} ({n} lines){_then_run_line(args)}"


@tool(
    "code_write",
    "Create a new file (parent folders are made). To change an existing file use code_patch; overwriting needs overwrite=true "
    "and a prior code_read of that file.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
            "overwrite": {"type": "boolean"},
            "then_run": THEN_RUN,
            "cwd": {"type": "string"},
        },
        "required": ["path", "content"],
    },
    risk=_edit_risk,
    describe=_describe_write,
)
async def code_write(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        p = codekit.guard_write(str(args["path"]))
        content = str(args["content"])
        old = codekit.read_text(p) if p.exists() else None
        if old is not None:
            if not args.get("overwrite"):
                raise CodeError(
                    f"{args['path']} already exists. Use code_patch, or pass overwrite=true after reading it."
                )
            if _remembered(ctx.session.id, p) != codekit.sha(old):
                raise CodeError(f"Read {args['path']} first: it was not read in this chat, or it changed since.")
        if bad := codekit.check_syntax(p, content):
            raise CodeError(f"Refused: {bad}. Nothing was written.")
    except CodeError as exc:
        return _fail(exc)
    _snapshot(ctx.session.id, p, old, content)
    _write(p, content)
    _remember(ctx.session.id, p, codekit.sha(content))
    d = codekit.diff(p.name, old or "", content)
    res = ToolResult(
        text=f"{'Overwrote' if old is not None else 'Created'} {p} ({len(content.splitlines())} lines).",
        summary=f"{'Overwrote' if old is not None else 'Created'} {p.name}",
        diff=d,
    )
    res.extra["receipt"] = receipt(p)
    return await _with_check(args, ctx, p, res)


@tool(
    "code_diff",
    "Show everything this chat has changed in a file, as a diff against how it was before the chat's first edit.",
    {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
)
async def code_diff(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        p = codekit.guard(str(args["path"]))
        snaps = _snapshots(ctx.session.id, p)
        if not snaps:
            return ToolResult(text="This chat has not changed that file.", summary="No changes")
        first = snaps[0][1]["before"] or ""
        now = codekit.read_text(p) if p.exists() else ""
    except CodeError as exc:
        return _fail(exc)
    d = codekit.diff(p.name, first, now)
    return ToolResult(text=d[:MAX_REPLY] or "No net change.", summary=f"Diff of {p.name}", diff=d)


@tool(
    "code_undo",
    "Undo this chat's most recent change to a file (works repeatedly, newest first). Refuses if the file was changed by anything "
    "else since.",
    {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    risk=ACT,
)
async def code_undo(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        p = codekit.guard_write(str(args["path"]))
        snaps = _snapshots(ctx.session.id, p)
        if not snaps:
            raise CodeError("Nothing to undo for that file in this chat.")
        f, data = snaps[-1]
        now = codekit.read_text(p) if p.exists() else ""
        if codekit.sha(now) != data["after_sha"]:
            raise CodeError(
                "The file changed since that edit (not by this chat's tools), so undoing could lose work. Use code_diff and patch it."
            )
    except CodeError as exc:
        return _fail(exc)
    before = data["before"]
    if before is None:
        p.unlink()
    else:
        _write(p, before)
        _remember(ctx.session.id, p, codekit.sha(before))
    f.unlink()
    return ToolResult(
        text=f"Undid the last change to {p}."
        + (" (the file was removed: it was created by that change)" if before is None else ""),
        summary=f"Undid edit to {p.name}",
        diff=codekit.diff(p.name, now, before or ""),
    )


SHELL_EXPLORATION = frozenset({"ls", "cat", "head", "tail", "find", "grep", "rg", "sed", "awk", "wc", "pwd", "tree", "stat", "file", "cd", "pushd", "popd"})
SHELL_WRITES = re.compile(
    r"(?:sed\s+(?:-i\b|--in-place)|perl\s+-p?i\b|\btee\b|cat\b[^>]*>|cat\s*<<|echo\b[^>]*>|printf\b[^>]*>|"
    r"python3?\s+-\s*<<|python3?\s+-c\b.*(?:open|write)|\bgit\s+apply\b)"
)
# Redirects that only silence or merge output, and a trailing `|| true`: they change nothing on disk, so they must not
# make a harmless command look like a file write (chat 438: `ls … 2>/dev/null || true` was refused as "editing").
HARMLESS = re.compile(r"\s*(?:[12]?>\s*/dev/null|2>&1|>&2|\|\|\s*true|;\s*true)\s*")


def _plain(command: str) -> str:
    return HARMLESS.sub(" ", command).strip()


def _explores(command: str) -> bool:
    """A command that only browses or reads the workspace. code_run is for proving changes, not for exploring: a model
    that browses with cat/find pays a model call per file and never gets the read receipt code_patch needs."""
    command = _plain(command)
    if any(token in command for token in (" -delete", " -i ", " -exec", ">", ">>")):
        return False
    segments = [s for s in re.split(r"&&|\|\||;|\|", command) if s.strip()]
    if not segments:
        return False
    for segment in segments:
        head = segment.strip().split()[0].rsplit("/", 1)[-1]
        if head not in SHELL_EXPLORATION:
            return False
    return True


async def _describe_run(args: dict, ctx: ToolContext) -> str:
    return f"Run in {args.get('cwd') or codekit.root()}: {str(args.get('command', ''))[:300]}"


@tool(
    "code_run",
    "Run a command (tests, linters, builds, git) inside the workspace; cwd defaults to the workspace root. Output is trimmed.",
    {
        "type": "object",
        "properties": {"command": {"type": "string"}, "cwd": {"type": "string"}, "timeout": {"type": "integer"}},
        "required": ["command"],
    },
    risk=DANGER,
    describe=_describe_run,
)
async def code_run(args: dict, ctx: ToolContext) -> ToolResult:
    try:
        cwd = codekit.guard(str(args.get("cwd") or "."))
    except CodeError as exc:
        return _fail(exc)
    command = str(args["command"])
    if _explores(command):
        return ToolResult(
            text=(
                "Not run: that command only looks around, and code_run is for proving work (tests, linters, builds, git). "
                "Use code_list to see what is in a folder, code_search to find code and code_read to read it; they give "
                "line numbers and the read receipt code_patch needs."
            ),
            summary="Use code_list / code_search / code_read to explore",
            ok=False,
        )
    if SHELL_WRITES.search(_plain(command)):
        return ToolResult(
            text=(
                "code_run is for tests, linters, builds and git, not for editing files. To change a file use code_patch "
                "or code_write, so the change is tracked, diffed and undoable."
            ),
            summary="Use code_patch / code_write to edit",
            ok=False,
        )
    if venv := _venv(cwd):  # the project's own Python, not the backend's
        return await run_shell(f'PATH="{venv}/bin:$PATH" VIRTUAL_ENV="{venv}" {command}', str(cwd), int(args.get("timeout", 60)), show=command)
    return await run_shell(command, str(cwd), int(args.get("timeout", 60)))


def _venv(cwd: Path) -> Path | None:
    """The nearest .venv or venv from cwd up to the workspace root."""
    top = codekit.root()
    for folder in (cwd, *cwd.parents):
        for name in (".venv", "venv"):
            if (folder / name / "bin" / "python").exists():
                return folder / name
        if folder == top:
            break
    return None
