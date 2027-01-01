"""Agent-mode tools: EDITH can inspect, create, change, duplicate and delete custom modes.

A mode is a preset for one conversation, not a second agent or a charter edit. These tools keep the same safety rules
as the owner's mode manager: EDITH is built-in and locked, a mode cannot grant a higher permission ceiling than the
chat that creates or changes it has, and a crew member never manages modes (its parent conversation does).
"""

import json
import re

from app.agent import modes
from app.agent.adapters import rows
from app.agent.adapters.tools_registry import detached
from app.agent.registry import TOOLS, tool
from app.agent.serialize import announce_session
from app.agent.types import ACT, ToolContext, ToolResult
from app.features.packs import loader as packs

SLUG = re.compile(r"[^a-z0-9]+")


def _find(value) -> modes.AgentMode | None:
    text = str(value or "").strip()
    if text.isdigit():
        return modes.get(int(text))
    return next((m for m in modes.MODES.values() if m.slug == text), None)


def _refuse(text: str, summary: str = "Mode change refused") -> ToolResult:
    return ToolResult(text, summary, ok=False)


def _slug(name: str) -> str:
    slug = SLUG.sub("-", name.lower()).strip("-")[:32]
    if len(slug) < 2:
        slug = f"{slug or 'mode'}-mode"
    return slug


def _out(m: modes.AgentMode) -> dict:
    return {
        "id": m.id,
        "slug": m.slug,
        "name": m.name,
        "emoji": m.emoji,
        "description": m.description,
        "instructions": m.instructions,
        "is_builtin": m.is_builtin,
        "is_default": m.is_default,
        "packs_start": m.packs_start,
        "packs_allowed": m.packs_allowed,
        "core_tools": m.core_tools,
        "disabled_tools": m.disabled_tools,
        "tier": m.tier,
        "autonomy_default": m.autonomy_default,
        "autonomy_ceiling": m.autonomy_ceiling,
        "reasoning_default": m.reasoning_default,
        "provider_id": m.provider_id,
        "model": m.model,
        "crew_default": m.crew_default,
        "crew_max": m.crew_max,
        "max_steps": m.max_steps,
        "temperature": m.temperature,
        "tools_count": len(modes.profile_tools(m)),
    }


@tool(
    "mode_list",
    "List every agent mode with its id, slug, instructions, packs/tools and limits. EDITH is built-in and locked.",
    {"type": "object", "properties": {}},
)
async def mode_list(args: dict, ctx: ToolContext) -> ToolResult:
    ordered = sorted(modes.MODES.values(), key=lambda m: (not m.is_default, not m.is_builtin, m.name.lower()))
    return ToolResult(json.dumps([_out(m) for m in ordered], indent=2, ensure_ascii=False), f"{len(ordered)} agent modes")


@tool(
    "mode_catalog",
    "The names a mode can use: packs and their tools, core tool names, tiers, permission levels, crew sizes, reasoning "
    "levels and step/temperature limits. Read it before creating or changing a mode.",
    {"type": "object", "properties": {}},
)
async def mode_catalog(args: dict, ctx: ToolContext) -> ToolResult:
    known = packs.all_packs()
    pack_owned = {t for p in known.values() for t in p.tools}
    payload = {
        "packs": [
            {"name": name, "summary": p.summary, "tools": sorted(p.tools), "source": p.source}
            for name, p in sorted(known.items())
        ],
        "core_tools": sorted(t for t in TOOLS if t not in pack_owned),
        "tiers": ["paid", "free", "any"],
        "autonomy": ["read_only", "ask", "yolo"],
        "crew_sizes": [2, 4, 6, 8],
        "reasoning": ["", "low", "medium", "high"],
        "limits": {"max_steps": "0 to 500 (0 uses the global default)", "temperature": "0 to 2, or null"},
    }
    return ToolResult(json.dumps(payload, indent=2, ensure_ascii=False), "Mode catalog")


def _describe_create(args: dict, ctx: ToolContext) -> str:
    return (
        f"Create agent mode “{args.get('name', 'unnamed')}” (ceiling {args.get('autonomy_ceiling') or 'ask'}, "
        f"packs {', '.join(args.get('packs_start') or []) or 'none'})"
    )


