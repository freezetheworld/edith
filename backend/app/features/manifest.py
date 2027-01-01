"""One manifest per plugin group: `app/**/FEATURE.toml`, discovered here. This is the only place a plugin is declared.

A FEATURE.toml says what a plugin is (title, summary, group), what it owns (the modules whose @tool, @command and
@section registrations belong to it, its panels, and the mission nodes it adds to /claude), how it starts (`install`, a `module:function` that receives the
plugin's Scope), what it waits for (`needs`, services the host provides), where it sits in the order (`order`, and
`after`: plugins it must come after, checked when the manifests load), whether the system can run without it, and who
authenticates its router (`auth`, default `"api_token"`; `"own"` means the plugin checks its own callers — the phone
facade holds device tokens, not the dashboard's token, so it must be mounted outside `require_token`).

`wiring.build_kernel` mounts every manifest plugin in that order, `plugin_catalog.about()` describes it,
`app/agent/__init__.py` imports its modules, and `main.py` mounts its router (a gated one 404s while the plugin is off).
A file may describe several plugins (tokens: receipts, compress, dedupe and rereads).
"""

import importlib
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

APP = Path(__file__).resolve().parents[1]  # backend/app
PREFIX = "app"
DEFAULT_ORDER = 1000  # tool groups: after every plugin that listens on the bus
GROUPS = ("Core", "Safety and limits", "Memory and tokens", "Conversation", "Tools")  # as the Plugins page groups them
# "api_token": mounted behind require_token, like every dashboard route. "own": the plugin checks its own callers (the
# phone facade, which holds device tokens rather than the dashboard's token).
AUTH_KINDS = ("api_token", "own")


@dataclass(frozen=True)
class PanelSpec:
    id: str
    title: str
    summary: str  # one line the model reads: what is in it
    order: int  # left to right default; the browser is 100 and always last
    icon: str = ""
    kind: str = "markdown"  # react:<component> | markdown | table | iframe | artifact
    wide: bool = False
    auto_open_on: tuple[str, ...] = ()  # tools whose use opens the panel by itself
    source: str = ""  # the plugin that provides it


@dataclass(frozen=True)
class NodeSpec:
    """A node the owner can put into a /claude mission (the Nodes panel). The canvas draws it, and selecting it opens
    the sheet the frontend registers for `kind` (frontend: app/(app)/claude/nodes/registry.tsx)."""

    kind: str  # stable id, kept in Mission.nodes; never change it
    label: str
    description: str  # one line the owner reads in the Nodes panel
    icon: str = ""
    singleton: bool = True  # at most one per mission
    source: str = ""  # the plugin that provides it


@dataclass(frozen=True)
class PluginSpec:
    name: str  # stable plugin id; never change it
    title: str
    summary: str
    group: str
    caution: str = ""  # what you give up by switching it off, shown before it happens
    modules: tuple[str, ...] = ()  # imported; every @tool / @command / @section in them belongs to this plugin
    router: str = ""  # "<module>:<attr>", mounted under /api/v1 behind require_token
    auth: str = "api_token"  # "api_token" (the dashboard's token, the default) or "own" (the plugin checks its own callers)
    gate: bool = False  # router answers 404 while the plugin is switched off (false for owner-UI routers)
    install: str = ""  # "<module>:<function>", called with the plugin's Scope; empty = it only owns registrations
    needs: tuple[str, ...] = ()  # services the host provides (store, approve, db, load_agent, tokens_used)
    order: int = DEFAULT_ORDER  # mount order = rank: who goes first inside a bus phase
    after: tuple[str, ...] = ()  # plugins this one must be mounted after; a manifest that breaks this does not load
    required: bool = False  # the system cannot run without it: it cannot be switched off, and a failed start is raised
    # docs/53 Phase 3: "core" is always on, benched and documented; "extension" stays in the repo but starts switched off
    # until the owner turns it on from the Plugins page.
    tier: str = "core"
    folder: str = ""  # under app/, e.g. "features/devices/adb"; "" for app/FEATURE.toml (the core plugins)
    panels: tuple[PanelSpec, ...] = ()
    nodes: tuple[NodeSpec, ...] = ()

    @property
    def package(self) -> str:
        return ".".join(part for part in (PREFIX, self.folder.replace("/", ".")) if part and part != ".")

    def module(self, name: str) -> str:
        return f"{self.package}.{name}"

    def module_paths(self) -> set[str]:
        return {self.module(m) for m in self.modules}

    def resolve(self, ref: str) -> object:
        """A "module:attr" reference, relative to this plugin's folder."""
        module, _, attr = ref.partition(":")
        return getattr(importlib.import_module(self.module(module)), attr)

    def setup(self) -> Callable:
        return self.resolve(self.install) if self.install else (lambda scope: None)


def _panel(data: dict, plugin: str) -> PanelSpec:
    return PanelSpec(
        id=str(data["id"]),
        title=str(data["title"]),
        summary=str(data["summary"]),
        order=int(data.get("order", 90)),
        icon=str(data.get("icon", "")),
        kind=str(data.get("kind", "markdown")),
        wide=bool(data.get("wide", False)),
        auto_open_on=tuple(data.get("auto_open_on", ())),
        source=plugin,
    )


