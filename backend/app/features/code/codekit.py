"""Reading and editing code safely: paths that stay inside the workspace, symbols, anchors, and diffs.

Pure functions (no database, no model): the code_* tools in features/code/tools.py are thin wrappers around these.

An edit names WHERE by an anchor instead of asking the model to retype old text exactly:
    {"symbol": "Class.method"}   a function/class/method, found by name (the whole definition, signature included;
                                 add "part": "body" to change only what is inside it)
    {"lines": [12, 20]}          1-based inclusive line range
    {"text": "snippet"}         a snippet that must be unique (matched exactly, then ignoring indentation/whitespace)
and WHAT by op (replace | delete | insert_before | insert_after) plus "new".
"""

import ast
import difflib
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from app.features.code import workspace

MAX_BYTES = 1_000_000
DENY_DIRS = {".ssh", ".gnupg", ".git", ".password-store", ".aws", ".kube", ".local-backup", ".docker", ".azure", ".gcloud"}
# File names that hold credentials. Matched on the name only, so they are refused wherever they live.
SECRET_NAMES = {".npmrc", ".netrc", ".pypirc", ".git-credentials", "auth.json", "credentials.json", "credentials", "secrets.json"}
SECRET_PREFIXES = (".env", "id_", ".secret")
SECRET_SUFFIXES = (".env", ".key", ".pem", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".gpg", ".asc")
SECRET_DIR_PREFIXES = (".browser-profile", ".agent-browser")

# The files that enforce EDITH's own approvals and refusals. No agent tool may write them, whatever the mode or
# approval: changing them is how an agent would switch its own gate off. The owner edits them by hand.
BACKEND = Path(__file__).resolve().parents[3]
PROTECTED = (
    "app/features/safety/",
    "app/features/selfedit/",
    "app/features/code/codekit.py",
    "app/features/code/tools.py",
    "app/features/code/workspace.py",
    "app/features/shell/",
    "app/features/devices/rules.py",
    "app/agent/registry.py",
    "app/agent/types.py",
    "app/agent/plugin_catalog.py",
    "app/agent/adapters/tools_registry.py",
    "app/foundation/config.py",
    "app/main.py",
    "app/wiring.py",
)
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", ".cache", ".mypy_cache"}
OPS = ("replace", "delete", "insert_before", "insert_after")


class CodeError(ValueError):
    """Something the model can fix by trying again differently; the message says how."""


def root(session_id: int | None = None) -> Path:
    return workspace.root(session_id)


def guard(path: str) -> Path:
    """A path inside the workspace, never in a secrets folder or a `.env` file. Relative paths are relative to the root."""
    base = root()
    p = Path(path).expanduser()
    p = (p if p.is_absolute() else base / p).resolve()
    try:
        rel = p.relative_to(base)
    except ValueError:
        raise CodeError(f"{path} is outside the workspace ({base}).") from None
    if is_secret(p, rel):
        raise CodeError(f"{path} is protected (secrets or version-control internals).")
    return p


def is_secret(p: Path, rel: Path | None = None) -> bool:
    """True for a credentials file or anything inside a secrets folder."""
    parts = (rel or p).parts
    name = p.name.lower()
    return (
        any(part in DENY_DIRS or part.startswith(SECRET_DIR_PREFIXES) for part in parts)
        or name in SECRET_NAMES
        or name.startswith(SECRET_PREFIXES)
        or name.endswith(SECRET_SUFFIXES)
    )


def protected(p: Path) -> str | None:
    """The protected backend path `p` is, or None. Resolved absolutely, so the workspace root does not matter."""
    try:
        rel = p.resolve().relative_to(BACKEND).as_posix()
    except ValueError:
        return None
    return next((rel for item in PROTECTED if rel == item or (item.endswith("/") and rel.startswith(item))), None)


def guard_write(path: str) -> Path:
    """`guard`, plus: never a file that enforces EDITH's own safety rules."""
    p = guard(path)
    if rel := protected(p):
        raise CodeError(
            f"Refused: {rel} enforces EDITH's approvals and refusals, so no agent tool may change it. "
            "Tell the owner what you would change and why; they edit it by hand."
        )
    return p


def read_text(p: Path) -> str:
    if not p.is_file():
        raise CodeError(f"{p} is not a file.")
    if p.stat().st_size > MAX_BYTES:
        raise CodeError(f"{p.name} is larger than {MAX_BYTES // 1000} KB; read a range with grep-style search instead.")
    raw = p.read_bytes()
    if b"\0" in raw[:8192]:
        raise CodeError(f"{p.name} looks like a binary file.")
    return raw.decode("utf-8", errors="replace")


