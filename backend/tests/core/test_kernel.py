"""The kernel: a plugin owns what it registers, and unloading it leaves nothing behind. Core only."""

import asyncio

import pytest

from app.core import Bus, Event, Kernel, Plugin, PluginBusy, PluginError, ToolResult, run_turn
from app.core.fakes import FakeTools, ScriptedModel, call
from app.core.memory_store import MemoryStore


def fires(bus, type="x"):
    seen = []
    asyncio.run(bus.emit(Event(type, 1, {"seen": seen})))
    return seen


def listening(name):
    def setup(scope):
        scope.on("x", lambda e: e.data["seen"].append(name))

    return setup


def test_unmount_removes_listeners_and_mount_brings_them_back():
    k = Kernel(Bus())
    k.mount(Plugin("a", listening("a")))
    assert fires(k.bus) == ["a"]
    k.unmount("a")
    assert fires(k.bus) == [] and k.state("a") == "disposed"
    k.remount("a")
    assert fires(k.bus) == ["a"] and k.state("a") == "active"


def test_a_prefix_listener_is_removed_too():
    k = Kernel(Bus())
    k.mount(Plugin("a", lambda s: s.on("x*", lambda e: e.data["seen"].append("a"))))
    k.unmount("a")
    assert fires(k.bus) == []
    assert "x*" not in k.bus._subs


def test_registration_order_and_phases_are_kept():
    k = Kernel(Bus())
    k.mount(Plugin("a", listening("a")))
    k.mount(Plugin("b", lambda s: s.on("x", lambda e: e.data["seen"].append("policy"), phase="policy")))
    k.mount(Plugin("c", listening("c")))
    assert fires(k.bus) == ["policy", "a", "c"]


def test_an_existing_install_function_works_unchanged_through_its_scope():
    def install(bus):
        bus.on("x", lambda e: e.data["seen"].append("old"))

    k = Kernel(Bus())
    k.mount(Plugin("old", install))
    assert fires(k.bus) == ["old"]
    k.unmount("old")
    assert fires(k.bus) == []


def test_effects_stop_in_reverse_order_on_unmount():
    log = []

    def setup(scope):
        scope.effect(lambda: (log.append("start1"), lambda: log.append("stop1"))[1])
        scope.effect(lambda: (log.append("start2"), lambda: log.append("stop2"))[1])

    k = Kernel(Bus())
    k.mount(Plugin("a", setup))
    k.unmount("a")
    assert log == ["start1", "start2", "stop2", "stop1"]


def test_one_failing_disposer_does_not_stop_the_others():
    log = []

    def boom():
        raise RuntimeError("no")

    def setup(scope):
        scope.add(lambda: log.append("first"))
        scope.add(boom)
        scope.on("x", lambda e: e.data["seen"].append("a"))

    k = Kernel(Bus())
    k.mount(Plugin("a", setup))
    k.unmount("a")
    assert log == ["first"] and fires(k.bus) == []
    assert k.state("a") == "disposed"


def test_a_plugin_that_fails_to_start_leaves_nothing_and_reports_why():
    def setup(scope):
        scope.on("x", lambda e: e.data["seen"].append("half"))
        raise RuntimeError("bad config")

    k = Kernel(Bus())
    k.mount(Plugin("a", setup))
    assert k.state("a") == "failed" and "bad config" in k.status()[0]["error"]
    assert fires(k.bus) == []


def test_a_required_plugin_that_fails_stops_the_build():
    def setup(_):
        raise RuntimeError("bad")

    with pytest.raises(PluginError, match="policy"):
        Kernel(Bus()).mount(Plugin("policy", setup, required=True))


def test_mounting_the_same_name_twice_is_refused():
    k = Kernel(Bus())
    k.mount(Plugin("a", listening("a")))
    with pytest.raises(PluginError):
        k.mount(Plugin("a", listening("a")))


def test_a_plugin_waits_for_what_it_needs_and_says_so():
    k = Kernel(Bus())
    k.mount(
        Plugin("consumer", lambda s: s.on("x", lambda e: e.data["seen"].append(s.service("store"))), needs=("store",))
    )
    assert k.state("consumer") == "pending"
    assert k.status()[0]["waiting_for"] == ["store"]
    assert fires(k.bus) == []
    k.mount(Plugin("provider", lambda s: s.provide("store", "S")))
    assert k.state("consumer") == "active" and fires(k.bus) == ["S"]


