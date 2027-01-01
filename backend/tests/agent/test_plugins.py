"""The real wiring as plugins: everything can leave and come back, and removing the safety check refuses everything."""

import asyncio
import dataclasses
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app import wiring
from app.agent.commands import COMMANDS
from app.agent.context import SECTIONS
from app.agent.registry import TOOLS
from app.core import Event
from app.features import manifest
from app.features.panels.registry import PANELS


@pytest.fixture
def kernel():
    built = wiring.build_kernel(None, titles=False)
    yield built
    for row in built.status():  # the registries are global: leave them as they were
        if row["state"] != "active":
            built.remount(row["name"])


@pytest.fixture
def kernel_with_title():
    built = wiring.build_kernel(None, titles=True)
    yield built
    for row in built.status():
        if row["state"] != "active":
            built.remount(row["name"])


def snapshot(k):
    return {t: sorted(s.fn.__qualname__ for s in subs) for t, subs in k.bus._subs.items()}


def names(k):
    return [row["name"] for row in k.status()]


def test_everything_starts(kernel):
    assert {row["state"] for row in kernel.status()} == {"active"}
    assert {"policy", "budget", "receipts", "goal", "tools.web", "tools.code"} <= set(names(kernel))


def test_every_plugin_can_leave_and_come_back_leaving_nothing_behind(kernel):
    before = (snapshot(kernel), set(TOOLS), set(SECTIONS), set(COMMANDS))
    for name in names(kernel):
        kernel.unmount(name)
        kernel.remount(name)
        assert (snapshot(kernel), set(TOOLS), set(SECTIONS), set(COMMANDS)) == before, name


def test_with_all_unloaded_only_the_kernel_itself_and_the_safety_refusal_listen(kernel):
    for name in reversed(names(kernel)):
        kernel.unmount(name)
    assert set(kernel.bus._subs) == {"step.start", "step.end", "turn.end", "tool.call"}
    assert not [s for s in kernel.bus._subs["tool.call"] if s.phase != 0]


def test_a_tool_group_leaves_and_returns_whole(kernel):
    assert "web_search" in TOOLS
    kernel.unmount("tools.web")
    assert "web_search" not in TOOLS and "web_fetch" not in TOOLS
    kernel.remount("tools.web")
    assert "web_search" in TOOLS and "web_fetch" in TOOLS


def _asks(kernel):
    call = Event("tool.call", 1, {"id": "a", "name": "web_search", "args": {}})
    return asyncio.run(kernel.bus.emit(call))


def test_without_the_safety_check_every_tool_is_refused(kernel):
    kernel.unmount("policy")
    outcome = _asks(kernel)
    assert outcome.deny and "safety check is not loaded" in outcome.deny.reason


def test_bringing_the_safety_check_back_lifts_the_refusal(kernel):
    kernel.unmount("policy")
    kernel.remount("policy")
    refusals = [s for s in kernel.bus._subs["tool.call"] if s.fn.__name__ == "refuse"]
    assert not refusals


def test_the_plugin_list_is_visible_over_the_api():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        rows = client.get("/api/v1/agent/plugins").json()["data"]
    assert any(r["name"] == "policy" and r["required"] for r in rows)
    assert all(r["state"] == "active" for r in rows)


ALL_PLUGINS = [p.name for p in manifest.plugins()]  # every plugin is declared in a FEATURE.toml


def full_state(k):
    return snapshot(k), set(TOOLS), set(SECTIONS), set(COMMANDS), set(PANELS)


def test_the_plugin_list_is_exactly_what_we_expect(kernel_with_title):
    assert sorted(names(kernel_with_title)) == sorted(ALL_PLUGINS)


# A page-only plugin (no modules, an ungated router: the network map) owns nothing in the kernel to unload.
UNLOADABLE = [p.name for p in manifest.plugins() if p.modules or p.gate or p.install or p.panels or p.nodes]


@pytest.mark.parametrize("name", UNLOADABLE)
def test_unloading_really_removes_something_and_reloading_restores_it_exactly(kernel_with_title, name):
    before = full_state(kernel_with_title)
    kernel_with_title.unmount(name)
    assert kernel_with_title.state(name) == "disposed"
    assert full_state(kernel_with_title) != before, f"{name} removed nothing"
    kernel_with_title.remount(name)
    assert kernel_with_title.state(name) == "active"
    assert full_state(kernel_with_title) == before, f"{name} did not come back exactly"


def test_every_tool_has_exactly_one_owning_plugin(kernel):
    owners: dict[str, list[str]] = {}
    for name, entry in kernel._entries.items():
        for tool_name in entry.plugin.owns.get("tools", ()):
            owners.setdefault(tool_name, []).append(name)
    app_tools = [name for name, tool in TOOLS.items() if tool.handler.__module__.startswith("app.")]
    assert len(app_tools) >= 84
    assert {t: owners.get(t, []) for t in app_tools if len(owners.get(t, [])) != 1} == {}
    sections = [n for entry in kernel._entries.values() for n in entry.plugin.owns.get("sections", ())]
    assert sorted(sections) == sorted(SECTIONS)  # every prompt section leaves with exactly one plugin


def test_a_plugin_mounted_before_what_it_must_follow_does_not_load():
    """Mount order decides who acts first (dedupe must see the safety check's verdict). It is declared with `after`
    and checked when the manifests load, so moving a plugin cannot silently change behaviour."""
    specs = list(manifest.plugins())
    dedupe = next(s for s in specs if s.name == "dedupe")
    assert "policy" in dedupe.after
    moved = [s if s is not dedupe else dataclasses.replace(s, order=1) for s in specs]
    with pytest.raises(ValueError, match="must be mounted after 'policy'"):
        manifest.check(moved)
    ranks = {row["name"]: i for i, row in enumerate(wiring.build_kernel(None).status())}
    assert all(ranks[s.name] > ranks[a] for s in specs for a in s.after)


