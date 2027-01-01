"""One recorded real stream-json run through the reducer: its text, tools, files, cost and final answer."""

from pathlib import Path

import pytest

from app.features.claude import stream

FIXTURE = Path(__file__).parent / "fixtures" / "stream.jsonl"


def test_a_real_stream_becomes_a_turn_record_and_ignores_garbage():
    reducer = stream.Reducer(cap=4000, cwd="/tmp/claude-fixture-dir")
    live: list[dict] = []
    for line in FIXTURE.read_text().splitlines():
        live += reducer.feed(line)
    record = reducer.record()

    assert [event["phase"] for event in live].count("tool") == 1
    assert any(event["phase"] == "text" for event in live)
    assert record["text"] == 'I created `hello.txt` containing the word "hi". Done.'
    assert record["result"].endswith("Done.")
    assert record["model"] == "claude-opus-5-5"
    assert record["session_id"] == "41b4837b-50d1-44eb-bf6b-e34888ca9b3d"
    assert record["tools"] == [{"name": "Write", "count": 1}]
    assert record["files"] == ["hello.txt"]
    assert record["cost_usd"] == pytest.approx(0.0376382)
    assert record["duration_ms"] == 3616
    assert not record["is_error"] and record["subtype"] == "success"
    tool = next(event for event in record["events"] if event["kind"] == "tool")
    assert tool["input"] == {"file_path": "/tmp/claude-fixture-dir/hello.txt", "content": "hi"}
    assert any(event["kind"] == "tool_result" and "File created" in event["text"] for event in record["events"])
