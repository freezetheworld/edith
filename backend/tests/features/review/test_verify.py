"""After the agent edits code, the turn does not end until the edit has been checked."""

import asyncio
from types import SimpleNamespace

from app.core import Bus, Event, run_turn
from app.core.events import ToolResult
from app.core.fakes import FakeTools, ScriptedModel, call
from app.core.memory_store import MemoryStore
from app.features.review import verify
from app.foundation.config import settings


def turn(tmp_path, monkeypatch, files, replies, **cfg):
    monkeypatch.setattr(settings, "code_root", str(tmp_path))
    ok = cfg.pop("_ok", True)
    for k, v in cfg.items():
        monkeypatch.setattr(settings, k, v)
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    ran = []

    async def runner(cmd, cwd, timeout):
        ran.append((cmd, cwd))
        return SimpleNamespace(ok=ok, text="tests failed: 1")

    tools = FakeTools(code_patch=lambda a: ToolResult("patched"), other=lambda a: ToolResult("x"))
    bus = Bus()
    verify.install(bus, runner)
    model = ScriptedModel(*replies)
    store = MemoryStore()
    asyncio.run(run_turn(1, model=model, store=store, tools=tools, bus=bus, input={"text": "fix it"}))
    return model, store, ran


def test_a_syntax_error_comes_back_to_the_agent_once_and_it_can_fix_it(tmp_path, monkeypatch):
    model, store, _ = turn(
        tmp_path,
        monkeypatch,
        {"a.py": "def f(:\n"},
        [{"tool_calls": [call("1", "code_patch", path="a.py")]}, {"content": "done"}, {"content": "fixed"}],
    )
    autos = [e.data for e in store.read(1) if e.type == "input" and e.data.get("auto")]
    assert len(autos) == 1 and autos[0]["verify"] and "a.py" in autos[0]["text"] and "SyntaxError" in autos[0]["text"]
    assert len(model.requests) == 3


def test_clean_edits_and_non_edits_finish_at_once(tmp_path, monkeypatch):
    model, store, _ = turn(
        tmp_path,
        monkeypatch,
        {"a.py": "x = 1\n"},
        [{"tool_calls": [call("1", "code_patch", path="a.py")]}, {"content": "done"}],
    )
    assert len(model.requests) == 2 and not [e for e in store.read(1) if e.type == "input" and e.data.get("auto")]
    model, _, _ = turn(tmp_path, monkeypatch, {}, [{"tool_calls": [call("1", "other")]}, {"content": "done"}])
    assert len(model.requests) == 2


def test_it_gives_up_after_the_nudge_budget_so_a_stubborn_failure_is_reported(tmp_path, monkeypatch):
    replies = [{"tool_calls": [call("1", "code_patch", path="a.py")]}] + [
        {"tool_calls": [call(str(i), "code_patch", path="a.py")]} for i in range(2, 4)
    ]
    replies = [r for pair in zip(replies, [{"content": "done"}] * 3, strict=True) for r in pair] + [
        {"content": "final"}
    ]
    model, store, _ = turn(tmp_path, monkeypatch, {"a.py": "def f(:\n"}, replies, verify_max_nudges=2)
    assert len([e for e in store.read(1) if e.type == "input" and e.data.get("auto")]) == 2


def test_the_project_check_command_runs_in_the_workspace_and_failures_are_sent_back(tmp_path, monkeypatch):
    _, store, ran = turn(
        tmp_path,
        monkeypatch,
        {"a.py": "x = 1\n"},
        [{"tool_calls": [call("1", "code_patch", path="a.py")]}, {"content": "done"}, {"content": "again"}],
        code_check="make check",
        _ok=False,
    )
    assert ran and ran[0] == ("make check", str(tmp_path.resolve()))
    assert (
        "`make check` failed" in [e.data for e in store.read(1) if e.type == "input" and e.data.get("auto")][0]["text"]
    )


def test_a_continue_from_verify_stops_other_loop_policies_from_double_counting():
    from app.core import Continue

    bus = Bus()
    seen = []
    bus.on("turn.end", lambda e: Continue("first"))
    bus.on("turn.end", lambda e: seen.append(e.data.get("continued")))
    out = asyncio.run(bus.emit(Event("turn.end", 1, {"reason": "answered"})))
    assert out.again.message == "first" and seen == [True]


def test_verify_outlasts_the_slowest_check_it_may_run():
    bus = Bus()
    verify.install(bus)
    subscriber = next(s for s in bus._subs["turn.end"] if s.fn.__name__ == "verify")
    assert subscriber.timeout > 120
