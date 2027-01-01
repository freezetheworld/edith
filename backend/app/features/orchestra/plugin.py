"""The orchestra plugin: recover on the app.start hook, start the stall watcher, and settle resuming turns.

The app itself names no plugin: the lifespan emits `app.start` through the kernel, and this install subscribes to it. A
restart marks attempts that were running as `interrupted` after committing their worktrees; a plugin reload schedules the
same recovery (`recover_soon`) after its drives are cancelled, and unloading stops every drive so no work goes on unseen.
"""

from app.features.orchestra import scheduler, spawn


async def _started(_event) -> None:
    await scheduler.recover()
    from app.features.orchestra import router

    router.resume_leads()  # a lead turn the restart cut off carries on in the same Claude session
    scheduler._bg(router._reconcile_loop())  # docs/33: re-wake a dormant lead while a mission still has work


def install(scope) -> None:
    spawn.ensure_lead()
    scope.on("app.start", _started, timeout=None)  # recovery finalizes worktrees, so it must not be cut off
    scheduler.recover_soon()
    scheduler._ensure_watcher()
    scope.on("turn.end", scheduler.on_turn_end)
    scope.on("tool.result", scheduler.on_tool_result)  # the canvas's tool pulses, on the same bus event as the projector
    scope.add(scheduler.shutdown)