def test_losing_a_provider_sends_its_consumers_back_to_waiting_and_a_new_one_revives_them():
    k = Kernel(Bus())
    k.mount(Plugin("provider", lambda s: s.provide("store", "S")))
    k.mount(Plugin("consumer", listening("c"), needs=("store",)))
    k.unmount("provider")
    assert k.state("consumer") == "pending" and fires(k.bus) == []
    k.remount("provider")
    assert k.state("consumer") == "active" and fires(k.bus) == ["c"]


def test_a_chain_of_needs_goes_down_and_up_together():
    k = Kernel(Bus())
    k.mount(Plugin("a", lambda s: s.provide("A", 1)))
    k.mount(Plugin("b", lambda s: s.provide("B", 2), needs=("A",)))
    k.mount(Plugin("c", listening("c"), needs=("B",)))
    k.unmount("a")
    assert [k.state(n) for n in "bc"] == ["pending", "pending"]
    k.remount("a")
    assert [k.state(n) for n in "abc"] == ["active", "active", "active"] and fires(k.bus) == ["c"]


def test_plugins_that_need_each_other_wait_rather_than_loop():
    k = Kernel(Bus())
    k.mount(Plugin("a", lambda s: s.provide("A", 1), needs=("B",)))
    k.mount(Plugin("b", lambda s: s.provide("B", 2), needs=("A",)))
    assert k.state("a") == "pending" and k.state("b") == "pending"


def test_providing_a_name_already_taken_fails_that_plugin_only():
    k = Kernel(Bus())
    k.mount(Plugin("a", lambda s: s.provide("store", 1)))
    k.mount(Plugin("b", lambda s: s.provide("store", 2)))
    assert k.state("b") == "failed" and k.service("store") == 1


def test_owned_registry_entries_leave_and_return_with_the_plugin():
    tools = {"t": "THE TOOL", "other": "STAYS"}
    k = Kernel(Bus(), registries={"tools": tools})
    k.mount(Plugin("a", lambda s: None, owns={"tools": ["t"]}))
    assert tools == {"t": "THE TOOL", "other": "STAYS"}
    k.unmount("a")
    assert tools == {"other": "STAYS"}
    k.remount("a")
    assert tools["t"] == "THE TOOL"


def test_a_waiting_plugin_does_not_offer_what_it_owns():
    tools = {"t": "THE TOOL"}
    k = Kernel(Bus(), registries={"tools": tools})
    k.mount(Plugin("a", lambda s: None, needs=("nope",), owns={"tools": ["t"]}))
    assert tools == {}


def test_unmount_when_quiet_waits_for_the_current_step():
    async def scenario():
        k = Kernel(Bus())
        k.mount(Plugin("a", listening("a")))
        await k.bus.emit(Event("step.start", 1, {}))
        waiting = asyncio.create_task(k.unmount_when_quiet("a", timeout=2))
        await asyncio.sleep(0.05)
        assert k.state("a") == "active"
        await k.bus.emit(Event("step.end", 1, {"calls": []}))
        await waiting
        assert k.state("a") == "disposed"

    asyncio.run(scenario())


def test_a_turn_that_died_mid_step_does_not_hold_up_unloading():
    async def scenario():
        k = Kernel(Bus())
        k.mount(Plugin("a", listening("a")))

        async def dies():
            await k.bus.emit(Event("step.start", 1, {}))
            raise RuntimeError("crashed before step.end")

        with pytest.raises(RuntimeError):
            await asyncio.create_task(dies())
        await asyncio.wait_for(k.unmount_when_quiet("a", timeout=30), 1)
        assert k.state("a") == "disposed"

    asyncio.run(scenario())


def test_an_unload_that_cannot_find_a_quiet_moment_is_refused_and_changes_nothing():
    async def scenario():
        k = Kernel(Bus())
        k.mount(Plugin("a", listening("a")))
        await k.bus.emit(Event("step.start", 1, {}))
        with pytest.raises(PluginBusy):
            await k.unmount_when_quiet("a", timeout=0.05)
        assert k.state("a") == "active"
        await k.bus.emit(Event("step.end", 1, {"calls": []}))  # a refused unload must not fire later
        assert k.state("a") == "active"

    asyncio.run(scenario())