def test_a_newer_kernel_takes_over_the_registries_and_the_old_one_cannot_take_from_it():
    """Two kernels over the same global tables used to take entries from each other: tools vanished for good."""
    old = wiring.build_kernel(None, titles=False)
    old.unmount("tools.web")
    assert "web_search" not in TOOLS
    new = wiring.build_kernel(None, titles=False)
    assert "web_search" in TOOLS  # what the old kernel was holding came back
    old.remount("tools.web")
    old.unmount("tools.web")
    assert "web_search" in TOOLS  # the detached kernel changes nothing shared
    new.unmount("tools.web")
    assert "web_search" not in TOOLS
    new.remount("tools.web")
    assert "web_search" in TOOLS


def test_runtime_tools_leave_and_return_with_their_plugin(kernel):
    """Pack scripts and MCP tools appear while the app runs; switching off their plugin must still take them away."""
    from app.agent import registry
    from app.agent.types import Tool, ToolResult

    async def run(args, ctx):
        return ToolResult("ok")

    registry.runtime_tool("packs", Tool("mcp_test_echo", "Echo.", {"type": "object", "properties": {}}, run))
    try:
        kernel.unmount("packs")
        assert "mcp_test_echo" not in TOOLS
        registry.runtime_tool("packs", Tool("mcp_test_late", "Late.", {"type": "object", "properties": {}}, run))
        assert "mcp_test_late" not in TOOLS  # added while its plugin is off: held back at once
        kernel.remount("packs")
        assert {"mcp_test_echo", "mcp_test_late"} <= set(TOOLS)
    finally:
        registry.drop_runtime_tool("mcp_test_echo")
        registry.drop_runtime_tool("mcp_test_late")
    assert "mcp_test_echo" not in TOOLS


def test_every_module_imports_on_its_own():
    """A circular import only shows when a module is imported first, so each gets a fresh process."""
    root = Path(__file__).parents[2]
    modules = [
        ".".join(path.relative_to(root).with_suffix("").parts).removesuffix(".__init__")
        for path in (root / "app").rglob("*.py")
    ]

    def failure(module: str) -> str | None:
        run = subprocess.run(
            [sys.executable, "-c", f"import {module}"], cwd=root, capture_output=True, text=True, timeout=120
        )
        return f"{module}: {run.stderr.strip().splitlines()[-1]}" if run.returncode else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert [f for f in pool.map(failure, modules) if f] == []


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def _state(client, name):
    rows = client.get("/api/v1/agent/plugins").json()["data"]
    return next(r["state"] for r in rows if r["name"] == name)


def test_a_plugin_can_be_unloaded_and_reloaded_over_the_api(client):
    assert "web_search" in TOOLS
    try:
        assert client.post("/api/v1/agent/plugins/tools.web/unload").status_code == 200
        assert _state(client, "tools.web") == "disposed" and "web_search" not in TOOLS
    finally:
        reloaded = client.post("/api/v1/agent/plugins/tools.web/reload")
    assert reloaded.status_code == 200 and reloaded.json()["data"]["state"] == "active"
    assert "web_search" in TOOLS


def test_reloading_an_active_plugin_leaves_it_active(client):
    assert client.post("/api/v1/agent/plugins/dedupe/reload").json()["data"]["state"] == "active"


@pytest.mark.parametrize("name", ["policy", "projector", "context"])
@pytest.mark.parametrize("action", ["unload", "reload"])
def test_required_plugins_cannot_be_switched_off_over_the_api(client, name, action):
    assert client.post(f"/api/v1/agent/plugins/{name}/{action}").status_code == 409
    assert _state(client, name) == "active"


def test_an_unknown_plugin_is_a_404(client):
    assert client.post("/api/v1/agent/plugins/nope/unload").status_code == 404


def test_unloading_all_then_reloading_restores_full_state(kernel):
    """Cycle every extension once (all out, then all back in) and verify full state."""
    initial = (snapshot(kernel), set(TOOLS), set(SECTIONS), set(COMMANDS))
    all_names = names(kernel)
    for name in reversed(all_names):
        kernel.unmount(name)
    for name in all_names:
        kernel.remount(name)
    assert (snapshot(kernel), set(TOOLS), set(SECTIONS), set(COMMANDS)) == initial


def test_a_plugin_switched_off_stays_off_after_a_restart_and_required_ones_cannot_be():
    from fastapi.testclient import TestClient

    from app.agent import plugin_catalog, runner
    from app.main import app

    with TestClient(app) as client:
        assert client.post("/api/v1/agent/plugins/title/unload").status_code == 200
        try:
            runner._kernel = None  # what a restart does
            assert runner.get_kernel().state("title") == "disposed"
            row = next(r for r in client.get("/api/v1/agent/plugins").json()["data"] if r["name"] == "title")
            assert row["state"] == "disposed" and row["title"] == "Chat titles"
            assert client.post("/api/v1/agent/plugins/policy/unload").status_code == 409
        finally:
            assert client.post("/api/v1/agent/plugins/title/reload").status_code == 200
    assert "title" not in plugin_catalog.switched_off()


def test_every_plugin_is_described_for_the_person():
    from app.agent import runner

    described = {spec.name: spec.title for spec in manifest.plugins()}
    rows = runner.get_kernel().status()
    assert sorted(r["name"] for r in rows) == sorted(described)
    assert all(described[r["name"]] for r in rows)  # every feature says what it is
