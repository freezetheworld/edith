"""Critic loop: when switched on for a chat (/critic on), a second look at the final answer before it stands.

The answer and the request go to the chat's model with a reviewer's brief. If the review finds real problems the agent is
sent back to fix them (once per request). The on/off switch is a `setting` event in the chat's own log.
"""

from collections.abc import Awaitable, Callable

from app.agent.adapters.store_sql import SqlStore
from app.agent.adapters.tools_registry import detached
from app.agent.commands import Result, command
from app.core import Continue, Event, Store
from app.providers import client as providers

BRIEF = (
    "You review an AI assistant's final answer to a request. Check that it does what was asked, is correct and complete, "
    "and does not claim things it did not do. Reply with exactly OK if it is good. Otherwise reply with at most 5 short bullet "
    "points naming concrete problems and nothing else."
)
Ask = Callable[[int, str], Awaitable[str]]  # (session, prompt) -> the reviewer's reply


def enabled(events: list[Event]) -> bool:
    on = False
    for e in events:
        if e.type == "setting" and "critic" in e.data:
            on = bool(e.data["critic"])
    return on


async def ask_model(session: int, prompt: str) -> str:
    agent = detached(session)
    return await providers.chat(
        [{"role": "system", "content": BRIEF}, {"role": "user", "content": prompt}],
        agent.provider_id,
        agent.model,
        0.0,
        session_id=session,
        purpose="critic",
    )


def install(scope, store: Store, ask: Ask = ask_model) -> None:
    reviewed: set[int] = set()

    def reset(e: Event) -> None:
        if not e.data.get("auto"):
            reviewed.discard(e.session)

    async def review(e: Event):
        if e.data["reason"] != "answered" or e.data.get("continued") or e.session in reviewed:
            return None
        events = store.read(e.session)
        last = next((x for x in reversed(events) if x.type == "input" and not x.data.get("auto")), None)
        if last and last.data.get("quick"):
            return None  # a quick turn is deliberately cheap: no second model call
        if not enabled(events):
            return None
        request = next(
            (x.data.get("text", "") for x in reversed(events) if x.type == "input" and not x.data.get("auto")), ""
        )
        answer = next(
            (x.data.get("content", "") for x in reversed(events) if x.type == "model.reply" and x.data.get("content")),
            "",
        )
        if not answer:
            return None
        reviewed.add(e.session)
        try:
            verdict = (await ask(e.session, f"REQUEST:\n{request[:3000]}\n\nANSWER:\n{answer[:6000]}")).strip()
        except Exception:  # a reviewer that cannot be reached never blocks the answer
            return None
        if not verdict or verdict.upper().startswith("OK"):
            return None
        return Continue(
            f"A reviewer checked your answer and found problems:\n{verdict[:1500]}\n\n"
            "Fix what is really wrong, or say briefly why it is not a problem, then give the final answer.",
            {"critic": True, "display": "Reviewing the answer…"},
        )

    scope.on("input", reset)
    scope.on("turn.end", review, timeout=120)


@command(
    "critic",
    "/critic on|off",
    "Have a second look at each final answer before it stands (costs one extra model call).",
    group="Plan & goals",
    running=True,
)
def critic_command(session, agent, args):
    word = args.lower()
    if word not in ("on", "off"):
        state = "on" if enabled(SqlStore().read(agent.id)) else "off"
        return Result(notice=f"Critic is {state}. Use /critic on or /critic off.")
    SqlStore().append(Event("setting", agent.id, {"critic": word == "on"}))
    return Result(notice=f"Critic {word}." + (" Final answers get a review before they stand." if word == "on" else ""))


def setup(scope) -> None:
    """The critic plugin, recording its reviews in the host's event store."""
    install(scope, scope.service("store"))
