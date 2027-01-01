"""Store port over the agentevent table.

Also keeps the log in step with the dashboard's AgentMessage rows: messages the router wrote (the person's words) are
imported as input events, and a chat that predates the core is imported whole the first time it is read.
"""

import threading
from collections import OrderedDict

from sqlmodel import Session, select

from app.core import Event
from app.foundation.db import engine
from app.foundation.models import AgentEvent, AgentMessage

HELD = ("pending", "withdrawn")  # mid-turn words not handed to the agent yet, or taken back: not part of its log
HIDDEN = (
    "terminal.start",
    "terminal.end",  # command output can be large and is only for the Terminals panel
    "claude.session",
    "claude.turn",
    "claude.running",  # transcripts can be large and are only for the Claude panel
)


class _Log:
    """One chat's log as last read: the log is append-only, so a later read only fetches rows past the last id.

    A step used to re-read the whole chat 3+ times (90-100 ms each on a 1,700-event chat, blocking the event loop).
    Now a read is one small query for new rows plus one for the person's messages. Rows are kept as plain data and
    turned into fresh Event objects on every read, so a caller can never change the cached copy."""

    __slots__ = ("rows", "ids", "msg_ids", "last")

    def __init__(self) -> None:
        self.rows: list[tuple[str, int, dict, int, float]] = []
        self.ids: set[int] = set()
        self.msg_ids: set[int] = set()
        self.last = 0

    def add(self, row: AgentEvent) -> None:
        if row.id in self.ids:
            return
        self.ids.add(row.id)
        self.last = max(self.last, row.id)
        if row.msg_id is not None:
            self.msg_ids.add(row.msg_id)
        if row.type not in HIDDEN:
            self.rows.append((row.type, row.session_id, dict(row.data or {}), row.id, row.ts))


_LOGS: OrderedDict[int, _Log] = OrderedDict()
_LOCK = threading.RLock()
MAX_LOGS = 48  # chats kept in memory; the least recently read is dropped first
OVERLAP = 64  # re-check this many ids below the newest one: a row committed late by another thread is not lost


def forget(session: int) -> None:
    """Drop a chat's cached log (it was deleted)."""
    with _LOCK:
        _LOGS.pop(session, None)


def _log(session: int) -> _Log:
    with _LOCK:
        log = _LOGS.pop(session, None) or _Log()
        _LOGS[session] = log
        while len(_LOGS) > MAX_LOGS:
            _LOGS.popitem(last=False)
        return log


def _row(e: AgentEvent) -> Event:
    return Event(e.type, e.session_id, dict(e.data or {}), id=e.id or 0, ts=e.ts)


def _from_message(m: AgentMessage) -> Event | None:
    """A stored dashboard row as the event it came from (None for rows the model never saw)."""
    d = dict(m.data or {})
    if m.kind == "user":
        return Event("input", m.session_id, {**d, "text": m.content, "msg_id": m.id})
    if m.kind == "assistant":
        calls = d.get("tool_calls") or []
        return Event(
            "model.reply",
            m.session_id,
            {"content": m.content, "tool_calls": calls, "asks": d.get("asks"), "msg_id": m.id},
        )
    if m.kind == "tool":
        return Event(
            "tool.result",
            m.session_id,
            {
                "id": d.get("call_id"),
                "name": d.get("name"),
                "args": d.get("args") or {},
                "text": d.get("result", ""),
                "summary": m.content,
                "status": d.get("status", "ok"),
                "ms": d.get("ms", 0),
                "tab": d.get("tab", ""),
                **({"sources": d["sources"]} if d.get("sources") else {}),
                **({"diff": d["diff"]} if d.get("diff") else {}),
                **({"ledger": d["ledger"]} if d.get("ledger") else {}),
                "msg_id": m.id,
            },
        )
    if m.kind in ("notice", "error"):
        return Event(m.kind, m.session_id, {"text": m.content, "msg_id": m.id})
    return None  # approval cards belong to the dashboard only


class SqlStore:
    def append(self, event: Event) -> Event:
        with Session(engine) as s:
            row = AgentEvent(
                session_id=event.session,
                type=event.type,
                data=event.data,
                msg_id=event.data.get("msg_id"),
                ts=event.ts,
            )
            s.add(row)
            s.commit()
            s.refresh(row)
            event.id = row.id
        return event

    def read(self, session: int) -> list[Event]:
        with _LOCK:
            log = _log(session)
            self._refresh(session, log)
            if self.sync(session, log):
                self._refresh(session, log)
            return [
                Event(t, sid, dict(data), id=i, ts=ts) for t, sid, data, i, ts in log.rows
            ]

    @staticmethod
    def _refresh(session: int, log: _Log) -> None:
        with Session(engine) as s:
            rows = s.exec(
                select(AgentEvent)
                .where(AgentEvent.session_id == session, AgentEvent.id > max(log.last - OVERLAP, 0))
                .order_by(AgentEvent.id)
            ).all()
        fresh = sorted((r for r in rows if r.id not in log.ids), key=lambda r: r.id)
        if fresh and log.rows and fresh[0].id < log.rows[-1][3]:  # a late commit landed mid-log: keep id order
            for r in fresh:
                log.add(r)
            log.rows.sort(key=lambda row: row[3])
            return
        for r in fresh:
            log.add(r)

    def sync(self, session: int, log: _Log | None = None) -> bool:
        """Bring the log up to date with rows written outside the core: the person's new messages, or a whole old chat.
        True when something was imported."""
        log = log or _log(session)
        with Session(engine) as s:
            has_events = bool(log.ids) and any(t != "panel.request" for t, *_ in log.rows)
            # a panel choice made before the chat was ever read must not hide its old history from the import
            q = select(AgentMessage).where(AgentMessage.session_id == session).order_by(AgentMessage.id)
            if has_events:
                q = q.where(AgentMessage.kind == "user")
            found = [
                m
                for m in s.exec(q).all()
                if (m.data or {}).get("state") not in HELD and not (has_events and m.id in log.msg_ids)
            ]
        imported = False
        for m in found:
            if ev := _from_message(m):
                self.append(ev)
                imported = True
        return imported
