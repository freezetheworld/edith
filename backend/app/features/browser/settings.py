"""Browser preferences that can be changed from the dashboard, kept in the database so they survive restarts."""

from sqlmodel import Session

from app.foundation.db import engine
from app.foundation.models import Meta

DEFAULTS = {"browser_idle_minutes": "20"}


def get(key: str) -> str:
    with Session(engine) as s:
        row = s.get(Meta, key)
        return row.value if row else DEFAULTS[key]


def put(key: str, value: str) -> None:
    with Session(engine) as s:
        s.merge(Meta(key=key, value=value))
        s.commit()


def idle_minutes() -> int:
    try:
        return max(0, min(int(get("browser_idle_minutes")), 720))
    except ValueError:
        return 20
