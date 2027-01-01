import os
import re

import psycopg

# The Postgres that test databases are created on: `make db` starts it. Override to use another one. When nothing answers
# there, a throwaway Postgres container is started for this run and removed at the end (docs/53, Phase 1), so the tests
# run on a fresh clone with only Docker installed.
SERVER = os.environ.get("SANCTUARY_TEST_SERVER", "sanctuary:sanctuary@127.0.0.1:5433")
TEST_DB = f"sanctuary_test_{os.getpid()}"
_THROWAWAY = ""


def _answers(server: str) -> bool:
    try:
        psycopg.connect(f"postgresql://{server}/postgres", connect_timeout=2).close()
        return True
    except psycopg.OperationalError:
        return False


def _start_throwaway() -> str:
    """A Postgres 17 container on a free port; returns its server string. Raises when Docker is not there either."""
    import socket
    import subprocess
    import time

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    name = f"edith-test-pg-{os.getpid()}"
    subprocess.run(
        ["docker", "run", "--rm", "-d", "--name", name, "-e", "POSTGRES_USER=sanctuary", "-e", "POSTGRES_PASSWORD=sanctuary",
         "-p", f"127.0.0.1:{port}:5432", "postgres:17-alpine"],
        check=True, capture_output=True,
    )  # fmt: skip
    server = f"sanctuary:sanctuary@127.0.0.1:{port}"
    for _ in range(120):
        if _answers(server):
            time.sleep(0.5)  # the image restarts once after its first init
            if _answers(server):
                break
        time.sleep(0.5)
    global _THROWAWAY
    _THROWAWAY = name
    return server


if not _answers(SERVER):
    SERVER = _start_throwaway()


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _admin(sql: str) -> list[tuple]:
    with psycopg.connect(f"postgresql://{SERVER}/postgres", autocommit=True) as admin:
        cursor = admin.execute(sql)
        return cursor.fetchall() if cursor.description else []


for (name,) in _admin("SELECT datname FROM pg_database WHERE datname LIKE 'sanctuary_test_%'"):
    found = re.fullmatch(r"sanctuary_test_(\d+)", name)
    if found and not _pid_alive(int(found[1])):
        _admin(f'DROP DATABASE "{name}" WITH (FORCE)')
_admin(f"CREATE DATABASE {TEST_DB}")

# Never the dev database, and never one shared between runs: chat fixtures delete rows by profile, so two runs on one
# database delete each other's chats and fail with foreign key errors.
os.environ["SANCTUARY_DATABASE_URL"] = f"postgresql+psycopg://{SERVER}/{TEST_DB}"
os.environ.setdefault("SANCTUARY_EXTENSIONS", "all")  # every plugin is tested, extensions included (docs/53 Phase 3)

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _tables():
    """Tests that do not start the app still need every table (create_all only adds missing ones)."""
    from app.foundation import models  # noqa: F401 — every table is declared before create_all, however few tests run
    from app.foundation.db import engine, init_db

    init_db()
    yield
    engine.dispose()
    _admin(f"DROP DATABASE {TEST_DB} WITH (FORCE)")
    if _THROWAWAY:
        import subprocess

        subprocess.run(["docker", "stop", _THROWAWAY], capture_output=True)


@pytest.fixture(autouse=True)
def _no_title_network(monkeypatch):
    """Chat titles ask a model; tests never reach one (the title step swallows the error and leaves the title alone)."""
    from app.providers import client as providers

    async def offline(*_a, **_k):
        raise RuntimeError("no network in tests")

    offline.real = providers.chat
    monkeypatch.setattr(providers, "chat", offline)
