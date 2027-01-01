"""Deliver lessons at the moment they apply, and count what happened next.

A delivered lesson becomes a `lesson.note` event holding the exact words the model saw, folded onto the latest user or
tool message. Old chats replay exactly as they were sent, and later edits cannot rewrite history. Lessons advise; they
can never change tool arguments or permissions.
"""

from app.agent import context
from app.core import Event
from app.features.learning import store
from app.features.learning.classify import trigger_matches
from app.foundation.config import settings


@context.section("lessons", 25)
def lessons_section(session, agent) -> str:
    text = store.standing_text()
    return f"## Lessons from your owner (follow these)\n{text}" if text else ""


def _note(lesson, *, withheld: bool) -> str:
    if lesson.state == "candidate":
        kind = "Lesson candidate (advice only; not proven yet)"
    elif lesson.state == "trial":
        kind = "Lesson on trial (apply it if it fits)"
    else:
        kind = "Lesson from your owner"
    return f"[{kind}] {store.text_of(lesson)}"


def deliver(session: int, store_: object, turn, *, text: str = "", tool: str = "", args: dict | None = None, failure: str = "", signature: str = "") -> list[int]:
    """Offer matching lessons as notes, up to the per-turn budget. Returns the ids delivered (not withheld)."""
    if turn.notes >= settings.learn_per_turn:
        return []
    delivered: list[int] = []
    for lesson in store.deliverable():
        trigger = lesson.trigger or {}
        if trigger.get("on") == "always" or lesson.id in turn.delivered or lesson.id in turn.withheld:
            continue  # always-rules live in the prompt; one delivery per lesson per turn
        if not trigger_matches(trigger, text=text, tool=tool, args=args, failure=failure, signature=signature):
            continue
        if turn.notes >= settings.learn_per_turn:
            break
        holdback = (
            lesson.origin == "review"
            and lesson.state == "trial"
            and not lesson.locked
            and (lesson.applied + lesson.withheld + 1) % settings.learn_holdback == 0
        )
        if holdback:
            store.record_application(lesson, withheld=True)
            turn.withheld.append(lesson.id)
            store_.append(Event("lesson.withheld", session, {"lesson_id": lesson.id, "why": "holdback"}))
            continue
        note = _note(lesson, withheld=False)
        store_.append(Event("lesson.note", session, {"lesson_id": lesson.id, "text": note, "signature": signature}))
        store.record_application(lesson)
        turn.delivered.append(lesson.id)
        turn.notes += 1
        delivered.append(lesson.id)
    return delivered
