"""Claude Code as a sub-agent EDITH can hand tasks to, and the panel that follows the session.

On startup a turn a restart cut off becomes `interrupted`; unloading the plugin kills any Claude process still running,
so switching it off never leaves work going on with nobody watching.
"""

from app.features.claude import accounts, engine


def install(scope) -> None:
    engine.recover()
    scope.add(engine.shutdown)
    scope.add(accounts.shutdown)  # a pending login (docs/49) never outlives the plugin
