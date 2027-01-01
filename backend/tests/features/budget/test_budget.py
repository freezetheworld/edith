"""A budget is a runway, not a wall: the agent is warned, can earn more, and always ends with a handoff. Core and fakes only."""

import asyncio

import pytest

from app.core import Bus, ToolResult, run_turn
from app.core.fakes import FakeTools, ScriptedModel, call
from app.core.memory_store import MemoryStore
from app.features.budget import budget


class AlwaysCalling:
    """A model that keeps calling tools while it has them, and writes the handoff when it has none."""

    def __init__(self, make_calls, handoff="Done: X. Found: Y. Left: Z."):
        self.make_calls, self.handoff = make_calls, handoff
        self.requests: list[dict] = []

    async def stream(self, messages, tools):
        self.requests.append({"messages": messages, "tools": tools})
        if not tools:
            yield "done", {"content": self.handoff, "tool_calls": []}
            return
        yield "done", {"content": "", "tool_calls": self.make_calls(len(self.requests))}


def run(model, tools=None, limit=8):
    bus, store = Bus(), MemoryStore()
    budget.install(bus)
    tools = tools or FakeTools(t=lambda a: ToolResult("r"), plan_set=lambda a: ToolResult("planned"))
    reason = asyncio.run(
        run_turn(1, model=model, store=store, tools=tools, bus=bus, input={"text": "go"}, max_steps=limit)
    )
    return reason, store


def distinct(n):
    return [call(f"c{n}", "t", page=n)]


def same(n):
    return [call(f"c{n}", "t", page=1)]


def rereading(n):
    """Fresh arguments, same ground: the re-read pattern of sessions 348 and 385."""
    return [call(f"c{n}", "code_read", path="recorder.py", start=n, end=n + 90)]


def tool_texts(request):
    return [m["content"] for m in request["messages"] if m["role"] == "tool"]


def of_type(store, kind):
    return [e for e in store.read(1) if e.type == kind]


def test_the_warning_reaches_the_model_on_the_latest_tool_result():
    model = AlwaysCalling(same)
    run(model, limit=8)
    warned = [i for i, r in enumerate(model.requests) if any("steps used" in t for t in tool_texts(r))]
    assert warned[0] == 6  # after 6 of 8 rounds
    assert tool_texts(model.requests[6])[-1].endswith(
        "2 left. Save what you have found and move toward the deliverable.]"
    )


def test_the_warning_is_given_once_and_stays_put_so_the_prefix_stays_cacheable():
    model = AlwaysCalling(same)
    run(model, limit=8)
    assert sum("steps used" in t for t in tool_texts(model.requests[7])) == 1
    assert tool_texts(model.requests[6])[5] == tool_texts(model.requests[7])[5]


def test_no_warning_on_a_short_task():
    model = ScriptedModel({"tool_calls": [call("a", "t")]}, {"content": "Done."})
    reason, store = run(model, limit=8)
    assert reason == "answered"
    assert not any("steps used" in str(r["messages"]) for r in model.requests)


def test_the_limit_ends_with_a_handoff_not_an_error():
    model = AlwaysCalling(same)
    reason, store = run(model, limit=4)
    assert reason == "budget"
    assert not of_type(store, "error")
    last = of_type(store, "model.reply")[-1]
    assert last.data["content"] == "Done: X. Found: Y. Left: Z." and last.data["handoff"] is True
    final = model.requests[-1]
    assert final["tools"] == []
    assert final["messages"][-1]["role"] == "user" and "handoff" in final["messages"][-1]["content"]


def test_the_handoff_instruction_is_not_kept_in_the_history():
    _, store = run(AlwaysCalling(same), limit=2)
    assert not [e for e in of_type(store, "input") if "handoff" in e.data["text"]]


@pytest.mark.parametrize("handoff", ["", "   "])
def test_an_empty_handoff_falls_back_to_the_old_message(handoff):
    reason, store = run(AlwaysCalling(same, handoff), limit=2)
    assert reason == "budget"
    assert "Stopped after 2 steps" in of_type(store, "error")[-1].data["text"]


