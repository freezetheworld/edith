"""Runs agent turns one at a time (they share one browser). Handles stop requests and approvals from the dashboard."""

import asyncio
import concurrent.futures
import contextlib
import faulthandler
import functools
import logging
import signal

from sqlmodel import Session, select

from app import wiring
from app.agent import live_bus as bus
from app.agent import owners, plugin_catalog, scheduler
from app.agent.adapters import mailbox
from app.agent.adapters import rows as loop
from app.agent.adapters.model_providers import ProviderModel
from app.agent.adapters.projection import PARTIAL
from app.agent.adapters.store_sql import SqlStore
from app.agent.adapters.tools_registry import LEASE, RegistryTools, detached
from app.agent.registry import PROFILES
from app.agent.serialize import announce_message, announce_session
from app.agent.types import RUNNING_CHAT
from app.core import Bus, Kernel, hand_off, run_turn
from app.features.browser.engine import browser
from app.features.budget import budget
from app.features.packs import mcp
from app.features.shell import py_and_proc as execute
from app.features.terminals import recorder
from app.foundation.config import settings
from app.foundation.db import engine
from app.foundation.models import AgentMessage, AgentSession

log = logging.getLogger("runner")
_queue: asyncio.Queue[int] | None = None  # created in start(): it belongs to the running event loop
_queued: set[int] = set()
_stop: set[int] = set()
_tasks: dict[int, asyncio.Task] = {}  # the turn running for each chat, so Stop can cancel it mid-call
_approvals: dict[int, asyncio.Future[bool]] = {}  # approval message id -> decision
_workers: list[asyncio.Task] = []  # several turns can run at once (see settings.max_parallel_turns)
_active: set[int] = set()  # chats whose turn is running right now
_scheduler: asyncio.Task | None = None
_mcp: asyncio.Task | None = None
_watchdog: asyncio.Task | None = None


_rerun: set[int] = set()  # messages that arrived while a turn was in flight
_redirect: set[int] = set()  # chats whose running step is being cut so a message can take over


