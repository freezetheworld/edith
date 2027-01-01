"""Every plugin on one kernel, built from the manifests. The runner builds it once; tests build their own.

Nothing here names a plugin. Each FEATURE.toml says what a plugin owns, how it starts, what it needs and where it sits in
the order (app/features/manifest.py). This file only provides the services plugins ask for and mounts them in order.
"""

from sqlmodel import Session

import app.agent  # noqa: F401  (imports every manifest module, so every registration exists before ownership is read)
from app.agent import registry
from app.agent.adapters.store_sql import SqlStore
from app.agent.adapters.tools_registry import detached
from app.agent.commands import COMMANDS
from app.agent.context import SECTION_MODULES, SECTIONS
from app.agent.registry import TOOLS
from app.core import Bus, Kernel, Plugin
from app.features import manifest
from app.features.panels.registry import PANELS
from app.features.safety.plugin import Approver
from app.foundation.db import engine
from app.providers import client as providers


def _owns(spec: manifest.PluginSpec) -> dict[str, list[str]]:
    """Everything a plugin's modules registered (tools, commands, prompt sections), plus the panels its manifest names.
    Ownership follows the module that made the registration, so plugin names stay put when code moves."""
    mods = spec.module_paths()
    owns = {
        "tools": [n for n, t in TOOLS.items() if (t.module or t.handler.__module__) in mods],
        "commands": [n for n, c in COMMANDS.items() if (c.module or c.handler.__module__) in mods],
        "sections": [n for n, s in SECTIONS.items() if SECTION_MODULES.get(n, getattr(s, "__module__", "")) in mods],
        "panels": manifest.panel_owners().get(spec.name, []),
    }
    return {name: keys for name, keys in owns.items() if keys}


def services(approve: Approver) -> dict[str, object]:
    """What plugins may ask for with `needs`. Passed in, not imported by the plugins, so tests can swap them."""
    return {
        "approve": approve,
        "store": SqlStore(),
        "db": lambda: Session(engine),
        "load_agent": detached,
        "tokens_used": providers.tokens_used,
    }


def build_kernel(approve: Approver, titles: bool = True) -> Kernel:
    kernel = Kernel(Bus(), registries={"tools": TOOLS, "sections": SECTIONS, "commands": COMMANDS, "panels": PANELS})
    for name, service in services(approve).items():
        kernel.provide(name, service)
    registry.attach_kernel(kernel.adopt, kernel.disown)  # pack scripts and MCP tools follow their plugin
    for spec in manifest.plugins():  # already in mount order, with every `after` checked
        if spec.name == "title" and not titles:
            continue
        kernel.mount(Plugin(spec.name, spec.setup(), needs=spec.needs, owns=_owns(spec), required=spec.required))
    return kernel


def take_over(kernel: Kernel) -> Kernel:
    """Make this kernel the owner of the shared registries again, if another one (a test's) took them meanwhile."""
    if not kernel.owns_tables():
        kernel.claim()
        registry.attach_kernel(kernel.adopt, kernel.disown)
    return kernel


def build_bus(approve: Approver, titles: bool = True) -> Bus:
    return build_kernel(approve, titles).bus
