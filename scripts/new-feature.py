#!/usr/bin/env python3
"""Scaffold a feature: `make feature name=notes_plus [panel=1] [router=1]`.

Writes backend/app/features/<name>/ with a FEATURE.toml (its plugin, and its panel and router if asked), a tools.py with
one example tool, a builtin pack listing that tool, and one test. With panel=1 it also writes the frontend panel body
and registers it in PANEL_COMPONENTS. Nothing else needs a hand-kept list: the manifest is discovered at startup.

`--remove` deletes exactly what this script would have written (and its PANEL_COMPONENTS line), for trying it out.
"""

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEATURES = ROOT / "backend/app/features"
PACKS = FEATURES / "packs/builtin"
TESTS = ROOT / "backend/tests/features"
PANELS = ROOT / "frontend/src/app/(app)/agent/panels"
REGISTRY = PANELS / "registry.tsx"
NAME = re.compile(r"[a-z][a-z0-9_]{1,30}")
MARK = "  browser: () => null,"  # new panel lines go just above the browser's entry


def words(name: str) -> str:
    return name.replace("_", " ")


def component(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_")) + "Body"


def files(name: str, panel: bool, router: bool) -> dict[Path, str]:
    feature = FEATURES / name
    pid = name.replace("_", "-")
    toml = f'''# {words(name).capitalize()}: what this feature is for, in one line.

[[plugins]]
name = "tools.{name}"           # stable plugin id; never change it
title = "{words(name).capitalize()}"
summary = "One line the owner reads on the Plugins page."
group = "Tools"                 # Core | Safety and limits | Memory and tokens | Conversation | Tools
modules = ["tools"]             # every @tool / @command in these modules belongs to this plugin
# install = "plugin:install"    # a function given the plugin's Scope, if it listens on the bus
# needs = ["store"]             # services it asks the host for: store, approve, db, load_agent, tokens_used
# order = 1000                  # mount order (rank); after = ["policy"] if it must act after another plugin
'''
    if router:
        toml += 'router = "router:router"        # mounted under /api/v1 behind the API token\ngate = true                     # 404 while the plugin is switched off\n'
    if panel:
        toml += f'''
[[plugins.panels]]
id = "{pid}"
title = "{words(name).capitalize()}"
summary = "what is in the panel, in one line the model reads"
order = 75                      # left to right; the browser is 100 and always last
icon = "panel"                  # book | wrench | diff | users | terminal | play | browser | panel
kind = "react:{pid}"            # or markdown | table | iframe | artifact, with no frontend code
auto_open_on = ["{name}_hello"] # tools whose use in a chat opens the panel by itself
'''
    out = {
        feature / "__init__.py": "",
        feature / "FEATURE.toml": toml,
        feature / "tools.py": f'''"""{words(name).capitalize()}: the tools this feature gives the agent."""

from app.agent.registry import tool
from app.agent.types import READ, ToolContext, ToolResult


@tool(
    "{name}_hello",
    "Say hello from the {words(name)} feature. Replace this with what the tool really does, written for the model.",
    {{"type": "object", "properties": {{"who": {{"type": "string"}}}}, "required": ["who"]}},
    risk=READ,  # READ runs by itself; ACT asks in ask mode; DANGER always asks
)
async def {name}_hello(args: dict, ctx: ToolContext) -> ToolResult:
    return ToolResult(text=f"Hello, {{args.get('who', 'there')}}.", summary="Said hello")
''',
        PACKS / name / "PACK.md": f"""---
name: {name.replace("_", "-")}
summary: One line the model always sees, saying when to open this pack.
tools: {name}_hello
---
How to use the tools well: when to call which, what to check first, what to avoid.
""",
        TESTS / name / "__init__.py": "",
        TESTS / name / f"test_{name}.py": f'''"""Keep only if {words(name)} has a rule worth guarding (see CLAUDE.md): safety, data loss, a real bug, hard logic."""

import asyncio

from app.features.{name}.tools import {name}_hello


def test_hello_answers():
    assert asyncio.run({name}_hello({{"who": "EDITH"}}, None)).ok
''',
    }
    if router:
        out[feature / "router.py"] = f'''"""{words(name).capitalize()}: the dashboard's routes (mounted from FEATURE.toml under /api/v1)."""

from fastapi import APIRouter

router = APIRouter(prefix="/{pid}", tags=["{pid}"])


@router.get("/status")
def status() -> dict:
    return {{"data": {{"ok": True}}}}
'''
    if panel:
        out[PANELS / f"{pid}-panel.tsx"] = f'''"use client";

// The {words(name)} panel's body. It gets the open chat's data (panels/registry.tsx PanelData) and its own server entry.

import type {{ PanelBodyProps }} from "./registry";

export function {component(name)}({{ view }}: PanelBodyProps) {{
  return <div className="p-3 text-muted-foreground text-sm">{{view.summary}}</div>;
}}
'''
    return out


def registry_lines(name: str) -> tuple[str, str]:
    pid = name.replace("_", "-")
    return (f'import {{ {component(name)} }} from "./{pid}-panel";\n', f'  "{pid}": {component(name)},\n')


def create(name: str, panel: bool, router: bool) -> None:
    plan = files(name, panel, router)
    clash = [p for p in plan if p.exists() and p.name != "__init__.py"]
    if clash or (FEATURES / name).exists():
        sys.exit(f"{name} already exists: {', '.join(str(p.relative_to(ROOT)) for p in clash) or FEATURES / name}")
    for path, text in plan.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        print("  wrote", path.relative_to(ROOT))
    if panel:
        imp, entry = registry_lines(name)
        text = REGISTRY.read_text()
        if MARK not in text:
            sys.exit(f"Could not find where to register the panel in {REGISTRY}; add {entry.strip()} to PANEL_COMPONENTS.")
        anchor = 'import { YoutubeBody } from "./youtube-panel";\n'
        text = text.replace(anchor, anchor + imp, 1).replace(MARK, entry + MARK, 1)
        REGISTRY.write_text(text)
        print("  registered", entry.strip(), "in", REGISTRY.relative_to(ROOT))
    print(
        f"\nNext: put {name}_hello in a profile's tools (app/agent/profiles.py, or a mode's tools on the Modes page) so the "
        "agent can reach it; tests/features/panels/test_platform.py fails until something can. The backend picks the "
        "feature up on its next reload."
    )


def remove(name: str) -> None:
    for path in [FEATURES / name, PACKS / name, TESTS / name]:
        if path.exists():
            shutil.rmtree(path)
            print("  removed", path.relative_to(ROOT))
    pid = name.replace("_", "-")
    body = PANELS / f"{pid}-panel.tsx"
    if body.exists():
        body.unlink()
        print("  removed", body.relative_to(ROOT))
    imp, entry = registry_lines(name)
    text = REGISTRY.read_text()
    if imp in text or entry in text:
        REGISTRY.write_text(text.replace(imp, "").replace(entry, ""))
        print("  unregistered", entry.strip())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", help="lowercase, digits and underscores, e.g. weather")
    parser.add_argument("--panel", action="store_true", help="also a side panel with its own React body")
    parser.add_argument("--router", action="store_true", help="also HTTP routes for the dashboard")
    parser.add_argument("--remove", action="store_true", help="delete what this script writes for this name")
    args = parser.parse_args()
    if not NAME.fullmatch(args.name):
        sys.exit("The name must be lowercase letters, digits and underscores, starting with a letter.")
    remove(args.name) if args.remove else create(args.name, args.panel, args.router)


if __name__ == "__main__":
    main()