def on_loop(fn):
    """Run a runner entry point on the event loop's thread, whoever calls it.

    Routes are plain `def` handlers, so FastAPI runs them in a worker thread. The runner's state (the queue, the
    approval futures, the turn tasks) belongs to the event loop and is not thread-safe: calling `put_nowait`,
    `set_result` or `cancel` from another thread does not wake the loop (a message or approval could sit until the
    next 15 s ping) and races `_finish`. Hopping onto the loop serialises every change; the caller still gets the
    return value."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        target = bus.loop()
        if target is None or not target.is_running():
            return fn(*args, **kwargs)
        try:
            here = asyncio.get_running_loop()
        except RuntimeError:
            here = None
        if here is target:
            return fn(*args, **kwargs)
        done: concurrent.futures.Future = concurrent.futures.Future()

        def run() -> None:
            try:
                done.set_result(fn(*args, **kwargs))
            except BaseException as exc:  # noqa: BLE001 - handed back to the calling thread
                done.set_exception(exc)

        target.call_soon_threadsafe(run)
        return done.result(timeout=30)

    return wrapper


@on_loop
def decline_pending(session_id: int) -> bool:
    """A new message supersedes any approval the session is still waiting on. True if one was cancelled."""
    cancelled = False
    for message_id, future in list(_approvals.items()):
        if not future.done() and _belongs(message_id, session_id):
            future.set_result(False)
            cancelled = True
    return cancelled


@on_loop
def submit(session_id: int) -> None:
    if session_id in _queued:
        _rerun.add(session_id)
        if decline_pending(session_id):  # say so: the card vanishing silently looked like a bug
            loop.add(session_id, "notice", "Your message cancelled the pending approval.")
        return
    if session_id not in _queued:
        full = len(_active) + _queue.qsize() >= settings.max_parallel_turns
        if full:  # every slot is taken: say so, or a waiting chat looks stuck
            loop.add(
                session_id,
                "notice",
                f"{len(_active)} chats are already running; this one starts as soon as one finishes.",
            )
        _stop.discard(session_id)  # a Stop pressed while nothing ran must not end this new turn
        _queued.add(session_id)
        owners.claim(session_id)
        loop.set_status(session_id, "running")
        _queue.put_nowait(session_id)


@on_loop
def mail(session_id: int, lane: str) -> None:
    """The person wrote while the chat was working; the row is already stored as pending (see adapters/mailbox)."""
    if session_id not in _queued:  # the turn ended in the meantime: this simply starts the next one
        mailbox.deliver(session_id, plain=True)
        submit(session_id)
        return
    if decline_pending(session_id):
        loop.add(session_id, "notice", "Your message replaced the pending approval.")
    if lane == "redirect":
        cut(session_id)


@on_loop
def cut(session_id: int) -> None:
    """Cancel the step in flight (a model call or a tool); the pending messages are handed over and the turn restarts."""
    task = _tasks.get(session_id)
    if task and not task.done():
        _redirect.add(session_id)
        task.cancel()


@on_loop
def stop(session_id: int) -> None:
    live = session_id in _queued or session_id in _tasks or session_id in PARENTS
    if live:  # only a turn that exists can be stopped; a leftover flag would kill the next one
        _stop.add(session_id)
    with Session(engine) as s:  # stopping also pauses a running goal, or it would start again
        agent = s.get(AgentSession, session_id)
        if agent and agent.goal_state == "active":
            agent.goal_state = "paused"
            s.add(agent)
            s.commit()
            s.refresh(agent)
            announce_session(agent)
        waiting = bool(agent and agent.status == "waiting" and not live)
    if waiting:  # a chat waiting on your answer has no turn to stop: Stop simply ends the wait
        loop.set_status(session_id, "idle")
    for message_id, future in list(_approvals.items()):  # unblock a waiting approval as "declined"
        if not future.done() and _belongs(message_id, session_id):
            future.set_result(False)
    if task := _tasks.get(session_id):  # and interrupt whatever the turn is doing right now: a model call, a tool, a wait
        task.cancel()


def _belongs(message_id: int, session_id: int) -> bool:
    with Session(engine) as s:
        row = s.get(AgentMessage, message_id)
        return bool(row and row.session_id == session_id)


@on_loop
def decide(message_id: int, approved: bool) -> bool:
    future = _approvals.get(message_id)
    if not future or future.done():
        return False
    future.set_result(approved)
    return True


PARENTS: dict[int, tuple[int, str]] = {}  # delegated chat -> (the chat that started it, who it is) while its task runs


async def _approve(session_id: int, what: str) -> bool:
    """Ask the person. A delegated agent's request is shown in its own chat AND in the chat that started it, so it is never
    stuck in a chat nobody is looking at; answering either one answers both."""
    row = loop.add(session_id, "approval", what, {"state": "pending"})
    future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
    _approvals[row.id] = future
    cards = [row]
    if link := PARENTS.get(session_id):
        parent_id, who = link
        mirror = loop.add(parent_id, "approval", f"{who} asks: {what}", {"state": "pending", "from_chat": session_id})
        _approvals[mirror.id] = future
        cards.append(mirror)
    allowed = False
    try:
        allowed = await future
    finally:  # also when the turn is cancelled mid-wait: the card must never stay "pending" in the database
        for card in cards:
            _approvals.pop(card.id, None)
        for card in cards:
            with Session(engine) as s:
                saved = s.get(AgentMessage, card.id)
                if saved:
                    saved.data = {**saved.data, "state": "approved" if allowed else "declined"}
                    s.add(saved)
                    s.commit()
                    s.refresh(saved)
                    announce_message(saved)
    return allowed


_kernel: Kernel | None = None


def get_kernel() -> Kernel:
    """Every extension on one kernel, built on first use (so tests and the server share the same wiring)."""
    global _kernel
    if _kernel is None:
        _kernel = wiring.build_kernel(_approve)
        known = {row["name"]: row["required"] for row in _kernel.status()}
        for name in plugin_catalog.switched_off():  # what you switched off stays off
            if known.get(name) is False:
                _kernel.unmount(name)
    return wiring.take_over(_kernel)  # a kernel built beside it (tests) may have taken the registries


def _get_bus() -> Bus:
    return get_kernel().bus


def _step_limit(profile, quick: bool = False) -> int:
    from app.agent import modes

    return modes.step_limit(profile, quick)


def _quick(store, session_id: int) -> bool:
    """True when the latest real message is a /quick task, so this turn gets the smaller ceiling."""
    events = store.read(session_id)
    last = next((e for e in reversed(events) if e.type == "input" and not e.data.get("auto")), None)
    return bool(last and last.data.get("quick"))


def _browser_lead(agent: AgentSession) -> tuple[int, str] | None:
    """For an Auto chat that has used the browser: the usable provider serving settings.browser_model, asked first with
    failover kept. Long browser tasks on deepseek-v4.1-flash looped and lost track where glm-5.3 did not (docs/37)."""
    if agent.provider_id or agent.model or not settings.browser_model:
        return None
    from app.foundation.models import Provider
    from app.providers import client as providers

    with Session(engine) as s:
        recent = s.exec(
            select(AgentMessage).where(AgentMessage.session_id == agent.id, AgentMessage.kind == "tool").order_by(AgentMessage.id.desc()).limit(300)
        ).all()
        if not any(str((m.data or {}).get("name") or "").startswith("browser_") for m in recent):
            return None
        usable = [p for p in s.exec(select(Provider).order_by(Provider.id)).all() if providers._usable(p)]
    for p in usable:
        if p.default_model == settings.browser_model:
            return p.id, settings.browser_model
    # The provider defaulting to it is resting (Z.ai after a 429, chat 127): another that serves it does as well (docs/37).
    unlisted = []
    for p in usable:
        cached = providers._models_cache.get((p.id, p.base_url))
        if cached is None:
            unlisted.append(p)
        elif settings.browser_model in (cached[1].get("models") or []):
            return p.id, settings.browser_model
    if unlisted and not _listing:  # learn their lists in the background; the next turn can use them
        with contextlib.suppress(RuntimeError):
            task = asyncio.get_running_loop().create_task(providers.models_for_all(unlisted))
            _listing.add(task)
            task.add_done_callback(_listing.discard)
    return None


_listing: set[asyncio.Task] = set()  # a model-list refresh in flight, held so it is not garbage-collected


def _model(agent: AgentSession, profile) -> ProviderModel:
    from app.agent import modes

    prefer = "free" if settings.cheap_mode else (profile.tier if profile else "") or "paid"
    mode = modes.for_session(agent)
    reasoning, temperature = getattr(agent, "reasoning", ""), mode.temperature if mode else None
    if lead := _browser_lead(agent):
        return ProviderModel(lead[0], lead[1], session_id=agent.id, prefer=prefer, reasoning=reasoning, temperature=temperature, soft=True)
    return ProviderModel(agent.provider_id, agent.model, session_id=agent.id, prefer=prefer, reasoning=reasoning, temperature=temperature)


async def write_handoff(session_id: int) -> bool:
    """A run was cut off by the clock: one tool-free call so it reports what it found. False when none came back."""
    agent = detached(session_id)
    return await hand_off(
        session_id,
        model=_model(agent, PROFILES.get(agent.profile)),
        store=SqlStore(),
        bus=_get_bus(),
        instruction=budget.HANDOFF,
        call_timeout=settings.model_call_timeout,
    )


async def _run_with_goal(session_id: int) -> None:
    """One run of the agent core for this chat. Goals keep it going through the goal extension's turn.end hook."""
    recorder.chat.set(session_id)  # the Terminals panel: commands this run starts belong to this chat
    RUNNING_CHAT.set(session_id)  # the code tools: a child in a worktree is found even on a queue worker (see workspace.root)
    agent = detached(session_id)
    store = SqlStore()
    quick = _quick(store, session_id)
    profile = PROFILES.get(agent.profile)
    if profile is None:  # its mode/agent file was deleted: keep the chat usable on EDITH
        agent = agent.model_copy(update={"profile": "assistant"})
        profile = PROFILES["assistant"]
    await run_turn(
        session_id,
        model=_model(agent, profile),
        store=store,
        tools=RegistryTools(agent, store),
        bus=_get_bus(),
        should_stop=lambda: session_id in _stop,
        max_steps=_step_limit(profile, quick),
        call_timeout=settings.model_call_timeout,
    )


