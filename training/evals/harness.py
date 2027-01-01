"""An isolated EDITH for evals: a second backend that nothing it does can reach the owner's EDITH.

    with Harness() as h:           # starts it on :8300, fresh, and stops it after
        h.api("POST", "/agent/sessions", json={...})
        with h.db() as s: ...      # its own database, for counting what a run did

What it gets, copied once from the live install at start (so she is the owner's EDITH, minus the owner's chats):
providers (keys stay encrypted with the same backend/.secret.key), modes and their versions, memories, lessons, Meta
settings, and a copy of the vault. What it gets of its own: a fresh database `sanctuary_eval`, HOME, vault dir, browser
profile and debug port (her own headless browser, never the live one on :9222), and a log in training/evals/run/.

Browser tasks run in her own browser only (the eval server's; the owner's Brave was removed from EDITH on 18 Nov). Memories, skills, packs and lessons she writes land in the copies and vanish with the next run.
"""

import json
import os
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import psycopg
from sqlalchemy import create_engine, text
from sqlmodel import Session, SQLModel, select

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BACKEND = REPO / "backend"
RUN = HERE / "run"
PG = os.environ.get("EDITH_EVAL_PG", "sanctuary:sanctuary@127.0.0.1:5433")  # a throwaway server keeps runs off any live one
ADMIN_DB = f"postgresql://{PG}/postgres"
EVAL_NAME = "sanctuary_eval"
EVAL_URL = f"postgresql+psycopg://{PG}/{EVAL_NAME}"
NEVER: set[str] = set()  # plugins that must never run in an eval (the owner's Brave was one; it was removed on 18 Nov)


def _live_settings():
    import sys

    sys.path.insert(0, str(BACKEND))
    from app.foundation.config import settings  # noqa: PLC0415

    return settings


