"""The learning plugin: record incidents, nudge the habit, deliver lessons, count outcomes, run the reviewer.

No model runs inside a turn. The reviewer is one tool-free call per incident group, only after the idle window, and only
when the plugin is switched on. Switching it off stops its background tick because the tick is a plugin effect.
"""

import asyncio
import logging

from app.core import Event
from app.features.learning import apply, incidents, review, store
from app.features.learning.apply import lessons_section  # noqa: F401  (registers the prompt section)
from app.features.learning.classify import classify
from app.foundation.config import settings

log = logging.getLogger("ext.learning")

TICK_S = 60
HABIT = (
    "[Habit] This reads like a correction or a lasting instruction. If it matters in every conversation, save it as a "
    "fact with remember (scope=owner for the owner's preferences, scope=environment for this setup); if it is about one "
    "kind of work, update or write the vault skill for it instead."
)


def install(scope, store_) -> None:
    turns: dict[int, incidents.Turn] = {}
    seen: dict[int, int] = {}

    def turn_of(e: Event) -> incidents.Turn:
        return turns.setdefault(e.session, incidents.Turn())

    def started(e: Event) -> None:
        turns[e.session] = incidents.Turn()
        events = store_.read(e.session)
        last = next((x for x in reversed(events) if x.type == "input"), None)
        if last is None or last.id == seen.get(e.session) or last.data.get("auto"):
            return
        seen[e.session] = last.id
        text = str(last.data.get("text") or "")
        if incidents.correction_signal(text):
            incidents.correction(e.session, text)
            store_.append(Event("habit.note", e.session, {"text": HABIT}))
        apply.deliver(e.session, store_, turn_of(e), text=text)

    def result(e: Event) -> None:
        turn = turn_of(e)
        data = e.data
        ok = data.get("ok", True)
        failure, signature = classify(data)
        if not ok:
            incidents.failure(e.session, data, turn)
        before, withheld_before = list(turn.delivered), list(turn.withheld)
        apply.deliver(
            e.session,
            store_,
            turn,
            tool=str(data.get("name") or ""),
            args=data.get("args") or {},
            failure="" if ok else failure,
            signature="" if ok else signature,
        )
        if not ok:  # only lessons delivered before this failure can recur on it; its own note is not evidence against it
            store.record_recurrence(before, signature)
            store.record_withheld_recurrence(withheld_before, signature)

    def ended(e: Event) -> None:
        incidents.turn_ended(e.session, str(e.data.get("reason") or ""))
        turns.pop(e.session, None)

    scope.on("turn.start", started)
    scope.on("tool.result", result)
    scope.on("turn.end", ended)

    async def tick() -> None:
        while True:
            try:
                await review.review_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # the reviewer must never take a turn or the server down
                log.exception("learning tick failed")
            await asyncio.sleep(TICK_S)

    def start():
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # built in a test or a sync context: no background work, tests call review directly
            return None
        if not settings.learn_enabled:
            return None
        task = loop.create_task(tick())
        return lambda: task.cancel()

    if hasattr(scope, "effect"):  # a plain Bus in tests has no effects; the reviewer is called directly there
        scope.effect(start)


def setup(scope) -> None:
    """The learning plugin, reading turns from the host's event store."""
    install(scope, scope.service("store"))
