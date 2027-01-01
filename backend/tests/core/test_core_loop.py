"""The core on its own: fakes only, no database, no app imports."""

import asyncio

from app.core import Bus, Continue, Deny, Event, ModelError, Stop, ToolResult, run_turn
from app.core.fakes import FakeTools, ScriptedModel, call
from app.core.memory_store import MemoryStore


def run(model, tools=None, bus=None, store=None, **kw):
    store = store or MemoryStore()
    bus = bus or Bus()
    reason = asyncio.run(run_turn(1, model=model, store=store, tools=tools or FakeTools(), bus=bus, **kw))
    return reason, store


def types(store):
    return [e.type for e in store.read(1)]


def test_plain_reply():
    model = ScriptedModel({"content": "Hello."})
    reason, store = run(model, input={"text": "hi"})
    assert reason == "answered"
    assert types(store) == ["input", "turn.start", "model.reply", "turn.end"]
    assert model.requests[0]["messages"] == [{"role": "user", "content": "hi"}]


def test_tool_round_trip_feeds_the_result_back():
    tools = FakeTools(echo=lambda a: ToolResult(f"echo {a['x']}", "Echoed"))
    model = ScriptedModel({"content": "Looking.", "tool_calls": [call("c1", "echo", x="hi")]}, {"content": "Done."})
    reason, store = run(model, tools, input={"text": "go"})
    assert reason == "answered"
    assert types(store) == ["input", "turn.start", "model.reply", "tool.result", "model.reply", "turn.end"]
    second = model.requests[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "tool"]
    assert second[2] == {"role": "tool", "tool_call_id": "c1", "content": "echo hi"}
    res = store.read(1)[3].data
    assert res["status"] == "ok" and res["summary"] == "Echoed" and "ms" in res


def test_a_tool_that_returns_a_failure_is_recorded_as_one():
    """ok=False is a failure even without an exception: the log, the reports and the step list must say so, or any
    learning built on the log sees successes where nothing worked."""
    tools = FakeTools(lookup=lambda a: ToolResult("That page is gone.", "Didn't work", ok=False))
    model = ScriptedModel({"tool_calls": [call("c1", "lookup", q="x")]}, {"content": "ok"})
    _, store = run(model, tools, input={"text": "go"})
    res = next(e for e in store.read(1) if e.type == "tool.result").data
    assert res["status"] == "error" and res["ok"] is False
    # the model still sees the result and the turn continues: a failed tool is information, not a crash
    assert model.requests[1]["messages"][2]["content"] == "That page is gone."


def test_policy_subscriber_can_veto_a_tool():
    ran = []
    tools = FakeTools(act=lambda a: ran.append(1) or ToolResult("done"))
    bus = Bus()
    bus.on("tool.call", lambda e: Deny("Refused: read-only.", "Blocked"), phase="policy")
    model = ScriptedModel({"tool_calls": [call("c1", "act")]}, {"content": "ok"})
    _, store = run(model, tools, bus, input={"text": "x"})
    res = next(e for e in store.read(1) if e.type == "tool.result").data
    assert ran == [] and res["status"] == "denied" and res["text"] == "Refused: read-only." and res["ok"] is False


def test_failing_policy_subscriber_fails_closed_but_a_failing_observer_fails_open():
    ran = []
    tools = FakeTools(act=lambda a: ran.append(1) or ToolResult("done"))

    def broken(e):
        raise RuntimeError("boom")

    bus = Bus()
    bus.on("tool.call", broken, phase="policy")
    _, store = run(
        ScriptedModel({"tool_calls": [call("c1", "act")]}, {"content": "ok"}), tools, bus, input={"text": "x"}
    )
    assert ran == [] and next(e for e in store.read(1) if e.type == "tool.result").data["status"] == "denied"

    bus = Bus()
    bus.on("tool.call", broken, phase="observe")
    _, store = run(
        ScriptedModel({"tool_calls": [call("c1", "act")]}, {"content": "ok"}), tools, bus, input={"text": "x"}
    )
    assert ran == [1] and next(e for e in store.read(1) if e.type == "tool.result").data["status"] == "ok"


def test_rewrite_subscribers_shape_what_the_model_sees():
    bus = Bus()

    def add_context(e):
        e.data["messages"] = [{"role": "system", "content": "You are EDITH."}, *e.data["messages"]]
        return e

    bus.on("model.request", add_context, phase="rewrite")
    model = ScriptedModel({"content": "hi"})
    run(model, bus=bus, input={"text": "yo"})
    assert model.requests[0]["messages"][0] == {"role": "system", "content": "You are EDITH."}


def test_phases_run_in_order_regardless_of_registration():
    seen = []
    bus = Bus()
    bus.on("turn.start", lambda e: seen.append("observe"), phase="observe")
    bus.on("turn.start", lambda e: seen.append("rewrite"), phase="rewrite")
    bus.on("turn.start", lambda e: seen.append("policy"), phase="policy")
    run(ScriptedModel({"content": "x"}), bus=bus, input={"text": "a"})
    assert seen == ["policy", "rewrite", "observe"]