def test_an_unload_lands_between_the_steps_of_a_chat_that_never_pauses():
    """Nothing yields between one step and the next, so a task polling for a quiet moment would never see this gap."""

    async def scenario():
        k = Kernel(Bus())
        in_tool, tools_run, unloaded_after = asyncio.Event(), [], []
        k.mount(Plugin("a", lambda s: s.add(lambda: unloaded_after.append((len(tools_run), in_tool.is_set())))))

        async def work(_):
            in_tool.set()
            await asyncio.sleep(0.05)
            tools_run.append(1)
            in_tool.clear()
            return ToolResult(text="done")

        steps = [{"tool_calls": [call(str(i), "work")]} for i in range(3)]
        turn = asyncio.create_task(
            run_turn(
                1,
                model=ScriptedModel(*steps, {"content": "finished"}),
                store=MemoryStore(),
                tools=FakeTools(work=work),
                bus=k.bus,
                input={"text": "go"},
            )
        )
        await in_tool.wait()
        await k.unmount_when_quiet("a", timeout=5)
        await turn
        assert unloaded_after == [(1, False)]

    asyncio.run(scenario())


def test_async_setup_and_cleanups_are_refused_not_silently_skipped():
    async def setup(scope):
        scope.on("x", lambda e: None)

    async def stop():
        pass

    k = Kernel(Bus())
    k.mount(Plugin("async_setup", setup))
    k.mount(Plugin("async_cleanup", lambda s: s.add(stop)))
    k.mount(Plugin("async_effect", lambda s: s.effect(stop)))
    assert {name: k.state(name) for name in ("async_setup", "async_cleanup", "async_effect")} == dict.fromkeys(
        ("async_setup", "async_cleanup", "async_effect"), "failed"
    )


def test_a_stopped_plugin_cannot_register_anything_more():
    k = Kernel(Bus())
    kept = []
    k.mount(Plugin("a", kept.append))
    k.unmount("a")
    with pytest.raises(PluginError):
        kept[0].on("x", lambda e: e.data["seen"].append("leak"))
    assert fires(k.bus) == []


def test_a_setup_that_mounts_a_plugin_fails_cleanly_and_leaves_the_kernel_working():
    k = Kernel(Bus())
    k.mount(Plugin("parent", lambda s: k.mount(Plugin("child", listening("child")))))
    assert k.state("parent") == "failed" and "starting or stopping" in k.status()[0]["error"]
    k.mount(Plugin("next", listening("next")))
    assert fires(k.bus) == ["next"]


def test_around_wraps_a_call_in_order_and_can_retry():
    bus = Bus()
    log, tries = [], []

    async def outer(data, next):
        log.append("outer in")
        out = await next()
        log.append("outer out")
        return out

    async def retry(data, next):
        try:
            return await next()
        except RuntimeError:
            return await next()

    async def inner():
        tries.append(1)
        if len(tries) == 1:
            raise RuntimeError("flaky")
        return "ok"

    bus.around("thing", outer)
    bus.around("thing", retry)
    assert asyncio.run(bus.through("thing", {}, inner)) == "ok"
    assert log == ["outer in", "outer out"] and len(tries) == 2


def test_a_broken_wrapper_is_skipped_and_the_call_still_runs():
    bus = Bus()

    async def broken(data, next):
        raise RuntimeError("bug in the wrapper")

    async def inner():
        return "ok"

    bus.around("thing", broken)
    assert asyncio.run(bus.through("thing", {}, inner)) == "ok"


def test_a_failure_in_the_call_itself_reaches_the_caller():
    bus = Bus()

    async def passing(data, next):
        return await next()

    async def inner():
        raise ValueError("real failure")

    bus.around("thing", passing)
    with pytest.raises(ValueError):
        asyncio.run(bus.through("thing", {}, inner))


def test_around_is_removed_with_its_plugin():
    k = Kernel(Bus())

    async def wrap(data, next):
        return "wrapped"

    async def inner():
        return "plain"

    k.mount(Plugin("a", lambda s: s.around("thing", wrap)))
    assert asyncio.run(k.bus.through("thing", {}, inner)) == "wrapped"
    k.unmount("a")
    assert asyncio.run(k.bus.through("thing", {}, inner)) == "plain"


def test_a_remounted_plugin_keeps_its_place_in_the_order():
    k = Kernel(Bus())
    k.mount(Plugin("first", listening("first")))
    k.mount(Plugin("second", listening("second")))
    k.unmount("first")
    k.remount("first")
    assert fires(k.bus) == ["first", "second"]