def test_a_failed_handoff_call_falls_back_to_the_old_message():
    again = {"tool_calls": [call("x", "t")]}
    reason, store = run(ScriptedModel(again, again), limit=2)  # the third call finds the script exhausted
    assert reason == "budget"
    assert "Stopped after 2 steps" in of_type(store, "error")[-1].data["text"]


def test_a_looping_agent_earns_no_extension():
    model = AlwaysCalling(same)
    _, store = run(model, limit=8)
    assert len(model.requests) == 8 + 1
    assert not [e for e in of_type(store, "notice") if "extended" in e.data["text"]]


def test_only_re_reads_earn_no_extension_even_with_fresh_arguments():
    model = AlwaysCalling(rereading)
    tools = FakeTools(code_read=lambda a: ToolResult("lines"))
    reason, store = run(model, tools, limit=4)
    assert reason == "budget" and len(model.requests) == 4 + 1
    assert not [e for e in of_type(store, "notice") if "extended" in e.data["text"]]


def test_re_reads_mixed_with_new_work_still_earn_an_extension(monkeypatch):
    def mixed(n):
        return [call(f"c{n}", "code_read", path="recorder.py", start=n, end=n + 9), call(f"s{n}", "web_search", q=n)]

    monkeypatch.setattr(budget, "EXTENSIONS", 1)
    model = AlwaysCalling(mixed)
    tools = FakeTools(code_read=lambda a: ToolResult("lines"), web_search=lambda a: ToolResult("hits"))
    reason, store = run(model, tools, limit=4)
    assert reason == "budget" and len(model.requests) == 4 + 2 + 1
    assert [e.data["text"] for e in of_type(store, "notice") if "extended" in e.data["text"]] == [
        "Still making progress: budget extended to 6 steps."
    ]


def test_an_agent_making_progress_gets_half_again_three_times_then_stops():
    model = AlwaysCalling(distinct)
    reason, store = run(model, limit=8)
    assert reason == "budget"
    assert len(model.requests) == 20 + 1  # 8 + 4 + 4 + 4, then the handoff
    notices = [e.data["text"] for e in of_type(store, "notice")]
    assert [n for n in notices if "extended" in n] == [
        "Still making progress: budget extended to 12 steps.",
        "Still making progress: budget extended to 16 steps.",
        "Still making progress: budget extended to 20 steps.",
    ]


def test_failing_calls_earn_no_extension():
    def boom(_):
        raise RuntimeError("no")

    model = AlwaysCalling(distinct)
    run(model, FakeTools(t=boom), limit=4)
    assert len(model.requests) == 4 + 1


def test_a_warning_is_given_again_for_the_extended_budget():
    model = AlwaysCalling(distinct)
    run(model, limit=8)
    final = tool_texts(model.requests[-1])
    assert sum("of 8 steps used" in t for t in final) == 1
    assert sum("of 12 steps used" in t for t in final) == 1


def test_bookkeeping_rounds_are_free():
    def script(n):
        return [call(f"c{n}", "plan_set", n=n)] if n % 2 else [call(f"c{n}", "t", page=1)]

    model = AlwaysCalling(script)
    run(model, limit=3)
    assert len(model.requests) == 6 + 1  # plan, t, plan, t, plan, t: three charged, three free, then the handoff
    assert model.requests[-1]["tools"] == []


def test_free_rounds_cannot_run_away():
    model = AlwaysCalling(lambda n: [call(f"c{n}", "plan_set", n=1)])
    reason, _ = run(model, limit=2)
    assert reason == "budget"
    assert len(model.requests) == budget.FREE_ROUNDS + 2 + 1


def test_a_round_with_real_work_is_charged_even_with_bookkeeping_in_it():
    model = AlwaysCalling(lambda n: [call(f"p{n}", "plan_set"), call(f"t{n}", "t", page=1)])
    run(model, limit=3)
    assert len(model.requests) == 3 + 1


def test_a_step_is_a_round_not_a_tool_call():
    model = AlwaysCalling(lambda n: [call(f"a{n}", "t", page=1), call(f"b{n}", "t", page=1)])
    run(model, limit=4)
    assert len(model.requests) == 4 + 1


