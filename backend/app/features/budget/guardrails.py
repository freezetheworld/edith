"""Token ceilings per chat and per day, from settings. A warning at 80%. They warn by default and stop the run only if asked to.

With guardrail_blocks, the step that crosses a ceiling ends the turn with a handoff (so the work so far is written down),
and a turn started once a ceiling is already reached stops before its first model call, saying which ceiling and when it
resets: asking for "continue" again must not spend more tokens on yet another handoff."""

from datetime import UTC, datetime, timedelta

from app.agent.adapters import rows
from app.core import Event
from app.foundation.config import settings
from app.providers import client as providers

WARN_AT = 0.8


def install(scope) -> None:
    warned: set[tuple] = set()

    def check(session: int, data: dict, label: str, used: int, ceiling: int, scope_tuple: tuple) -> None:
        if not ceiling or used < ceiling * WARN_AT:
            return
        full = used >= ceiling
        mark = (*scope_tuple, label, full)
        if mark not in warned:
            warned.add(mark)
            rows.add(
                session,
                "notice",
                f"{label}: {used:,} of {ceiling:,} tokens used{' (ceiling reached)' if full else ''}.",
            )
        if full and settings.guardrail_blocks:
            data["stop_budget"] = True

    def on_step_end(e: Event) -> Event:
        today = datetime.now(UTC).date()
        if settings.chat_token_ceiling:  # an unset ceiling costs no query
            used = providers.tokens_used(e.session)
            check(e.session, e.data, "This chat", used, settings.chat_token_ceiling, (e.session,))
        if settings.daily_token_ceiling:
            check(e.session, e.data, "Today", providers.tokens_today(), settings.daily_token_ceiling, (today,))
        return e

    def on_step_start(e: Event) -> Event:
        if not settings.guardrail_blocks:
            return e
        if settings.daily_token_ceiling and (used := providers.tokens_today()) >= settings.daily_token_ceiling:
            now = datetime.now(UTC)
            left = int(
                (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1) - now).total_seconds() // 60
            )
            e.data["halt"] = (
                f"Today's token ceiling is reached ({used:,} of {settings.daily_token_ceiling:,}), so EDITH did not start. "
                f"It resets at 00:00 UTC, in {left // 60} h {left % 60} min, or raise SANCTUARY_DAILY_TOKEN_CEILING in "
                "backend/.env."
            )
        elif settings.chat_token_ceiling and (used := providers.tokens_used(e.session)) >= settings.chat_token_ceiling:
            e.data["halt"] = (
                f"This chat's token ceiling is reached ({used:,} of {settings.chat_token_ceiling:,}), so EDITH did not "
                "start. Continue in a new chat, or raise SANCTUARY_CHAT_TOKEN_CEILING in backend/.env."
            )
        return e

    scope.on("step.end", on_step_end, phase="rewrite")
    scope.on("step.start", on_step_start, phase="rewrite")
