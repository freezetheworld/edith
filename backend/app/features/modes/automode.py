"""Pick the mode a task belongs to with rules only: no model call, no extra tokens.

The default EDITH is the fallback and never competes. A custom mode competes on the words in its own name, slug,
description, instructions and starting/allowed packs, plus a small lexicon for the packs we ship. A task switches only
when one mode wins clearly, so a casual message never changes the mode. The owner can always pin a mode; pinning sets
`auto_mode` to false for that chat.
"""

import re

from app.agent import modes
from app.foundation.models import AgentMode

# A dot only BETWEEN letters/digits ("next.js", "v1.2"), so "tests." at the end of a sentence is the word "tests".
WORD = re.compile(r"[a-z][a-z0-9+#-]*(?:\.[a-z0-9]+)*", re.I)

# Words that carry no task signal. Kept short; mode text is already focused.
STOP = frozenset(
    """a an the and or but if then else for with without from into onto over under about this that these those you your
    yours we our us they them their it its is are was were be been being do does did to of in on at as by not no can
    could should would will shall may might must have has had i me my mine he she his her one two three more less most
    use using used make making made get got go going help please want need task work working thing things here there
    what when where which who why how all any some new now just also than too very""".split()
)

# How strongly a pack name points at a task. The mode's own text still matters; this makes the shipped packs useful
# even when the owner writes a thin description.
PACK_HINTS = {
    "code": "code coding program programming script bug debug fix refactor implement feature test tests unit failing lint build compile repo repository git commit patch function method class module component frontend backend api endpoint database sql python typescript javascript react panel ui ux layout card modal button css tailwind styling workspace docstring rename pytest traceback exception error crash crashes",
    "web": "web search fetch source sources cite citation verify compare investigate article articles report evidence current latest news internet",
    "browser": "browser website page click login signin form",
    "brave": "brave gmail email inbox mail linkedin account twitter facebook instagram youtube calendar",
    "shell": "shell terminal command bash script process",
    "ssh": "ssh server remote deploy docker systemd logs backup host",
    "adb": "android phone adb device apk",
    "media": "image video pdf document vision audio",
    "author": "write draft essay post story copy rewrite prose blog letter",
    "selfedit": "selfedit self edit improve yourself own source modify edith",
    "delegate": "delegate crew agents parallel swarm worker",
    "recall": "remember memory recall",
    "schedule": "schedule later every morning reminder recurring",
    "pdf": "pdf document extract",
    "xlsx": "spreadsheet excel xlsx csv",
    "docx": "word document docx",
}
# A pack shared by many modes (web) must not outweigh the mode's own identity.
SHARED_PACKS = frozenset({"web", "shell", "delegate", "recall"})

MIN_SCORE = 6  # a single common word is not a task
MIN_HITS = 2
BACK_SCORE = 4  # leaving a custom mode for EDITH needs less: EDITH can do everything
SIGNAL_WEIGHT = 4  # each kind of code evidence below, for modes that work on code
SIGNALS = (
    re.compile(
        r"\b[\w.-]+\.(?:py|pyi|ts|tsx|js|jsx|mjs|rs|go|java|kt|rb|php|c|cc|cpp|h|hpp|cs|swift|css|scss|html|vue|svelte|"
        r"json|ya?ml|toml|sql|sh|ipynb)\b",
        re.I,
    ),  # a source file name
    re.compile(r"(?:^|\s)(?:~|\.{1,2})?/[\w.-]+/[\w./-]*"),  # a path
    re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b|\b\w+\(\)"),  # snake_case or call()
    re.compile(
        r"(?i:traceback|stack ?trace)|\b[A-Z][A-Za-z]*(?:Error|Exception)\b|\b(?:returns?|got|status|error|HTTP)\s+[45]\d\d\b"
    ),  # an error
    re.compile(r"(?i)\bhttps?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d+|/)"),  # a page of an app running here
)


def _stem(word: str) -> str:
    """Plural folding only: 'panels' -> 'panel', 'searches' -> 'search'. Leaves 'coding' and 'code' distinct."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ches", "shes", "xes", "zes", "sses")):
        return word[:-2]  # searches, fixes, classes; but renames -> rename, sources -> source, databases -> database
    if len(word) > 3 and word.endswith("s"):
        return word[:-1]
    return word


def _words(text: str) -> set[str]:
    return {_stem(w.lower()) for w in WORD.findall(text or "") if w.lower() not in STOP and len(w) >= 2}


def _add(profile: dict[str, int], text: str, weight: int) -> None:
    for word in _words(text):
        profile[word] = max(profile.get(word, 0), weight)


def _shared_names() -> set[str]:
    """Words in the built-in mode's name ("edith"): every mode is called "<Something> EDITH", so they say nothing."""
    return {w for m in modes.MODES.values() if m.is_builtin for w in _words(f"{m.name} {m.slug.replace('-', ' ')}")}


