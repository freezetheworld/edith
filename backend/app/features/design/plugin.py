"""The Design plugin. While it is on: a lead turn of a mission whose connected Design node holds images Claude has not
seen starts with a line telling Claude to look (orchestra spawn.LEAD_CONTEXT), and at start-up the images of missions
that were deleted are removed, so a deleted mission's references never linger on disk."""

import asyncio

from app.features.design import store
from app.features.orchestra import spawn


async def _sweep(_event) -> None:
    await asyncio.to_thread(store.sweep)


def install(scope) -> None:
    spawn.LEAD_CONTEXT.append(store.lead_note)
    scope.add(lambda: spawn.LEAD_CONTEXT.remove(store.lead_note) if store.lead_note in spawn.LEAD_CONTEXT else None)
    scope.on("app.start", _sweep)