def sha(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def numbered(text: str, start: int = 1, end: int | None = None) -> str:
    lines = text.splitlines()
    end = len(lines) if end is None else min(end, len(lines))
    return "\n".join(f"{i:>5}  {lines[i - 1]}" for i in range(max(start, 1), end + 1))


@dataclass
class Sym:
    name: str  # qualified: Class.method
    kind: str
    start: int  # 1-based inclusive
    end: int
    body: int = 0  # first line of the body (after the signature); 0 when unknown


# --- symbols ---------------------------------------------------------------------------------------------------------

_DECL = re.compile(
    r"^(?P<indent>\s*)(?:export\s+)?(?:default\s+)?(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:static\s+)?"
    r"(?:(?P<kw>function\*?|class|interface|enum|struct|trait|impl|fn|func|type|def)\s+(?P<n1>[A-Za-z_$][\w$]*)"
    r"|(?:const|let|var)\s+(?P<n2>[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[\w$]+)\s*(?::[^=]+)?=>"
    r"|(?:const|let|var)\s+(?P<n3>[A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?function)"
)
_METHOD = re.compile(
    r"^(?P<indent>\s+)(?:async\s+|static\s+|public\s+|private\s+|protected\s+)*(?P<n>[A-Za-z_$][\w$]*)\s*\([^)]*\)\s*(?::\s*[^{]+)?\{\s*$"
)


def _python_symbols(text: str) -> list[Sym]:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        raise CodeError(
            f"The file does not parse as Python (line {exc.lineno}: {exc.msg}); use a lines or text anchor."
        ) from None
    out: list[Sym] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                start = min([child.lineno, *(d.lineno for d in child.decorator_list)])
                name = f"{prefix}{child.name}"
                out.append(
                    Sym(
                        name,
                        "class" if isinstance(child, ast.ClassDef) else "function",
                        start,
                        child.end_lineno or child.lineno,
                        child.body[0].lineno if child.body else 0,
                    )
                )
                walk(child, name + ".")

    walk(tree, "")
    return out


def _block_end(lines: list[str], i: int, indent: int) -> int:
    """0-based index of the last line of the block that starts at line i (brace-delimited, else indentation-delimited)."""
    depth, seen, quote = 0, False, ""
    for j in range(i, min(i + 3000, len(lines))):
        k = 0
        line = lines[j]
        while k < len(line):
            ch = line[k]
            if quote:
                if ch == "\\":
                    k += 1
                elif ch == quote:
                    quote = ""
            elif ch in "\"'`":
                quote = ch
            elif line.startswith("//", k) or ch == "#" and j == i and not seen:
                break
            elif ch == "{":
                depth += 1
                seen = True
            elif ch == "}":
                depth -= 1
                if seen and depth <= 0:
                    return j
            k += 1
        if quote in "\"'":
            quote = ""
        if not seen and j > i + 4:
            break
    last = i
    for j in range(i + 1, len(lines)):  # no braces: the block is whatever is indented deeper
        if lines[j].strip() and len(lines[j]) - len(lines[j].lstrip()) <= indent:
            break
        if lines[j].strip():
            last = j
    return last


def _generic_symbols(text: str) -> list[Sym]:
    lines = text.splitlines()
    out: list[Sym] = []
    for i, line in enumerate(lines):
        m = _DECL.match(line)
        if m:
            name = m.group("n1") or m.group("n2") or m.group("n3")
            kind = m.group("kw") or "function"
        elif m := _METHOD.match(line):
            name, kind = m.group("n"), "method"
            if name in {"if", "for", "while", "switch", "catch", "function", "return"}:
                continue
        else:
            continue
        end = _block_end(lines, i, len(m.group("indent"))) + 1
        opener = next((j for j in range(i, min(end, i + 5)) if "{" in lines[j]), None)
        body = (opener + 2) if opener is not None else i + 2
        out.append(Sym(name, kind, i + 1, end, body))
    return out


def symbols(path: Path, text: str) -> list[Sym]:
    return _python_symbols(text) if path.suffix == ".py" else _generic_symbols(text)


def find_symbol(path: Path, text: str, name: str) -> Sym:
    syms = symbols(path, text)
    exact = [s for s in syms if s.name == name]
    pool = exact or [
        s for s in syms if s.name.endswith("." + name) or s.name == name.split(".")[-1] and "." not in name
    ]
    if len(pool) == 1:
        return pool[0]
    if not pool:
        known = ", ".join(s.name for s in syms[:30]) or "none found"
        raise CodeError(f"No symbol {name!r} in {path.name}. Symbols: {known}. Use a lines or text anchor instead.")
    where = ", ".join(f"{s.name} (lines {s.start}-{s.end})" for s in pool)
    raise CodeError(f"{name!r} matches several symbols: {where}. Qualify it (Class.method) or use lines.")


# --- anchors and edits -----------------------------------------------------------------------------------------------


def _line_offsets(text: str) -> list[int]:
    offs, pos = [0], 0
    for line in text.splitlines(keepends=True):
        pos += len(line)
        offs.append(pos)
    return offs


def _match_text(text: str, snippet: str) -> list[tuple[int, int]]:
    """Character spans where the snippet matches: exactly, else line-by-line ignoring indentation and trailing space."""
    if not snippet.strip():
        raise CodeError("The text anchor is empty.")
    exact = [m.span() for m in re.finditer(re.escape(snippet), text)]
    if exact:
        return exact
    want = [ln.strip() for ln in snippet.strip("\n").splitlines()]
    have = text.splitlines()
    offs = _line_offsets(text)
    spans = []
    for i in range(len(have) - len(want) + 1):
        if all(have[i + k].strip() == want[k] for k in range(len(want))):
            spans.append((offs[i], offs[i + len(want)]))
    return spans


@dataclass
class Span:
    start: int
    end: int
    label: str
    shift: int = 0  # old matched ignoring indentation: move each line of new by this many spaces to fit the file


def resolve(path: Path, text: str, edit: dict) -> Span:
    offs = _line_offsets(text)
    n = len(offs) - 1
    if "symbol" in edit:
        s = find_symbol(path, text, str(edit["symbol"]))
        if edit.get("part") == "body":
            if not s.body or s.body > s.end:
                raise CodeError(f"Cannot find the body of {s.name}; use a lines anchor.")
            last = s.end - 1 if path.suffix != ".py" and text.splitlines()[s.end - 1].strip().startswith("}") else s.end
            if last < s.body:
                raise CodeError(f"{s.name} has no body lines to replace; use insert_after on its first line.")
            return Span(offs[s.body - 1], offs[last], f"body of {s.name} (lines {s.body}-{last})")
        return Span(offs[s.start - 1], offs[s.end], f"{s.name} (lines {s.start}-{s.end})")
    if "lines" in edit:
        try:
            a, b = (int(x) for x in edit["lines"])
        except (TypeError, ValueError):
            raise CodeError("lines must be [first, last].") from None
        if not (1 <= a <= b <= n):
            raise CodeError(f"lines [{a}, {b}] is outside the file (it has {n} lines).")
        if (want := edit.get("expect")) is not None and text.splitlines()[a - 1].strip() != str(want).strip():
            raise CodeError(
                f"Line {a} is now {text.splitlines()[a - 1].strip()[:80]!r}, not {str(want).strip()[:80]!r}: the file "
                "changed since you read it. Read that range again and use the new line numbers."
            )
        return Span(offs[a - 1], offs[b], f"lines {a}-{b}")
    if "old" in edit:  # exact old -> new first; then the same lines ignoring indentation, if that is unique
        old = str(edit["old"])
        if not old:
            raise CodeError("old is empty. Copy the exact text to change from code_read (without the line numbers).")
        spans = [m.span() for m in re.finditer(re.escape(old), text)]
        if not spans and old.strip():
            # Models copy code with the indentation off by a level (replay of chat 16: ten failed patches in a row on
            # two extra spaces). The same lines, compared without indentation and trailing space, are the same edit.
            loose = _match_text(text, old)
            if len(loose) == 1:
                a, b = loose[0]
                return Span(a, b, f"line {text.count(chr(10), 0, a) + 1} (indentation corrected)", _indent_shift(old, text[a:b]))
            if len(loose) > 1:
                lines = [text.count("\n", 0, x) + 1 for x, _ in loose]
                raise CodeError(f"old matches {len(loose)} places once indentation is ignored (lines {lines}). Include more surrounding text.")
        if not spans:
            raise CodeError(_not_found(old, text))
        if len(spans) > 1:
            lines = [text.count("\n", 0, a) + 1 for a, _ in spans]
            raise CodeError(f"old matches {len(spans)} places (lines {lines}). Include more surrounding text to make it unique.")
        a, b = spans[0]
        return Span(a, b, f"line {text.count(chr(10), 0, a) + 1}")
    if "text" in edit:
        spans = _match_text(text, str(edit["text"]))
        if not spans:
            raise CodeError(
                "The text anchor was not found. Read the file again and copy a line or two exactly, or use lines/symbol."
            )
        if len(spans) > 1:
            lines = [text.count("\n", 0, a) + 1 for a, _ in spans]
            raise CodeError(
                f"The text anchor matches {len(spans)} places (lines {lines}). Add surrounding lines to make it unique."
            )
        a, b = spans[0]
        return Span(a, b, f"line {text.count(chr(10), 0, a) + 1}")
    raise CodeError("Each edit needs an anchor: symbol, lines, or text.")


def _lead(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _indent_shift(old: str, found: str) -> int:
    """How many spaces the file's lines sit to the right (+) or left (-) of the model's copy."""
    mine = next((ln for ln in old.splitlines() if ln.strip()), "")
    theirs = next((ln for ln in found.splitlines() if ln.strip()), "")
    return _lead(theirs) - _lead(mine)


def _shifted(new: str, shift: int) -> str:
    if not shift:
        return new
    out = []
    for line in new.splitlines(keepends=True):
        if not line.strip():
            out.append(line)
        elif shift > 0:
            out.append(" " * shift + line)
        else:
            out.append(line[min(-shift, _lead(line)) :])
    return "".join(out)


def _not_found(old: str, text: str) -> str:
    """Not found: say where the closest lines are, so the next attempt can copy them instead of guessing again."""
    import difflib

    first = next((ln for ln in old.splitlines() if ln.strip()), old)
    have = text.splitlines()
    best = difflib.get_close_matches(first.strip(), [ln.strip() for ln in have], n=2, cutoff=0.5)
    near = []
    for cand in best:
        n = next(i for i, ln in enumerate(have) if ln.strip() == cand) + 1
        near.append(f"line {n}: {have[n - 1][:120]!r}")
    hint = f" Closest in the file: {'; '.join(near)}. Read those lines again and copy them exactly." if near else ""
    return (
        "old was not found exactly. Copy it from code_read without the line-number column, keeping indentation, "
        f"or use a text/lines/symbol anchor.{hint}"
    )


def _line_start(text: str, at: int) -> int:
    return text.rfind("\n", 0, at) + 1


def _only_indent_before(text: str, at: int) -> bool:
    return text[_line_start(text, at) : at].strip() == ""


def _widen(span: Span, text: str) -> Span:
    """A snippet that starts after a line's indentation and ends at its line end is really whole lines: treat it so,
    or an insert loses the original line's indentation and an indented replacement doubles it (docs/18 §6)."""
    if span.start == span.end or not _only_indent_before(text, span.start):
        return span
    end = span.end
    if end < len(text) and text[end] != "\n" and text[end - 1] != "\n":
        if text[end : text.find("\n", end) if "\n" in text[end:] else len(text)].strip():
            return span  # it stops mid-line: a real substring edit
        end = text.find("\n", end)
        end = len(text) if end == -1 else end
    if end < len(text) and text[end] == "\n":
        end += 1
    return Span(_line_start(text, span.start), end, span.label)


def _whole_lines(s: Span, text: str) -> bool:
    return (s.start == 0 or text[s.start - 1] == "\n") and (s.end == len(text) or text[s.end - 1] == "\n")


def _starts_like_declaration(path: Path, new: str) -> bool:
    first = next((ln for ln in new.splitlines() if ln.strip()), "")
    if not first:
        return True  # an empty replacement is a delete, which is fine
    if path.suffix == ".py":
        return bool(re.match(r"\s*(@|def\s|async\s+def\s|class\s)", first))
    return bool(
        _DECL.match(first)
        or _METHOD.match(first)
        or re.match(r"\s*(@|//|/\*|\*|export\s|public\s|private\s|protected\s)", first)
    )


def apply_edits(path: Path, text: str, edits: list[dict]) -> str:
    if not edits:
        raise CodeError("No edits given.")
    planned: list[tuple[Span, str]] = []
    for e in edits:
        op = e.get("op", "replace")
        if op not in OPS:
            raise CodeError(f"op must be one of {', '.join(OPS)}.")
        span = resolve(path, text, e)
        new = _shifted(str(e.get("new", "")), span.shift)
        if "text" in e or "old" in e:
            wide = _widen(span, text)
            # widen an insert or delete always; a replace only when the new code brings its own indentation
            if op in ("insert_before", "insert_after", "delete") or (new[:1] in (" ", "\t") and wide != span):
                span = wide
        if op == "replace" and "symbol" in e and e.get("part") != "body" and not _starts_like_declaration(path, new):
            raise CodeError(
                f"A symbol anchor replaces the WHOLE definition of {e['symbol']}, including its signature line, but your new code does not "
                'start with one. Include the full definition, or add "part": "body" to replace only what is inside it.'
            )
        if op != "delete" and "new" not in e:
            raise CodeError(f"{op} needs 'new'.")
        lines_mode = _whole_lines(span, text)
        if op == "delete":
            planned.append((span, ""))
        elif op == "replace":
            if lines_mode and new and not new.endswith("\n"):
                new += "\n"
            planned.append((span, new))
        elif op == "insert_before":
            if new and not new.endswith("\n"):
                new += "\n"
            planned.append((Span(span.start, span.start, span.label), new))
        else:
            # A text anchor ends before its line's newline. Insert after the whole line, not between the line and
            # its newline: otherwise "insert_after" merges the new code into the next line (chat 406, main.py).
            at = span.end
            if at > 0 and text[at - 1] != "\n":
                newline = text.find("\n", at)
                at = len(text) if newline == -1 else newline + 1
            if not new:
                planned.append((Span(at, at, span.label), ""))
                continue
            prefix = "" if at == 0 or text[at - 1] == "\n" else "\n"
            suffix = "" if new.endswith("\n") else "\n"
            planned.append((Span(at, at, span.label), prefix + new + suffix))
    ordered = sorted(planned, key=lambda p: (p[0].start, p[0].end))
    for (a, _), (b, _) in zip(ordered, ordered[1:], strict=False):
        if b.start < a.end:
            raise CodeError(f"Two edits overlap ({a.label} and {b.label}). Merge them into one.")
    out = text
    for span, new in sorted(planned, key=lambda p: (p[0].start, p[0].end), reverse=True):
        out = out[: span.start] + new + out[span.end :]
    return out


def apply_unified(text: str, patch: str) -> str:
    """Apply a unified diff (`@@` hunks of ` `, `-`, `+` lines) to one file's text. Context is matched exactly, then ignoring
    indentation; line numbers in the headers are only a hint, so a diff written from memory still lands."""
    hunks: list[tuple[int, list[tuple[str, str]]]] = []  # (line hint, [(" "|"-"|"+", text)])
    for raw in patch.splitlines():
        if raw.startswith("@@"):
            m = re.match(r"@@ -(\d+)", raw)
            hunks.append((int(m.group(1)) if m else 0, []))
        elif hunks and raw[:1] in (" ", "-", "+"):
            hunks[-1][1].append((raw[0], raw[1:]))
        elif hunks and raw == "":
            hunks[-1][1].append((" ", ""))
    if not hunks:
        raise CodeError("The diff has no @@ hunks.")
    lines = text.split("\n")
    trailing = text.endswith("\n")
    if trailing:
        lines.pop()
    cursor = 0
    placed: list[tuple[int, int, list[str]]] = []
    for hint, ops in hunks:
        while ops and ops[-1] == (" ", ""):  # blank context from a trimmed diff
            ops.pop()
        old = [t for k, t in ops if k in " -"]
        found = []
        for strip in (False, True):
            for i in range(cursor, len(lines) - len(old) + 1):
                window = lines[i : i + len(old)]
                if (window == old) if not strip else ([x.strip() for x in window] == [x.strip() for x in old]):
                    found.append(i)
            if found:
                break
        if not old:
            found = [max(hint - 1, cursor)]  # pure insertion: trust the line number
        if not found:
            raise CodeError(
                f"A hunk near line {hint} does not match the file. Read the file again and rebuild the diff, or use anchors."
            )
        at = min(found, key=lambda i: abs(i - (hint - 1))) if len(found) > 1 and hint else found[0]
        if len(found) > 1 and not hint:
            raise CodeError("A hunk matches several places; add more context lines.")
        # Context lines keep the FILE's text: a diff matched ignoring indentation must not re-indent what it did not change.
        new, k = [], 0
        for kind, t in ops:
            if kind == " ":
                new.append(lines[at + k])
                k += 1
            elif kind == "-":
                k += 1
            else:
                new.append(t)
        placed.append((at, len(old), new))
        cursor = at + len(old)
    for at, n, new in reversed(placed):
        lines[at : at + n] = new
    return "\n".join(lines) + ("\n" if trailing else "")


def check_syntax(path: Path, text: str) -> str:
    """'' when fine (or the language is not checked); otherwise why the new content is broken."""
    if path.suffix == ".py":
        try:
            ast.parse(text)
        except SyntaxError as exc:
            return f"Python syntax error at line {exc.lineno}: {exc.msg}"
    elif path.suffix == ".json":
        import json

        try:
            json.loads(text)
        except ValueError as exc:
            return f"Invalid JSON: {exc}"
    return ""


def diff(path: str, before: str, after: str) -> str:
    return "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), f"a/{path}", f"b/{path}", n=3))