def profile_of(mode: AgentMode) -> dict[str, int]:
    """The words that describe a mode, with their weight. Built once per mode per call; tiny and cheap."""
    profile: dict[str, int] = {}
    _add(profile, f"{mode.name} {mode.slug.replace('-', ' ')}", 5)
    _add(profile, mode.description, 2)
    _add(profile, mode.instructions, 1)
    start = set(mode.packs_start or [])
    for pack in dict.fromkeys([*(mode.packs_start or []), *(mode.packs_allowed or [])]):
        hints = PACK_HINTS.get(pack)
        if not hints:
            continue
        # A pack the mode starts with describes it; one it only allows says less, and an allowed pack that many modes
        # share (web) says nothing: Coding EDITH allowing web must not make "latest news" a coding task.
        weight = (2 if pack in start else 1) - (1 if pack in SHARED_PACKS else 0)
        if weight > 0:
            _add(profile, hints, weight)
    for word in _shared_names():
        profile.pop(word, None)
    return profile


def _codes(mode: AgentMode) -> bool:
    return "code" in (mode.packs_start or [])


def _files(mode: AgentMode) -> bool:
    """Can this mode read and write files at all (the code pack, started or allowed)?"""
    return "code" in {*(mode.packs_start or []), *(mode.packs_allowed or [])}


def signals(text: str) -> int:
    """How many kinds of code evidence a message carries: a file name, a path, an identifier, an error."""
    return sum(1 for rx in SIGNALS if rx.search(text or ""))


def _score(mode: AgentMode, task: set[str], text: str) -> tuple[int, list[str]]:
    profile = profile_of(mode)
    hits = sorted(w for w in task if w in profile)
    score = sum(profile[w] for w in hits)
    if _codes(mode) and (n := signals(text)):
        score += SIGNAL_WEIGHT * n
        hits += ["code-signal"] * n
    return score, hits


def _named(mode: AgentMode, low: str) -> bool:
    names = {mode.name.lower(), mode.slug.lower(), mode.slug.replace("-", " ").lower()}
    return any(name and re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", low) for name in names)


def _back_to_edith(text: str, task: set[str], current: AgentMode) -> tuple[AgentMode | None, list[str]]:
    """In a custom mode, a task for what only EDITH has (your Brave, the phone, a server) goes back to EDITH. Never when
    the task carries code evidence and the mode works on code: "design this page" with a localhost URL is a UI change to
    code here, not browsing (chat 16 left Coding EDITH on the word "page")."""
    if _codes(current) and signals(text):
        return None, []
    edith = next((m for m in modes.MODES.values() if m.is_builtin and m.is_default), None) or next(
        (m for m in modes.MODES.values() if m.is_builtin), None
    )
    if edith is None:
        return None, []
    have = set(current.packs_start or []) | set(current.packs_allowed or [])
    away: dict[str, int] = {}
    for pack in [*(edith.packs_start or []), *(edith.packs_allowed or []), "brave"]:
        if pack not in have and (hints := PACK_HINTS.get(pack)):
            _add(away, hints, 2)
    hits = sorted(w for w in task if w in away)
    score = sum(away[w] for w in hits)
    here, _ = _score(current, task, text)
    if score >= BACK_SCORE and len(hits) >= MIN_HITS and here * 2 < score:
        return edith, hits[:8]
    return None, []


def choose(text: str, current: AgentMode | None = None) -> tuple[AgentMode | None, list[str]]:
    """The best custom mode for this task, or (None, []) when the default EDITH should stay. Zero tokens."""
    task = _words(text)
    if len(task) < 2:
        return None, []
    candidates = [m for m in modes.MODES.values() if not m.is_builtin]
    if not candidates:
        return None, []

    # A mode named in the task wins outright: "use Coding EDITH for this". Whole words only: "Ops" is not in "stops".
    low = (text or "").lower()
    for mode in candidates:
        if _named(mode, low):
            return mode, ["named"]

    if signals(text):
        # The task names files, paths, identifiers or errors: a mode that cannot touch files cannot do it.
        candidates = [m for m in candidates if _files(m)]
        if not candidates:
            return _back_to_edith(text, task, current) if current and not current.is_builtin else (None, [])
    scored = sorted(((*_score(mode, task, text), mode) for mode in candidates), key=lambda row: row[0], reverse=True)
    score, hits, best = scored[0]
    if score < MIN_SCORE or len(hits) < MIN_HITS:
        if current and not current.is_builtin:
            return _back_to_edith(text, task, current)
        return None, []
    if current and best.id == current.id:
        return None, []  # already there; nothing to switch

    # Never move away from a specialised mode that fits this task about as well: that is thrash, not routing.
    if current and not current.is_builtin and current.id != best.id:
        current_score, _ = _score(current, task, text)
        if current_score * 2 >= score:
            return None, []

    return best, hits[:8]