@tool(
    "mode_create",
    "Create a custom agent mode. A mode is a preset for one chat: instructions, packs/tools, model defaults, permission "
    "ceiling, crew cap and step budget. It is not a charter edit or a separate memory. The owner picks it in the mode "
    "manager; this tool does not switch the current chat. You cannot give it a higher permission ceiling than this chat "
    "has. Defaults: core_tools = the safe chat tools, tier paid, permissions ask (or read_only in a read-only chat), "
    "crew 4/4.",
    {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "slug": {"type": "string", "description": "optional; generated from the name when omitted"},
            "emoji": {"type": "string"},
            "description": {"type": "string"},
            "instructions": {"type": "string"},
            "packs_start": {"type": "array", "items": {"type": "string"}},
            "packs_allowed": {"type": "array", "items": {"type": "string"}},
            "core_tools": {"type": "array", "items": {"type": "string"}},
            "disabled_tools": {"type": "array", "items": {"type": "string"}},
            "tier": {"type": "string", "enum": ["paid", "free", "any"]},
            "autonomy_default": {"type": "string", "enum": ["read_only", "ask", "yolo"]},
            "autonomy_ceiling": {"type": "string", "enum": ["read_only", "ask", "yolo"]},
            "reasoning_default": {"type": "string", "enum": ["", "low", "medium", "high"]},
            "provider_id": {"type": "integer"},
            "model": {"type": "string"},
            "crew_default": {"type": "integer", "enum": [2, 4, 6, 8]},
            "crew_max": {"type": "integer", "enum": [2, 4, 6, 8]},
            "max_steps": {"type": "integer"},
            "temperature": {"type": "number"},
        },
        "required": ["name"],
    },
    risk=ACT,
    describe=_describe_create,
)
async def mode_create(args: dict, ctx: ToolContext) -> ToolResult:
    if getattr(ctx.session, "parent_id", None):
        return _refuse("A crew member cannot create modes; ask the parent conversation to do it.")
    name = str(args.get("name") or "").strip()
    if not name:
        return _refuse("Give the mode a name.")
    effective = modes.autonomy_for(ctx.session)
    requested = args.get("autonomy_ceiling")
    ceiling = str(requested) if requested is not None else ("read_only" if effective == "read_only" else "ask")
    if modes.AUTONOMY_ORDER.get(ceiling, 1) > modes.AUTONOMY_ORDER.get(effective, 1):
        return _refuse(
            f"Refused: this chat may act at most as {effective}, so it cannot create a mode with a {ceiling} ceiling. "
            "The owner can raise it in the mode manager."
        )
    payload = {k: args[k] for k in modes.CONFIG_FIELDS if k in args}
    payload["name"] = name
    payload["slug"] = str(args.get("slug") or "").strip().lower() or _slug(name)
    payload.setdefault("core_tools", list(modes.SAFE_CORE))
    payload.setdefault("tier", "paid")
    payload.setdefault("autonomy_ceiling", ceiling)
    payload.setdefault("autonomy_default", "read_only" if ceiling == "read_only" else "ask")
    payload.setdefault("crew_default", 4)
    payload.setdefault("crew_max", 4)
    try:
        mode = modes.create(payload)
    except ValueError as exc:
        return _refuse(f"Could not create the mode: {exc}")
    return ToolResult(
        f"Created “{mode.name}” (id {mode.id}, slug {mode.slug}, profile {mode.profile_id}). "
        "The owner can choose it in the mode pill; this chat stays on its current mode until they do.",
        f"Created mode {mode.name}",
    )


def _describe_update(args: dict, ctx: ToolContext) -> str:
    fields = ", ".join(k for k in modes.CONFIG_FIELDS if k in args and k != "slug")
    return f"Change agent mode {args.get('mode')}: {fields}"


@tool(
    "mode_update",
    "Change a custom agent mode by id or slug. Built-in EDITH cannot be edited; duplicate it instead. You can change "
    "instructions, packs/tools, model defaults, crew cap and step budget. You cannot raise its permission ceiling above "
    "this chat's. Switching a chat to the mode is the owner's action in the mode manager.",
    {
        "type": "object",
        "properties": {
            "mode": {"type": "string", "description": "the mode id or slug"},
            "name": {"type": "string"},
            "slug": {"type": "string"},
            "emoji": {"type": "string"},
            "description": {"type": "string"},
            "instructions": {"type": "string"},
            "packs_start": {"type": "array", "items": {"type": "string"}},
            "packs_allowed": {"type": "array", "items": {"type": "string"}},
            "core_tools": {"type": "array", "items": {"type": "string"}},
            "disabled_tools": {"type": "array", "items": {"type": "string"}},
            "tier": {"type": "string", "enum": ["paid", "free", "any"]},
            "autonomy_default": {"type": "string", "enum": ["read_only", "ask", "yolo"]},
            "autonomy_ceiling": {"type": "string", "enum": ["read_only", "ask", "yolo"]},
            "reasoning_default": {"type": "string", "enum": ["", "low", "medium", "high"]},
            "provider_id": {"type": "integer"},
            "model": {"type": "string"},
            "crew_default": {"type": "integer", "enum": [2, 4, 6, 8]},
            "crew_max": {"type": "integer", "enum": [2, 4, 6, 8]},
            "max_steps": {"type": "integer"},
            "temperature": {"type": "number"},
        },
        "required": ["mode"],
    },
    risk=ACT,
    describe=_describe_update,
)
async def mode_update(args: dict, ctx: ToolContext) -> ToolResult:
    if getattr(ctx.session, "parent_id", None):
        return _refuse("A crew member cannot change modes; ask the parent conversation.")
    mode = _find(args.get("mode"))
    if mode is None:
        return _refuse("No such mode. Use mode_list to see the ids and slugs.")
    if mode.is_builtin:
        return _refuse("EDITH is built-in and locked. Use mode_duplicate to make a custom variant.")
    effective = modes.autonomy_for(ctx.session)
    for field in ("autonomy_default", "autonomy_ceiling"):
        if field in args and modes.AUTONOMY_ORDER.get(str(args[field]), 1) > modes.AUTONOMY_ORDER.get(effective, 1):
            return _refuse(
                f"Refused: this chat may act at most as {effective}, so it cannot raise the mode's {field} to "
                f"{args[field]}. The owner can raise it in the mode manager."
            )
    patch = {k: args[k] for k in modes.CONFIG_FIELDS if k in args and k != "mode"}
    if not patch:
        return _refuse("Give at least one field to change.")
    try:
        changed = modes.update(mode.id, patch)
    except (ValueError, PermissionError) as exc:
        return _refuse(f"Could not change the mode: {exc}")
    return ToolResult(
        f"Updated “{changed.name}” (id {changed.id}, slug {changed.slug}). The owner can choose it in the mode pill.",
        f"Updated mode {changed.name}",
    )