def test_stop_at_the_limit_skips_the_handoff():
    model = AlwaysCalling(same)
    bus, store = Bus(), MemoryStore()
    budget.install(bus)

    def stop():
        return len(of_type(store, "tool.result")) >= 2

    reason = asyncio.run(
        run_turn(
            1,
            model=model,
            store=store,
            tools=FakeTools(t=lambda a: ToolResult("r")),
            bus=bus,
            should_stop=stop,
            max_steps=2,
        )
    )
    assert reason == "stopped"
    assert all(r["tools"] for r in model.requests)


def test_a_time_warning_tells_it_to_stop_discovering(monkeypatch):
    clock = {"t": 100.0}
    monkeypatch.setattr(budget, "_now", lambda: clock["t"])
    budget.set_deadline(1, 100)

    def script(n):
        clock["t"] = 100.0 + 45 * n
        return same(n)

    try:
        model = AlwaysCalling(script)
        run(model, limit=3)
    finally:
        budget.forget(1)
    assert any("Stop discovering" in t for t in tool_texts(model.requests[-1]))
    assert not any("Stop discovering" in t for t in tool_texts(model.requests[1]))


def test_budget_state_does_not_leak_between_turns():
    model = AlwaysCalling(same)
    run(model, limit=2)
    assert 1 not in budget._runs


def test_a_warning_is_a_logged_event_so_it_survives_a_restart():
    model = AlwaysCalling(same)
    _, store = run(model, limit=8)
    assert len(of_type(store, "budget.note")) == 1
    from app.core.messages import build_messages

    rebuilt = [m["content"] for m in build_messages(store.read(1)) if m["role"] == "tool"]
    assert sum("steps used" in t for t in rebuilt) == 1


def shell_reading(n):
    """A model that explores with fresh shell reads instead of the code tools: the chat-406 loop."""
    return [call(f"c{n}", "code_run", command=f"cat app/features/module{n}.py")]


def test_shell_exploration_is_a_loop_even_with_different_commands():
    model = AlwaysCalling(shell_reading)
    tools = FakeTools(code_run=lambda a: ToolResult("lines"))
    reason, store = run(model, tools, limit=4)
    assert reason == "budget" and len(model.requests) == 4 + 1
    assert not [e for e in of_type(store, "notice") if "extended" in e.data["text"]]


def test_a_shell_call_that_does_real_work_still_earns_an_extension(monkeypatch):
    def mixed(n):
        return [call(f"c{n}", "code_run", command=f"cat module{n}.py"), call(f"p{n}", "code_patch", path=f"module{n}.py")]

    monkeypatch.setattr(budget, "EXTENSIONS", 1)
    model = AlwaysCalling(mixed)
    tools = FakeTools(code_run=lambda a: ToolResult("ok"), code_patch=lambda a: ToolResult("patched"))
    reason, store = run(model, tools, limit=4)
    assert reason == "budget" and len(model.requests) == 4 + 2 + 1
    assert [e.data["text"] for e in of_type(store, "notice") if "extended" in e.data["text"]] == [
        "Still making progress: budget extended to 6 steps."
    ]


def test_parallel_reads_get_no_second_stop_exploring_voice():
    # docs/18 §6: one fuse (the look limit), not a nudge on top of it that fired on a batch of six good reads.
    model = AlwaysCalling(shell_reading)
    tools = FakeTools(code_run=lambda a: ToolResult("lines"))
    run(model, tools, limit=12)
    assert not [t for t in tool_texts(model.requests[-1]) if "only looked around" in t]


def test_a_search_that_leads_to_an_edit_is_not_an_explore_loop():
    def script(n):
        return [call(f"s{n}", "code_search", pattern=f"thing{n}"), call(f"p{n}", "code_patch", path=f"f{n}.py")]

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(budget, "EXTENSIONS", 1)
    try:
        model = AlwaysCalling(script)
        tools = FakeTools(code_search=lambda a: ToolResult("hits"), code_patch=lambda a: ToolResult("patched"))
        _, store = run(model, tools, limit=4)
    finally:
        monkeypatch.undo()
    assert [e.data["text"] for e in of_type(store, "notice") if "extended" in e.data["text"]] == [
        "Still making progress: budget extended to 6 steps."
    ]