def _node(data: dict, plugin: str) -> NodeSpec:
    return NodeSpec(
        kind=str(data["kind"]),
        label=str(data["label"]),
        description=str(data.get("description", "")),
        icon=str(data.get("icon", "")),
        singleton=bool(data.get("singleton", True)),
        source=plugin,
    )


def _plugin(data: dict, folder: str) -> PluginSpec:
    name = str(data["name"])
    return PluginSpec(
        name=name,
        title=str(data.get("title", "")),
        summary=str(data.get("summary", "")),
        group=str(data.get("group", "Tools")),
        caution=str(data.get("caution", "")),
        modules=tuple(data.get("modules", ())),
        router=str(data.get("router", "")),
        auth=str(data.get("auth", "api_token")),
        gate=bool(data.get("gate", False)),
        install=str(data.get("install", "")),
        needs=tuple(data.get("needs", ())),
        order=int(data.get("order", DEFAULT_ORDER)),
        after=tuple(data.get("after", ())),
        required=bool(data.get("required", False)),
        tier=str(data.get("tier", "core")),
        folder=folder,
        panels=tuple(_panel(p, name) for p in data.get("panels", [])),
        nodes=tuple(_node(n, name) for n in data.get("nodes", [])),
    )


TIERS = ("core", "extension")


def check(specs: list[PluginSpec]) -> None:
    """Names are unique, groups are known, and every `after` names a plugin that really is mounted earlier. Moving a plugin in the
    order without updating what depends on it fails here, at startup, instead of silently changing behaviour."""
    by_name: dict[str, PluginSpec] = {}
    for spec in specs:
        if spec.name in by_name:
            raise ValueError(f"Two features call themselves {spec.name!r}: plugin names must be unique.")
        by_name[spec.name] = spec
        if spec.group not in GROUPS:
            raise ValueError(f"{spec.name!r} is in group {spec.group!r}; use one of {', '.join(GROUPS)}.")
        if spec.auth not in AUTH_KINDS:
            raise ValueError(f"{spec.name!r} has auth {spec.auth!r}; use one of {', '.join(AUTH_KINDS)}.")
        if spec.tier not in TIERS:
            raise ValueError(f"{spec.name!r} has tier {spec.tier!r}; use one of {', '.join(TIERS)}.")
        if spec.tier == "extension" and spec.required:
            raise ValueError(f"{spec.name!r} is required, so it cannot be an extension.")
    for spec in specs:
        for earlier in spec.after:
            other = by_name.get(earlier)
            if other is None:
                raise ValueError(f"{spec.name!r} must come after {earlier!r}, but no plugin has that name.")
            if other.order >= spec.order:
                raise ValueError(
                    f"{spec.name!r} (order {spec.order}) must be mounted after {earlier!r} (order {other.order})."
                )


@lru_cache(maxsize=1)
def _load() -> tuple[PluginSpec, ...]:
    specs: list[PluginSpec] = []
    for path in sorted(APP.rglob("FEATURE.toml")):
        folder = path.parent.relative_to(APP).as_posix().strip(".")
        with path.open("rb") as f:
            data = tomllib.load(f)
        specs.extend(_plugin(entry, folder) for entry in data.get("plugins", []))
    check(specs)
    # Stable: plugins with the same order keep their file order, so tool groups mount as they always have.
    return tuple(sorted(specs, key=lambda s: s.order))


def plugins() -> tuple[PluginSpec, ...]:
    """Every plugin, in mount order."""
    return _load()


def by_name(name: str) -> PluginSpec | None:
    return next((p for p in _load() if p.name == name), None)


def import_modules() -> None:
    """Import every plugin's modules, registering its tools, commands and sections."""
    for spec in _load():
        for path in spec.module_paths():
            importlib.import_module(path)


def tool_groups() -> dict[str, str]:
    """Module path → plugin name: how a registered tool or command finds its owner."""
    return {path: spec.name for spec in _load() for path in spec.module_paths()}


def panel_owners() -> dict[str, list[str]]:
    """Plugin name → the panel ids it provides (unloading the plugin takes the panel away)."""
    return {spec.name: [p.id for p in spec.panels] for spec in _load() if spec.panels}


def panels() -> list[PanelSpec]:
    """Every manifest panel, in left-to-right order."""
    return sorted((p for spec in _load() for p in spec.panels), key=lambda p: p.order)


def nodes() -> list[NodeSpec]:
    """Every mission node any plugin declares (`[[plugins.nodes]]`), in manifest order; kinds are unique."""
    seen: dict[str, NodeSpec] = {}
    for spec in _load():
        for node in spec.nodes:
            if node.kind in seen:
                raise ValueError(f"Two plugins declare the mission node {node.kind!r}: {seen[node.kind].source} and {spec.name}.")
            seen[node.kind] = node
    return list(seen.values())