def seal_if_full(session_id: int) -> bool:
    """After a turn: a chat past its billable ceiling is sealed. The handoff stays readable; new messages are refused."""
    from app.providers import client as providers

    ceiling = settings.chat_token_ceiling
    if not ceiling or providers.tokens_used(session_id) < ceiling:
        return False
    with Session(engine) as s:
        agent = s.get(AgentSession, session_id)
        if not agent or agent.sealed or agent.status == "waiting":
            return False
        agent.sealed = True
        s.add(agent)
        s.add(
            AgentMessage(
                session_id=session_id,
                kind="notice",
                content="This chat reached its token ceiling and is sealed. The handoff above is the state; start a fresh chat to continue.",
            )
        )
        s.commit()
        s.refresh(agent)
    announce_session(agent)
    return True


async def _finish(session_id: int, queue: asyncio.Queue[int]) -> bool:
    """Bookkeeping after a turn. True when the chat must run again because a message landed mid-turn."""
    stopped = session_id in _stop
    _stop.discard(session_id)
    if mailbox.pending(session_id):  # words that arrived as the turn ended
        mailbox.deliver(session_id, plain=True)
        if not stopped:
            _rerun.add(session_id)
    if session_id in _rerun:
        _rerun.discard(session_id)
        queue.put_nowait(session_id)
        return True
    _queued.discard(session_id)
    owners.release(session_id)
    with Session(engine) as s:
        agent = s.get(AgentSession, session_id)
        waiting = agent and agent.status == "waiting"
    if not waiting and agent:
        loop.set_status(session_id, "idle")
        seal_if_full(session_id)
    return False


