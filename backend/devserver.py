"""Dev server: hot reload, but never restart the backend under a live agent turn.

Plain `uvicorn --reload` replaces the whole process when any `.py` changes. When EDITH edits her own code under
`app/`, that kills the turn she is in the middle of: the transcript gets "Interrupted by a restart" and the work
stops. This wrapper watches the same files, but a change is applied only once no chat is running or waiting.
`tests/` and `.venv/` are not watched at all, because changing a test never needs the API to restart.

Run it instead of `uvicorn --reload`:

    uv run python devserver.py

`SANCTUARY_RELOAD_MAX_WAIT` caps how long a reload waits for a runaway turn (default 600 seconds).
"""

import logging
import os
import time
from pathlib import Path

from sqlalchemy import create_engine, text
from uvicorn.config import Config
from uvicorn.server import Server
from uvicorn.supervisors.watchfilesreload import WatchFilesReload

from app.foundation.config import settings

log = logging.getLogger("uvicorn.error")
MAX_WAIT = int(os.environ.get("SANCTUARY_RELOAD_MAX_WAIT", "600"))
engine = create_engine(settings.database_url, pool_pre_ping=True)


def busy() -> bool:
    """True while a chat is mid-turn (including one waiting on an approval card, which is still "running").
    A chat "waiting" on your answer (ask_user) has no turn in flight and survives a reload, so it never blocks one."""
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text("select 1 from agentsession where status = 'running' limit 1")
            ).first()
        return row is not None
    except Exception:  # the table may not exist yet on a fresh database: never block a reload because of that
        return False


def wait_for_idle(is_busy=busy, max_wait=MAX_WAIT, sleep=time.sleep) -> bool:
    """Block until no chat is running. True when it became idle, False when the cap was reached."""
    deadline = time.monotonic() + max_wait
    waited = False
    while is_busy():
        if not waited:
            waited = True
            log.warning("A chat is running: deferring the reload until it finishes (max %ss).", max_wait)
        if time.monotonic() >= deadline:
            log.warning("The chat is still running after %ss: reloading anyway.", max_wait)
            return False
        sleep(1)
    if waited:
        log.info("No chat is running now: applying the reload.")
    return True


class GatedReload(WatchFilesReload):
    """The normal watcher, with one difference: restart only when the agent is not in the middle of a turn."""

    def restart(self) -> None:
        wait_for_idle()
        super().restart()


def main() -> None:
    root = Path.cwd()
    config = Config(
        "app.main:app",
        host=os.environ.get("API_HOST", "127.0.0.1"),
        port=int(os.environ.get("API_PORT", "4000")),
        reload=True,
        reload_dirs=[str(root)],
        # Tests and the virtualenv are not part of the running API. A change there cannot need a restart.
        reload_excludes=[str(root / "tests"), str(root / ".venv")],
        timeout_graceful_shutdown=2,
    )
    server = Server(config)
    if config.should_reload:
        sock = config.bind_socket()
        GatedReload(config, target=server.run, sockets=[sock]).run()
    else:
        server.run()


if __name__ == "__main__":
    main()