class Harness:
    def __init__(self, port: int = 8300, browser_port: int = 9333, code_root: Path | None = None, off: set[str] | None = None):
        self.port, self.browser_port = port, browser_port
        self.home = RUN / "home"
        self.code_root = code_root or Path.home() / "Desktop" / "edith-swe-bench"
        self.off = NEVER | (off or set())
        self.base = f"http://127.0.0.1:{port}/api/v1"
        env_file = BACKEND / ".env"  # a fresh install has none, and then no token
        lines = env_file.read_text().splitlines() if env_file.exists() else []
        token = next((ln.split("=", 1)[1].strip() for ln in lines if ln.startswith("SANCTUARY_API_TOKEN=")), "")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.engine = create_engine(EVAL_URL, pool_pre_ping=True)

    # ---- setup ---------------------------------------------------------------------------------------------------
    def _fresh_database(self) -> None:
        self.engine.dispose()
        with psycopg.connect(ADMIN_DB, autocommit=True) as c:
            c.execute(f"DROP DATABASE IF EXISTS {EVAL_NAME} WITH (FORCE)")
            c.execute(f"CREATE DATABASE {EVAL_NAME}")

    def _copy_owner_state(self) -> None:
        """Providers, modes, memories, lessons and settings, row for row with their ids, so mode 2 is still Coding EDITH."""
        import sys

        sys.path.insert(0, str(BACKEND))
        from app.foundation import models as m  # noqa: PLC0415
        from app.foundation.db import engine as live  # noqa: PLC0415

        SQLModel.metadata.create_all(self.engine)
        tables = [m.Provider, m.AgentMode, m.AgentModeVersion, m.Memory, m.Lesson, m.Meta]
        with Session(live) as src, Session(self.engine) as dst:
            for table in tables:
                for row in src.exec(select(table)).all():
                    data = row.model_dump()
                    if table is m.Meta and row.key == "plugins_off":
                        data["value"] = json.dumps(sorted(set(json.loads(row.value or "[]")) | self.off))
                    dst.add(table(**data))
            if not dst.get(m.Meta, "plugins_off"):
                dst.add(m.Meta(key="plugins_off", value=json.dumps(sorted(self.off))))
            dst.commit()
        with self.engine.begin() as c:  # ids were copied: move each sequence past them
            for table in tables:
                if table is m.Meta:
                    continue
                name = table.__tablename__
                c.execute(text(f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), coalesce(max(id), 1)) FROM {name}"))

    def _copy_vault(self) -> Path:
        vault = self.home / "vault"
        shutil.copytree(_live_settings().vault_dir, vault, symlinks=True)
        return vault

    # ---- lifecycle -----------------------------------------------------------------------------------------------
    def start(self) -> "Harness":
        import atexit
        import signal

        atexit.register(self.stop)  # a killed runner must not leave the server or its browser behind
        signal.signal(signal.SIGTERM, lambda *_: (self.stop(), os._exit(143)))
        import socket

        own_browser = os.environ.get("SANCTUARY_AGENT_BROWSER_MANAGED", "").lower() == "false"  # the runner started it
        for port in (self.port,) if own_browser else (self.port, self.browser_port):  # a leftover server would answer for us
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    raise SystemExit(f"Port {port} is already in use (a leftover eval server or browser?). Stop it first.")
        if self.home.exists():
            shutil.rmtree(self.home)
        self.home.mkdir(parents=True)
        self.code_root.mkdir(parents=True, exist_ok=True)
        self._fresh_database()
        self._copy_owner_state()
        vault = self._copy_vault()
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "SANCTUARY_DATABASE_URL": EVAL_URL,
            "SANCTUARY_VAULT_DIR": str(vault),
            "SANCTUARY_CODE_ROOT": str(self.code_root),
            "SANCTUARY_BROWSER_PROFILE_DIR": str(self.home / "browser-profile"),
            "SANCTUARY_BROWSER_CDP_URL": f"http://127.0.0.1:{self.browser_port}",
            # the Playwright fallback browser lives in the real home's cache, not in ours
            "PLAYWRIGHT_BROWSERS_PATH": os.environ.get("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache" / "ms-playwright")),
            # false: attach to a browser the runner started on browser_port, never the shared Docker browser container
            **{k: os.environ[k] for k in ("SANCTUARY_AGENT_BROWSER_MANAGED",) if k in os.environ},
        }
        self.log = open(RUN / "server.log", "w")
        # cwd=backend: the same .env (api token) and .secret.key (provider keys), with the env above taking precedence
        self.server = subprocess.Popen(
            [str(BACKEND / ".venv/bin/python"), "-m", "uvicorn", "app.main:app", "--port", str(self.port)],
            cwd=BACKEND, env=env, stdout=self.log, stderr=subprocess.STDOUT,
        )  # fmt: skip
        for _ in range(90):
            if self.server.poll() is not None:
                raise SystemExit(f"The eval server exited; see {RUN / 'server.log'}")
            try:
                if httpx.get(f"{self.base}/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(1)
        else:
            raise SystemExit(f"The eval server did not start; see {RUN / 'server.log'}")
        on = {p["name"] for p in self.api("GET", "/agent/plugins") if p["state"] == "active"}
        if on & NEVER:
            self.stop()
            raise SystemExit(f"Refusing to run: {sorted(on & NEVER)} is on in the eval server.")
        return self

    def stop(self) -> None:
        if getattr(self, "server", None) and self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.server.kill()
        # her own headless browser for this run (its profile is under our HOME)
        subprocess.run(["pkill", "-f", f"--user-data-dir={self.home / 'browser-profile'}"], capture_output=True)
        if getattr(self, "log", None):
            self.log.close()
        self.engine.dispose()

    def __enter__(self) -> "Harness":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    @property
    def vault(self) -> Path:
        return self.home / "vault"

    # ---- use -----------------------------------------------------------------------------------------------------
    def api(self, method: str, path: str, **kw):
        r = httpx.request(method, f"{self.base}{path}", headers=self.headers, timeout=60, **kw)
        r.raise_for_status()
        body = r.json() if r.content else {}
        return body.get("data", body)

    @contextmanager
    def db(self):
        with Session(self.engine) as s:
            yield s


if __name__ == "__main__":  # smoke check: start, show what she has, stop
    with Harness() as h:
        modes = h.api("GET", "/agent/modes")
        plugins = h.api("GET", "/agent/plugins")
        print(json.dumps({
            "modes": [m["name"] for m in modes],
            "providers": len(h.api("GET", "/providers")),
            "memories": len(h.api("GET", "/memories")),
            "off": sorted(p["name"] for p in plugins if p["state"] != "active"),
        }, indent=1))  # fmt: skip


class Live:
    """The owner's own EDITH on :4000, for runs the owner wants to watch and keep (--live). Same interface as Harness.

    Her chats, memories and skills from the run stay (the Activity page shows and undoes them). Browser tasks use her own
    browser, the only one she has."""

    def __init__(self) -> None:
        import sys

        sys.path.insert(0, str(BACKEND))
        from app.foundation.db import engine  # noqa: PLC0415

        self.base = "http://127.0.0.1:4000/api/v1"
        token = next((ln.split("=", 1)[1].strip() for ln in (BACKEND / ".env").read_text().splitlines() if ln.startswith("SANCTUARY_API_TOKEN=")), "")
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.engine = engine
        self.vault = Path(_live_settings().vault_dir)
        self._restore: list[str] = []

    api = Harness.api
    db = Harness.db

    def start(self) -> "Live":
        import atexit

        atexit.register(self.stop)
        for p in self.api("GET", "/agent/plugins"):
            if p["name"] in NEVER and p["state"] == "active":
                self.api("POST", f"/agent/plugins/{p['name']}/unload")
                self._restore.append(p["name"])
        return self

    def stop(self) -> None:
        while self._restore:
            name = self._restore.pop()
            try:
                self.api("POST", f"/agent/plugins/{name}/reload")
            except httpx.HTTPError as exc:
                print(f"Could not switch {name} back on ({exc}); do it on the Plugins page.")

    def __enter__(self) -> "Live":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