def _unstream(session_id: int) -> None:
    """A reply cut off mid-sentence stops being "streaming" and keeps what it had said."""
    said = PARTIAL.pop(session_id, "")
    with Session(engine) as s:
        rows_ = s.exec(
            select(AgentMessage).where(AgentMessage.session_id == session_id, AgentMessage.kind == "assistant")
        ).all()
    for m in rows_:
        if (m.data or {}).get("streaming"):
            loop.update_message(m.id, m.content or said, {k: v for k, v in m.data.items() if k != "streaming"})


async def _run_one(session_id: int) -> None:
    """Run the chat's turn as its own task so Stop can cancel it, whatever it is waiting on."""
    task = asyncio.create_task(_run_with_goal(session_id))
    _tasks[session_id] = task
    _active.add(session_id)
    try:
        await asyncio.wait({task})
    except asyncio.CancelledError:  # the worker itself is shutting down: let the turn clean up (kill its command) first
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise
    finally:
        _tasks.pop(session_id, None)
        _active.discard(session_id)
        LEASE.release(session_id)  # the browser is free for the next chat that wants it
    if task.cancelled() and session_id in _redirect:
        _redirect.discard(session_id)
        _unstream(session_id)
        mailbox.deliver(session_id)
        loop.add(session_id, "notice", "Interrupted the current step to read your message.")
        _rerun.add(session_id)
    elif task.cancelled():
        _unstream(session_id)
        loop.add(session_id, "notice", "Stopped.")
    elif exc := task.exception():
        log.error("turn for chat %s crashed", session_id, exc_info=exc)
        loop.add(session_id, "error", f"The agent crashed: {str(exc)[:200]}")


