"""Live mission frames: a frame carries only changed rows, and goes only to pages that show that mission."""

import asyncio

from app.agent import live_bus
from app.features.orchestra import events


def test_a_frame_holds_only_changed_rows_and_reaches_only_the_missions_watchers():
    old = {"title": "M", "tasks": [{"id": 1, "status": "running"}, {"id": 2, "status": "done"}], "tickets": []}
    new = {"title": "M", "tasks": [{"id": 1, "status": "done"}, {"id": 3, "status": "queued"}], "tickets": []}
    d = events.diff(old, new, events.KEYS["detail"])
    assert d == {
        "lists": {
            "tasks": {
                "upsert": [{"id": 1, "status": "done"}, {"id": 3, "status": "queued"}],
                "remove": [2],
                "order": [1, 3],
            }
        }
    }
    assert events.diff(new, new, events.KEYS["detail"]) is None  # nothing changed: no frame at all

    async def main():
        live_bus.bind(asyncio.get_running_loop())
        six, other = live_bus.subscribe("page-showing-6"), live_bus.subscribe("page-showing-none")
        try:
            live_bus.watch("page-showing-6", [6])
            live_bus.publish({"type": "orchestra", "kind": "frame", "mission_id": 6, "watch": 6})
            live_bus.publish({"type": "session", "session": {}})  # unscoped events still reach everyone
            await asyncio.sleep(0)
            assert [e["type"] for e in drain(six)] == ["orchestra", "session"]
            assert [e["type"] for e in drain(other)] == ["session"]
        finally:
            live_bus.unsubscribe(six)
            live_bus.unsubscribe(other)
        assert not live_bus.watched(6)  # the page left: nobody watches, so frames stop being built

    asyncio.run(main())


def drain(q: asyncio.Queue) -> list[dict]:
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out
