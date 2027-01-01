"""The agent: the runner and everything a chat needs that is not a feature. The loop itself is app/core (docs/08).

    types.py      Tool, Profile, ToolContext, ToolResult
    registry.py   @tool(...) and profile(...): where capabilities register
    profiles.py   kinds of agent: system prompt, allowed tools, packs open from the start
    runner.py     queues turns, handles stop and approvals, runs the core
    scheduler.py  starts scheduled prompts when they are due
    context.py    the system prompt, built from sections
    adapters/     the core's ports over the database, the providers and the tool registry

Importing this package registers every tool: each feature's modules come from its FEATURE.toml. Add a feature: write a
folder under app/features/ with a FEATURE.toml (its plugin, panels and router) and its tool modules, list the tools in a
profile, and put them in a pack (a PACK.md in features/packs/builtin/) so the model sees one line instead of the schema.
"""

from app.agent import profiles  # noqa: F401
from app.features import manifest

manifest.import_modules()  # every tool module named in a FEATURE.toml, so none is ever silently missing
