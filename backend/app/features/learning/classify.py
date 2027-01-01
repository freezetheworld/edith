"""One class and one signature per failed result. No model, no guesses about what the owner meant.

A signature is class + tool + normalized target: the domain for web work, the command's first word for shells, and
nothing for file paths and ids. That is what lets two chats be compared without keeping their content.
"""

import re
from urllib.parse import urlparse

TIMEOUT = re.compile(r"timed? out|timeout|took too long", re.I)
MISSING = re.compile(r"not found|no such|is not a file|no matches|does not exist|404", re.I)
BLOCKED = re.compile(r"refus|not allowed|blocked|outside the (vault|workspace)|protected|denied|forbidden|40[13]", re.I)
BAD_ARGS = re.compile(r"invalid|expected .*(argument|value)|argument .*required|missing .*argument|parameter", re.I)
QUOTA = re.compile(r"quota|rate limit|usage limit|too many requests|429", re.I)
CRASH = re.compile(r"^That failed:|traceback|exception\b", re.I)
WEB = ("web_fetch", "web_search", "browser_")


def is_web(name: str) -> bool:
    return name.startswith(WEB)


def domain_of(args: dict) -> str:
    for key in ("url", "host", "domain"):
        value = str(args.get(key) or "").strip()
        if value:
            parsed = urlparse(value if "://" in value else f"http://{value}")
            return (parsed.hostname or "").lower()
    return ""


def target_of(name: str, args: dict) -> str:
    if is_web(name):
        return domain_of(args)
    if name in ("shell_run", "code_run", "proc_start"):
        words = str(args.get("command") or "").strip().split()
        return words[0] if words else ""
    return ""  # paths and ids stay out of the signature on purpose


def classify(data: dict) -> tuple[str, str]:
    """(class, signature) for one tool.result event."""
    name = str(data.get("name") or "")
    text = str(data.get("text") or "")
    if data.get("status") == "denied":
        failure = "denied"
    elif TIMEOUT.search(text):
        failure = "timeout"
    elif QUOTA.search(text):
        failure = "quota"
    elif CRASH.search(text):
        failure = "crash"
    elif MISSING.search(text):
        failure = "missing"
    elif BAD_ARGS.search(text):
        failure = "bad_args"
    elif BLOCKED.search(text):
        failure = "blocked"
    elif not text.strip():
        failure = "empty"
    else:
        failure = "unknown"
    return failure, f"{failure}:{name}:{target_of(name, data.get('args') or {})}"


def trigger_matches(trigger: dict, *, text: str = "", tool: str = "", args: dict | None = None, failure: str = "", signature: str = "") -> bool:
    """The closed trigger schema. Never free regex: a lesson cannot decide what it matches."""
    on = trigger.get("on")
    if on == "input":
        words = [str(w).lower() for w in trigger.get("keywords") or [] if str(w).strip()]
        return bool(words) and any(w in (text or "").lower() for w in words)
    if on == "tool":
        if tool != trigger.get("tool"):
            return False
        contains = str(trigger.get("arg_contains") or "").strip().lower()
        return not contains or contains in str(args or {}).lower()
    if on == "failure":
        if failure != trigger.get("signature_class"):
            return False
        if trigger.get("tool") and tool != trigger["tool"]:
            return False
        domain = str(trigger.get("domain") or "").lower()
        return not domain or signature.endswith(f":{domain}")
    return False
