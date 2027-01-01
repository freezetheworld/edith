"""How each plugin is described to the person, and which ones they have switched off (kept across restarts)."""

import json
import logging
import os
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, select

from app.features import manifest
from app.foundation.db import engine
from app.foundation.models import AgentSession, Meta

log = logging.getLogger("agent.plugins")

OFF_KEY = "plugins_off"
ON_KEY = "plugins_on"  # extensions the owner switched on (docs/53 Phase 3); every other extension starts off


@dataclass(frozen=True)
class About:
    title: str
    summary: str
    group: str
    caution: str = ""  # what you give up by switching it off, shown before it happens


GROUPS = manifest.GROUPS  # the order the Plugins page shows them in
CORE, GUARD, MEMORY, CHAT, TOOLS = GROUPS


def about(name: str) -> About:
    """What a plugin is, from its FEATURE.toml (app/features/manifest.py): the one place a plugin is declared."""
    if (spec := manifest.by_name(name)) is not None:
        return About(spec.title, spec.summary, spec.group, spec.caution)
    return About(name, "", TOOLS if name.startswith("tools.") else CHAT)


def _names(key: str) -> set[str]:
    try:
        with Session(engine) as s:
            row = s.get(Meta, key)
    except SQLAlchemyError as exc:  # no database yet: nothing can have been switched
        log.warning("could not read %s: %r", key, exc)
        return set()
    return set(json.loads(row.value)) if row and row.value else set()


def _store(key: str, names: set[str]) -> None:
    with Session(engine) as s:
        row = s.get(Meta, key) or Meta(key=key)
        row.value = json.dumps(sorted(names))
        s.add(row)
        s.commit()


def extensions() -> set[str]:
    """Extension-tier plugins. SANCTUARY_EXTENSIONS=all treats them as core (the tests, and anyone who wants everything)."""
    if os.environ.get("SANCTUARY_EXTENSIONS", "") == "all":
        return set()
    return {spec.name for spec in manifest.plugins() if spec.tier == "extension"}


def _used_before() -> bool:
    with Session(engine) as s:
        return s.get(Meta, ON_KEY) is None and s.exec(select(AgentSession.id).limit(1)).first() is not None


def _carry_over() -> None:
    """An install that predates tiers (chats, but no `plugins_on` yet) was running every extension it had not switched
    off: write that down once, so upgrading turns nothing off (docs/55). A fresh install has no chats and is left alone."""
    try:
        if not _used_before():
            return
    except SQLAlchemyError:
        return
    kept = extensions() - _names(OFF_KEY)
    _store(ON_KEY, kept)
    log.info("upgraded install: kept extensions on: %s", sorted(kept))


def switched_off() -> set[str]:
    """What you switched off, plus every extension you never switched on."""
    _carry_over()
    return _names(OFF_KEY) | (extensions() - _names(ON_KEY))


def remember(name: str, off: bool) -> None:
    offs = _names(OFF_KEY)
    _store(OFF_KEY, offs | {name} if off else offs - {name})
    if name in extensions():
        ons = _names(ON_KEY)
        _store(ON_KEY, ons - {name} if off else ons | {name})