def test_the_read_budget_blocks_further_reading_until_a_change(monkeypatch):
    from app.foundation.config import settings

    monkeypatch.setattr(settings, "agent_look_limit", 3)
    monkeypatch.setattr(budget, "EXTENSIONS", 0)  # keep the test to the first eight rounds

    def script(n):
        if n <= 4:
            return [call(f"r{n}", "code_read", path=f"f{n}.py")]
        if n == 5:
            return [call("p", "code_patch", path="f1.py")]
        return [call(f"r{n}", "code_read", path=f"g{n}.py")]

    model = AlwaysCalling(script)
    tools = FakeTools(code_read=lambda a: ToolResult("lines"), code_patch=lambda a: ToolResult("patched"))
    _, store = run(model, tools, limit=8)
    reads = [e for e in store.read(1) if e.type == "tool.result" and e.data["name"] == "code_read"]
    assert [e.data["status"] for e in reads] == ["ok", "ok", "ok", "denied", "ok", "ok", "ok"]
    assert "Reading is now blocked" in reads[3].data["text"]
    assert "code_patch" in reads[3].data["text"]
    # The successful patch reset the read budget, so the reads after it were allowed again.
    assert reads[4].data["status"] == "ok"


def test_a_receipt_refetch_does_not_reset_the_read_budget():
    from types import SimpleNamespace

    run = budget._Run(looks=4)
    budget._runs[1] = run
    try:
        budget._on_tool_result(SimpleNamespace(session=1, data={"name": "tool_result", "ok": True, "args": {"id": "x"}}))
        assert run.looks == 4  # buying a receipt back is still reading
        budget._on_tool_result(SimpleNamespace(session=1, data={"name": "web_search", "ok": True, "args": {"q": "x"}}))
        assert run.looks == 4
        budget._on_tool_result(SimpleNamespace(session=1, data={"name": "code_patch", "ok": True, "args": {"path": "a.py"}, "diff": "+x"}))
        assert run.looks == 0
    finally:
        budget.forget(1)


def test_a_receipt_is_never_a_look_and_a_note_resets_the_fuse():
    from types import SimpleNamespace

    run = budget._Run(looks=5)
    budget._runs[1] = run
    try:
        assert budget._is_code_look("tool_result", {"id": "x"}) is False
        budget._on_tool_result(
            SimpleNamespace(session=1, data={"name": "vault_write", "ok": True, "args": {"path": "notes/x.md"}})
        )
        assert run.looks == 0  # writing a note is progress, so the fuse resets
    finally:
        budget.forget(1)


def test_cd_then_read_is_still_a_look():
    assert budget._is_code_look("shell_run", {"command": "cd /home/me/Desktop && sed -n 1,20p readme.md"})


def test_a_browser_loop_is_told_then_blocked_and_ends_with_an_answer(monkeypatch):
    """Chat 98 (docs/42): 60 scrolls and re-opens over the same Marketplace results, nothing new, then a coding handoff at
    the cap instead of the listings. A browser step that brings nothing new is a look: at browser_look_note she is told,
    at browser_look_limit the read tools are refused (acting ones are not), and the cap asks for an answer to the owner."""
    from app.foundation.config import settings

    monkeypatch.setattr(settings, "browser_look_note", 3)
    monkeypatch.setattr(settings, "browser_look_limit", 5)
    seen_new = {1: 4}  # only the first scroll brings new lines

    def scrolling(n):
        return [call(f"c{n}", "browser_scroll", dy=900 + n)]

    def scroll(a):
        n = len(calls)
        calls.append(n)
        return ToolResult("page", extra={"fresh": seen_new.get(n + 1, 0)})

    calls: list[int] = []
    model = AlwaysCalling(scrolling, handoff="Here is what I found.")
    reason, store = run(model, FakeTools(browser_scroll=scroll, browser_click=lambda a: ToolResult("ok")), limit=10)
    notes = " ".join(e.data["text"] for e in of_type(store, "budget.note"))
    assert "found nothing new" in notes
    refused = [e for e in of_type(store, "tool.result") if e.data.get("status") == "denied" or not e.data.get("ok")]
    assert refused and "Reading the browser is blocked" in refused[0].data["text"]
    assert len(calls) == 6  # 1 with news + 5 empty, then refused
    final = model.requests[-1]["messages"][-1]["content"]
    assert reason == "budget" and "Answer the owner now" in final and "DONE:" not in final