def test_wildcard_subscription_and_async_subscribers():
    seen = []
    bus = Bus()

    async def watch(e):
        seen.append(e.type)

    bus.on("tool.*", watch)
    tools = FakeTools(t=lambda a: ToolResult("r"))
    run(ScriptedModel({"tool_calls": [call("c", "t")]}, {"content": "k"}), tools, bus, input={"text": "a"})
    assert seen == ["tool.call", "tool.result"]


def test_slow_subscriber_times_out_without_stalling_the_turn():
    bus = Bus()

    async def slow(e):
        await asyncio.sleep(5)

    bus.on("turn.start", slow, timeout=0.05)
    reason, _ = run(ScriptedModel({"content": "x"}), bus=bus, input={"text": "a"})
    assert reason == "answered"


def test_unknown_tool_and_tool_exception_become_error_results():
    def explode(a):
        raise RuntimeError("kaput")

    tools = FakeTools(bad=explode)
    model = ScriptedModel({"tool_calls": [call("1", "nope"), call("2", "bad")]}, {"content": "sorry"})
    _, store = run(model, tools, input={"text": "a"})
    results = [e.data for e in store.read(1) if e.type == "tool.result"]
    assert [r["status"] for r in results] == ["error", "error"] and "kaput" in results[1]["text"]


def test_ends_turn_tool_replies_and_waits():
    tools = FakeTools(ask=lambda a: ToolResult("Asked.", "Asked you", ends_turn=True, waits=True, reply="Which one?"))
    reason, store = run(ScriptedModel({"tool_calls": [call("a", "ask")]}), tools, input={"text": "a"})
    assert reason == "waiting"
    last = [e for e in store.read(1) if e.type == "model.reply"][-1].data
    assert last["content"] == "Which one?" and last["asks"] is True


def test_stop_before_the_model_and_between_tools():
    model = ScriptedModel({"content": "never"})
    reason, store = run(model, input={"text": "a"}, should_stop=lambda: True)
    assert reason == "stopped" and model.requests == [] and "notice" in types(store)

    n = {"i": 0}

    def stop_after_first_check():
        n["i"] += 1
        return n["i"] > 1

    tools = FakeTools(t=lambda a: ToolResult("r"))
    reason, store = run(
        ScriptedModel({"tool_calls": [call("1", "t"), call("2", "t")]}),
        tools,
        input={"text": "a"},
        should_stop=stop_after_first_check,
    )
    assert reason == "stopped" and "tool.result" not in types(store)


def test_model_error_ends_the_turn_with_an_error_event():
    reason, store = run(ScriptedModel(ModelError("no route")), input={"text": "a"})
    assert reason == "error" and store.read(1)[-2].data["text"] == "no route"


def test_step_budget():
    tools = FakeTools(t=lambda a: ToolResult("r"))
    again = {"tool_calls": [call("x", "t")]}
    reason, store = run(ScriptedModel(again, again, again), tools, input={"text": "a"}, max_steps=2)
    assert (
        reason == "budget"
        and "Stopped after 2 steps" in next(e for e in store.read(1) if e.type == "error").data["text"]
    )


def test_turn_end_subscriber_can_continue_a_loop_until_it_stops():
    bus = Bus()
    state = {"n": 0}

    def goal(e):
        state["n"] += 1
        return Continue("keep going", {"display": f"cycle {state['n']}"}) if state["n"] < 3 else Stop("done")

    bus.on("turn.end", goal)
    model = ScriptedModel({"content": "a"}, {"content": "b"}, {"content": "c"})
    reason, store = run(model, bus=bus, input={"text": "start"})
    inputs = [e.data for e in store.read(1) if e.type == "input"]
    assert [i.get("auto") for i in inputs] == [None, True, True] and inputs[1]["display"] == "cycle 1"
    assert reason == "answered" and types(store).count("model.reply") == 3


def test_interrupted_calls_still_get_a_tool_message():
    store = MemoryStore()
    store.append(Event("input", 1, {"text": "a"}))
    store.append(Event("model.reply", 1, {"content": "", "tool_calls": [{"id": "z", "name": "t", "args": {}}]}))
    model = ScriptedModel({"content": "recovered"})
    run(model, store=store)
    assert model.requests[0]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "z",
        "content": "Interrupted before this ran.",
    }


def test_core_imports_nothing_from_the_app():
    import pathlib
    import re

    src = pathlib.Path(__file__).parents[2] / "app" / "core"
    for path in src.glob("*.py"):
        for line in path.read_text().splitlines():
            m = re.match(r"\s*(?:from|import)\s+(\S+)", line)
            if m:
                root = m.group(1).split(".")
                assert root[0] != "app" or root[1] == "core", f"{path.name}: {line}"
                assert root[0] not in {"sqlmodel", "fastapi", "httpx", "playwright"}, f"{path.name}: {line}"


def test_a_model_that_returns_nothing_is_reported_instead_of_ending_in_silence():
    reason, store = run(ScriptedModel({"content": "  "}), input={"text": "hi"})
    assert reason == "error"
    errors = [e.data["text"] for e in store.read(1) if e.type == "error"]
    assert errors and "empty" in errors[0]