def _describe_duplicate(args: dict, ctx: ToolContext) -> str:
    return f"Duplicate agent mode {args.get('mode')}"


@tool(
    "mode_duplicate",
    "Copy a mode, including the built-in EDITH, as a new custom mode. Use this to make a variant, then mode_update "
    "the copy. The copy is not selected for any chat.",
    {
        "type": "object",
        "properties": {"mode": {"type": "string", "description": "the mode id or slug"}},
        "required": ["mode"],
    },
    risk=ACT,
    describe=_describe_duplicate,
)
async def mode_duplicate(args: dict, ctx: ToolContext) -> ToolResult:
    if getattr(ctx.session, "parent_id", None):
        return _refuse("A crew member cannot duplicate modes; ask the parent conversation.")
    mode = _find(args.get("mode"))
    if mode is None:
        return _refuse("No such mode. Use mode_list to see the ids and slugs.")
    effective = modes.autonomy_for(ctx.session)
    if modes.AUTONOMY_ORDER.get(mode.autonomy_ceiling, 1) > modes.AUTONOMY_ORDER.get(effective, 1):
        return _refuse(
            f"Refused: “{mode.name}” has a {mode.autonomy_ceiling} ceiling, higher than this chat's {effective}. "
            "The owner can duplicate it in the mode manager if they want that authority."
        )
    try:
        copy = modes.duplicate(mode.id)
    except (ValueError, PermissionError) as exc:
        return _refuse(f"Could not duplicate the mode: {exc}")
    return ToolResult(
        f"Duplicated “{mode.name}” as “{copy.name}” (id {copy.id}, slug {copy.slug}). Change it with mode_update; "
        "the owner can choose it in the mode pill.",
        f"Duplicated mode as {copy.name}",
    )


def _describe_delete(args: dict, ctx: ToolContext) -> str:
    mode = _find(args.get("mode"))
    return f"Delete agent mode “{mode.name}”" if mode else f"Delete agent mode {args.get('mode')}"


@tool(
    "mode_delete",
    "Delete a custom agent mode by id or slug. Built-in EDITH and the default mode cannot be deleted. Chats using it "
    "fall back to the default mode; crew members keep their own agent profiles.",
    {
        "type": "object",
        "properties": {"mode": {"type": "string", "description": "the mode id or slug"}},
        "required": ["mode"],
    },
    risk=ACT,
    describe=_describe_delete,
)
async def mode_delete(args: dict, ctx: ToolContext) -> ToolResult:
    if getattr(ctx.session, "parent_id", None):
        return _refuse("A crew member cannot delete modes; ask the parent conversation.")
    mode = _find(args.get("mode"))
    if mode is None:
        return _refuse("No such mode. Use mode_list to see the ids and slugs.")
    try:
        changed = modes.remove(mode.id)
    except (KeyError, PermissionError) as exc:
        return _refuse(
            "EDITH is built-in and the default mode cannot be deleted. Delete a custom mode, or choose another default first."
            if isinstance(exc, PermissionError)
            else "No such mode."
        )
    for chat_id in changed:
        try:
            announce_session(detached(chat_id))
            rows.add(chat_id, "notice", f"The {mode.name} mode was deleted. This chat is back on the default mode.")
        except Exception:  # a chat deleted mid-tool must not undo the mode deletion
            continue
    return ToolResult(
        f"Deleted “{mode.name}”. {len(changed)} chat(s) fell back to the default mode.",
        f"Deleted mode {mode.name}",
    )
