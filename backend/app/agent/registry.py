"""Tools and profiles register themselves here. Adding a capability = write a function with @tool and name it in a profile.

Tools that appear while the app runs (pack scripts, MCP servers) register with runtime_tool(owner, tool): the kernel
adopts them for that plugin, so switching the plugin off takes them away like any other tool it owns.
"""

import sys
from collections.abc import Callable

from app.agent.types import READ, DescribeFn, Handler, Profile, RiskFn, Tool

TOOLS: dict[str, Tool] = {}
PROFILES: dict[str, Profile] = {}
RUNTIME: dict[str, str] = {}  # runtime tool name -> the plugin that owns it

# Set by the kernel that owns TOOLS (wiring.build_kernel): (adopt, disown), each called with (plugin, registry, key).
_kernel_hooks: tuple[Callable[[str, str, str], None], Callable[[str, str, str], None]] | None = None


def caller_module(depth: int = 2) -> str:
    """The module whose code made the registration, which is what decides the owning plugin. More reliable than the
    handler's __module__, which a wrapper defined somewhere else would change."""
    return sys._getframe(depth).f_globals.get("__name__", "")


def tool(
    name: str,
    description: str,
    parameters: dict | None = None,
    risk: str | RiskFn = READ,
    describe: DescribeFn | None = None,
    dynamic: Callable[[Tool], None] | None = None,
):
    module = caller_module()

    def wrap(handler: Handler) -> Handler:
        entry = Tool(
            name,
            description,
            parameters or {"type": "object", "properties": {}},
            handler,
            risk,
            describe,
            dynamic,
            module=module,
        )
        if dynamic:
            dynamic(entry)  # build the current description and parameters once, at registration
        TOOLS[name] = entry
        return handler

    return wrap


def profile(p: Profile) -> Profile:
    PROFILES[p.id] = p
    return p


def tools_for(profile_id: str) -> list[Tool]:
    return [TOOLS[n] for n in PROFILES[profile_id].tools if n in TOOLS]


def attach_kernel(adopt: Callable[[str, str, str], None], disown: Callable[[str, str, str], None]) -> None:
    """The newest kernel owns TOOLS. Runtime tools already registered are handed to it at once."""
    global _kernel_hooks
    _kernel_hooks = (adopt, disown)
    for name, owner in RUNTIME.items():
        adopt(owner, "tools", name)


def runtime_tool(owner: str, entry: Tool) -> None:
    """Register a tool that appeared while the app runs. If its plugin is switched off, it is held back at once."""
    TOOLS[entry.name] = entry
    RUNTIME[entry.name] = owner
    if _kernel_hooks:
        _kernel_hooks[0](owner, "tools", entry.name)


def drop_runtime_tool(name: str) -> None:
    owner = RUNTIME.pop(name, None)
    TOOLS.pop(name, None)
    if owner and _kernel_hooks:
        _kernel_hooks[1](owner, "tools", name)
