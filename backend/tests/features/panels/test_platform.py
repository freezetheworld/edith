"""The platform rules (docs/18 §7.6): the manifest is the one source, so nothing can be added and left unreachable.

Four guards, one each: every manifest tool reachable, every panel kind renderable, every manifest router mounted
(gated ones hiding with their plugin), every command group shown in /help.
"""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.commands import COMMANDS, GROUPS
from app.agent.registry import PROFILES, TOOLS
from app.features import manifest
from app.features.packs import loader as packs
from app.features.panels.registry import PANELS
from app.main import app

ROOT = Path(__file__).parents[4]  # the repo: the frontend sits beside the backend
GENERIC_KINDS = {"markdown", "table", "iframe", "artifact"}


def test_every_manifest_tool_is_reachable_from_a_profile_or_mode():
    groups = manifest.tool_groups()
    every_pack = set(packs.all_packs())
    reachable: set[str] = set()
    for profile_id in PROFILES:
        reachable.update(t.name for t in packs.visible_tools(profile_id, every_pack))  # its own tools, packs unlocked
    reachable.update(s["function"]["name"] for s in packs.schemas("assistant", ()))  # plus what every chat gets anyway
    from app.features.orchestra import scheduler

    reachable.update(scheduler.ATTEMPT_TOOLS + scheduler.REVIEW_TOOLS)  # granted per orchestrated attempt (extra_tools)
    missing = [name for name, t in TOOLS.items() if t.handler.__module__ in groups and name not in reachable]
    assert missing == [], "no profile or mode can ever use these manifest tools"


def _frontend_panels_text() -> str:
    """Where the frontend names its panel renderers: registry.tsx once panels are manifest-driven; before that, the
    PanelId union in lib/panels.ts lists every panel the dashboard can draw."""
    registry = ROOT / "frontend/src/app/(app)/agent/panels/registry.tsx"
    if registry.is_file():
        return registry.read_text()
    return (ROOT / "frontend/src/lib/panels.ts").read_text()


def test_every_panel_kind_has_a_renderer():
    text = _frontend_panels_text()
    for pid, panel in PANELS.items():
        if panel.kind == "":
            assert pid == "chat"  # only the chat has no kind: the dashboard renders it itself
            continue
        if panel.kind in GENERIC_KINDS:
            continue
        assert panel.kind.startswith("react:"), (pid, panel.kind)
        key = panel.kind.removeprefix("react:")
        assert re.search(rf"^\s*{re.escape(key)}\s*:", text, re.M) or f'"{key}"' in text, (pid, key)


def _paths(routes: list, prefix: str = "") -> set[str]:
    """Every path a router or its nested includes contribute (this FastAPI mounts includes lazily)."""
    out: set[str] = set()
    for route in routes:
        path = getattr(route, "path", None)
        if path is not None:
            out.add(prefix + path)
            continue
        inner = getattr(route, "original_router", None)  # an include: apply its prefix and walk it
        if inner is not None:
            extra = getattr(getattr(route, "include_context", None), "prefix", "") or ""
            out |= _paths(inner.routes, prefix + extra)
    return out


def test_every_manifest_router_is_mounted_and_a_gated_one_hides_with_its_plugin():
    mounted = _paths(app.routes)
    with_router = [spec for spec in manifest.plugins() if spec.router]
    assert {spec.name for spec in with_router} >= {"tools.web", "tools.youtube", "panels"}  # features do carry routers
    for spec in with_router:
        router = spec.resolve(spec.router)
        missing = sorted(p for p in _paths(router.routes) if f"/api/v1{p}" not in mounted)
        assert missing == [], f"{spec.name}'s router is not mounted: {missing}"

    gated = manifest.by_name("tools.youtube")  # gate = true: the router is there only while the plugin is
    router = gated.resolve(gated.router)
    path = "/api/v1" + next(r.path for r in router.routes if "GET" in r.methods)
    with TestClient(app) as client:
        assert client.get(path).status_code == 200
        try:
            client.post(f"/api/v1/agent/plugins/{gated.name}/unload")
            assert client.get(path).status_code == 404  # switched off: the router is not there
        finally:
            client.post(f"/api/v1/agent/plugins/{gated.name}/reload")
        assert client.get(path).status_code == 200


def test_every_command_group_appears_in_help():
    assert [c.name for c in COMMANDS.values() if c.group not in GROUPS] == []
