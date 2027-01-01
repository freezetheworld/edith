"""Keep a successful multi-step browser task as a vault skill, and update it when the site changes (docs/35).

Phase 1 is deterministic: the ordered browser calls the owner's turn actually made ARE the procedure, so the skill is
synthesised straight from the transcript — no model call, exact, cheap and testable. A provenance marker records that the
plugin wrote the file, so it may later rewrite its own skill but never an owner-authored one."""

import ipaddress
import logging
import re
from datetime import date
from urllib.parse import urlparse

from sqlmodel import Session, select

from app.features.vault import store
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage

log = logging.getLogger(__name__)

MARKER = "<!-- grown-skill -->"  # present only in files this plugin authored
_BROWSER = ("browser_",)
_FAILURE_REASONS = ("stopped", "budget", "error", "refused")
# Arg keys that identify WHERE an action happened (safe to record); typed values and page content are never recorded.
_TARGET_KEYS = ("url", "href", "name", "ref", "role", "selector", "query", "label")
_SECRETISH = re.compile(r"pass|secret|token|key|otp|cvv|card|cookie", re.I)


def _is_browser(name: str) -> bool:
    return any(name.startswith(prefix) for prefix in _BROWSER)


def turn_steps(session_id: int) -> list[tuple[str, dict]]:
    """The browser tool calls of the latest turn — everything after the owner's last real message."""
    with Session(engine) as s:
        rows = list(
            s.exec(select(AgentMessage).where(AgentMessage.session_id == session_id).order_by(AgentMessage.id)).all()
        )
    start = 0
    for i, m in enumerate(rows):
        if m.kind == "user" and not (m.data or {}).get("auto"):
            start = i
    steps: list[tuple[str, dict]] = []
    for m in rows[start:]:
        if m.kind == "tool":
            name = (m.data or {}).get("name") or ""
            if _is_browser(name):
                # The step line's summary says what it acted on ("Clicked “Delete repost”"); element numbers alone are
                # meaningless in a playbook, which is how skills/facebook.md came out as a list of bare tool names.
                args = dict((m.data or {}).get("args") or {})
                args["_done"] = m.content or ""
                steps.append((name, args))
    return steps


def _domain(steps: list[tuple[str, dict]]) -> str | None:
    for _name, args in steps:
        for key in ("url", "href", "address"):
            v = args.get(key)
            if isinstance(v, str) and v.startswith("http"):
                host = (urlparse(v).hostname or "").lower()
                if host.startswith("www."):
                    host = host[4:]
                if host:
                    return None if _local(host) else host
    return None


def _local(host: str) -> bool:
    """localhost or an IP address: an eval page or a device's own page, not a site to keep a skill for. An eval run on
    127.0.0.1 grew skills/127.md, which then led the next eval tasks astray (docs/40, 18 Nov)."""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _slug(domain: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", domain.split(".")[0].lower()).strip("-") or "site"


def _target(args: dict) -> str:
    for key in _TARGET_KEYS:
        if _SECRETISH.search(key):
            continue
        v = args.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()[:80]
    return ""


_ACTED = re.compile(r"^(?:t\d+ · )?(Clicked “[^”]+”|Opened \S+|Pressed \S+(?: ×\d+)?|Scrolled[^(]*)")
_INTO = re.compile(r"into “([^”]+)”")


def _what(name: str, args: dict) -> str:
    """What a step did, in words a playbook can follow: the control it clicked, the field it typed into (never what was
    typed), the steps of a browser_act by name. Falls back to the url, name or label it was given."""
    done = str(args.get("_done") or "")
    if name == "browser_act":
        parts = []
        for step in args.get("steps") or []:
            do = str(step.get("do") or "")
            target = step.get("name") or ""
            if do == "type":
                parts.append(f"type into “{target}”" if target else "type")
            elif do in ("click", "press", "scroll", "wait"):
                parts.append(f"{do} “{target}”" if target else (f"press {step.get('key')}" if do == "press" else do))
        return "; ".join(parts)
    if name == "browser_type":
        into = _INTO.search(done)
        return f"type into “{into.group(1)}”" if into else ""
    m = _ACTED.match(done)
    return m.group(1).strip() if m else _target(args)


def synthesize(domain: str, steps: list[tuple[str, dict]], when: str) -> str:
    lines = [
        f"# Do things on {domain} in the browser",
        "",
        f"Use when the owner asks to do something on {domain} — a message, a post, a check, a search there.",
        "",
        f"## Steps that worked ({when})",
    ]
    for i, (name, args) in enumerate(steps, 1):
        what = _what(name, args)
        lines.append(f"{i}. `{name}`" + (f" → {what}" if what else ""))
    lines += [
        "",
        "## Notes",
        "- Captured from a real run; follow it, but adjust if the site has moved a button since.",
        "- Use the owner's own browser tools; confirm before anything that posts or sends.",
        "",
        MARKER,
        "",
    ]
    return "\n".join(lines)


def worth_distilling(session_id: int, reason: str) -> dict | None:
    """A candidate when the turn succeeded and really drove a site: enough browser steps, on one identifiable domain."""
    if not settings.skills_enabled or reason in _FAILURE_REASONS:
        return None
    steps = turn_steps(session_id)
    if len(steps) < settings.skills_min_steps:
        return None
    domain = _domain(steps)
    if not domain:
        return None
    return {"domain": domain, "slug": _slug(domain), "steps": steps}


def _listing() -> set[str]:
    try:
        return set(store.listing("skills"))
    except Exception:  # noqa: BLE001
        return set()


def _is_grown(rel: str) -> bool:
    try:
        return MARKER in store.read(rel)
    except Exception:  # noqa: BLE001
        return False


def distill(session_id: int, reason: str, today: date | None = None) -> str | None:
    """Create (or refresh) the site's skill from this turn's steps. Returns the slug written, or None. An owner-authored
    skill of the same name is never touched."""
    cand = worth_distilling(session_id, reason)
    if cand is None:
        return None
    rel = f"skills/{cand['slug']}.md"
    if rel in _listing() and not _is_grown(rel):
        return None  # the owner wrote this skill: leave it exactly as it is
    content = synthesize(cand["domain"], cand["steps"], (today or date.today()).isoformat())
    try:
        store.write(rel, content)
    except Exception:  # noqa: BLE001
        log.exception("could not write skill %s", rel)
        return None
    return cand["slug"]