async def _work(queue: asyncio.Queue[int]) -> None:
    while True:
        session_id = await queue.get()
        try:
            await _run_one(session_id)
        except Exception:
            log.exception("could not run chat %s", session_id)
        try:
            await _finish(session_id, queue)
        except Exception:  # a failure in the bookkeeping (say, a chat deleted mid-turn) must never end the worker
            log.exception("could not finish chat %s", session_id)
            _queued.discard(session_id)
            _rerun.discard(session_id)


async def _watch() -> None:
    """If a worker ever dies, chats would sit "running" behind a queue nobody reads. Start a replacement."""
    while True:
        await asyncio.sleep(10)
        if _queue is None:
            continue
        for i, worker in enumerate(_workers):
            if worker.done():
                why = "cancelled" if worker.cancelled() else worker.exception()
                log.error("a turn worker stopped (%r); starting a new one", why)
                _workers[i] = asyncio.create_task(_work(_queue))


def start() -> None:
    global _queue, _scheduler, _mcp, _watchdog
    _queue = asyncio.Queue()
    bus.bind(asyncio.get_running_loop())
    theirs = owners.claimed_by_others()  # turns a sibling backend is still running are not ours to interrupt
    interrupted: list[int] = []
    with Session(engine) as s:  # a restart interrupts running turns and expires pending approvals
        # A chat "waiting" on your answer had no turn running: it keeps waiting, untouched.
        for agent in s.exec(select(AgentSession).where(AgentSession.status == "running")).all():
            if agent.id in theirs:
                continue
            agent.status = "idle"
            s.add(agent)
            interrupted.append(agent.id)
        for row in s.exec(select(AgentMessage).where(AgentMessage.kind == "approval")).all():
            if row.data.get("state") == "pending" and row.session_id not in theirs:
                row.data = {**row.data, "state": "declined"}  # keeps from_chat, so a mirrored card still links back
                s.add(row)
        s.commit()
    resume: list[int] = []
    for session_id in interrupted:
        _unstream(session_id)  # a reply cut off by the restart stops showing as "streaming"
        if mailbox.pending(session_id):  # words you sent mid-turn are not lost: they start the next turn
            mailbox.deliver(session_id, plain=True)
            loop.add(session_id, "notice", "Interrupted by a restart; carrying on with the message you sent.")
            resume.append(session_id)
        else:
            loop.add(session_id, "notice", "Interrupted by a restart. Send a message to continue.")
    _workers[:] = [asyncio.create_task(_work(_queue)) for _ in range(max(1, settings.max_parallel_turns))]
    for session_id in resume:
        submit(session_id)
    _scheduler = asyncio.create_task(scheduler.run_forever(submit))
    _mcp = asyncio.create_task(mcp.connect_all())
    _watchdog = asyncio.create_task(_watch())
    with contextlib.suppress(
        AttributeError, ValueError, RuntimeError
    ):  # kill -USR1 <pid> prints every thread's stack to the log
        faulthandler.register(signal.SIGUSR1, all_threads=True)


async def shutdown() -> None:
    owners.forget()
    execute.stop_all()
    await mcp.shutdown()
    for task in (_scheduler, *_workers, _mcp, _watchdog):
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    await browser.close()
    from app.providers import client as providers

    await providers.close_clients()


def queue_depth() -> int:
    """Turns waiting or running right now."""
    return len(_queued)


def live_sessions() -> set[int]:
    """Chats with a turn waiting or running right now, plus delegated crew chats and the chats that started them."""
    return set(_queued) | set(_tasks) | set(PARENTS) | {parent for parent, _ in PARENTS.values()}
