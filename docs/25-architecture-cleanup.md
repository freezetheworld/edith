# 25: Architecture cleanup (11 Nov 2026)

The eight weak points from the architecture review, fixed on the branch `architecture-cleanup`. Tests: 654 pass (650 before, plus three new and one more per-plugin case for `packs`). Shown on the live backend: 40 plugins active, and `packs` switched off and on over the API.

## 1. One place to declare a plugin

Before: the 17 core plugins were hand-listed in `wiring.build_kernel`, described in `plugin_catalog.CATALOG`, and some listed their owned keys by hand. Feature plugins came from `FEATURE.toml`.

Now every plugin is declared only in a `FEATURE.toml`:

- `app/FEATURE.toml`: projector and context.
- `features/tokens`, `budget`, `safety`, `learning`, `inbox`, `review`, `goal` and `title` each got one.
- New keys: `install` (`module:function`, given the Scope), `needs`, `order`, `after`, `required`. `kernel = true` is gone.
- `wiring.py` names no plugin. It provides services and mounts `manifest.plugins()` in order.
- `CATALOG` is gone: `plugin_catalog.about()` reads the manifest. The learning router moved from `main.py` into its manifest.
- Install functions keep their testable signatures (`install(bus, store)`). Each plugin that needs something gets a small `setup(scope)` that asks the kernel for it.

## 2. Mount order is written down and checked

`order` is the rank. `after = [...]` names what a plugin must follow, with the reason beside it:

- dedupe after policy
- rereads after dedupe
- critic after inbox
- verify after critic
- goal after verify

`manifest.check()` refuses to load manifests that break this, and an unknown group. The order is identical to the old hand list.

## 3. The unused machinery is used or marked reserved

- `needs` and services are now real. The host provides `store`, `approve`, `db`, `load_agent` and `tokens_used` with `Kernel.provide()`, and seven plugins declare `needs`.
- `Bus.around` and `Scope.around` are documented as reserved, because providers already fail over inside the model adapter.

## 4. One kernel owns the registries at a time

`TOOLS`, `SECTIONS`, `COMMANDS` and `PANELS` stay global, but a kernel now *claims* them:

- A new kernel, or one that calls `claim()`, makes the previous owner hand back everything it was holding, then detaches it.
- `runner.get_kernel()` calls `wiring.take_over()`, so the runner's kernel takes the tables back after a test built another one.

Before, two kernels took entries from each other and tools could vanish for good.

## 5. Runtime tools have an owner

Pack scripts and MCP tools register through `registry.runtime_tool("packs", tool)`. The kernel adopts them for the new `packs` plugin, which also owns the "More capabilities" prompt section, unowned before.

Switching `packs` off takes them away. A tool registered while it is off is held back at once. MCP server processes keep running while it is off: only their tools are hidden.

## 6. One ToolResult

`agent.types.ToolResult` is now a subclass of the core's. Its dashboard fields (`diff`, `tab`, `path`, `sources`) reach `tool.result` through `extras()`. The conversion in `RegistryTools.call` is gone.

## 7. Ownership follows the registering module

`@tool`, `@command` and `@section` record the module that called them (`registry.caller_module`), not the handler's `__module__`. `_owns` uses that. The ownership test now also checks that every prompt section has exactly one plugin.

## 8. The uncommitted tree is committed

The cleanup landed as one snapshot commit, with the fixes in the commit after it.

## Not done

- MCP processes are not stopped when `packs` is switched off.
- The 53 files that `ruff format --check` flags were already unformatted and were left alone.
