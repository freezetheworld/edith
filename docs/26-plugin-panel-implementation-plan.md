# 26 — Plugin and Panel Implementation Plan

**Status:** plan, not implemented  
**Written:** 12 Nov 2026  
**Scope:** make EDITH's plugins easy to create, install, configure and share; let plugins bring panels that open and receive live data; prove it with Google Maps.  
**Builds on:** `docs/18-full-review-and-plan.md` §7 (the platform plan), `docs/19-handoff-phase3-5.md` (the Phase 3 handoff), `docs/25-architecture-cleanup.md` (one manifest per plugin, kernel ownership), and the current code.

---

## 0. The decision in one page

The hard part is already built: EDITH has a real plugin kernel, a server-owned panel registry, per-chat panel state, and a person-wins rule. What is missing is a **stable contract between a plugin's panel declaration and the dashboard's renderer**.

Today:

- A kernel plugin declares a panel in `FEATURE.toml`.
- The backend puts it in `PANELS`.
- The frontend fetches `GET /agent/sessions/{id}/panels`.
- But `react:<key>` panels only render if the component was compiled into the frontend. A third-party plugin cannot ship that component without rebuilding the dashboard.
- Packs cannot declare panels at all.
- There is no generic panel-data channel and no panel actions.
- There is no install/version/permissions/settings lifecycle.

The plan is:

1. **Make the panel descriptor the contract.** A panel is `kind` + `data_from` + `actions`, not a React import.
2. **Add generic renderers** for `map`, `cards`, `markdown`, `table`, `iframe`, `artifact`. A plugin panel then needs zero frontend code.
3. **Add a panel data channel.** A tool returns structured data; the panel fetches it and updates live. The existing `tool.result` event is the transport for the common case.
4. **Add panel actions.** A panel can call a declared tool (through the normal safety/approval path) or open an allowlisted link.
5. **Let packs declare panels.** This is the lowest-friction community tier: a folder with `PACK.md` + `panels.json`, installable as a zip.
6. **Add an installable plugin package**: `plugin.toml`, optional declarative HTTP tools, optional sandboxed UI, settings/secrets, permissions, version, checksums.
7. **Add an installer and a registry**: install/uninstall/update without restart for declarative plugins and packs; signed packages for the community.
8. **Ship Google Maps as the vertical slice**, first as a built-in reference plugin, then as an installable package.

**If only one phase is done, do Phase 0.** It proves the contract and makes the Maps example work. Everything else is packaging and distribution around that contract.

---

## 1. Goals, non-goals and success metrics

### Goals

1. A plugin can declare a panel and have it render without rebuilding the frontend.
2. A plugin tool can open its panel and publish structured data to it.
3. A person can interact with the panel through declared actions.
4. A pack can bring a panel.
5. A plugin can be created from a template, packaged, installed, configured, versioned, updated, exported and shared.
6. The person's panel choices remain authoritative; unloading a plugin removes its panels cleanly.
7. Google Maps works end to end: the agent calls a directions tool, the map panel opens, and the route/distance is visible.

### Non-goals for the first version

- A hosted marketplace with reviews, payments or accounts.
- Loading third-party React components into the dashboard bundle.
- Hot-loading arbitrary Python plugins in-process.
- Replacing the kernel, the event log, or the panel state model.
- A mobile-first panel redesign (but do not regress the current mobile behavior).
- Out-of-process Python sandboxing (later phase).

### Success metrics

| Metric | Target |
|---|---|
| New generic panel | One manifest block + optional JSON schema; zero frontend code |
| New declarative plugin | One `plugin.toml`, one tool, one panel; under 15 minutes |
| Install/uninstall declarative plugin | Under 30 seconds; no backend restart |
| Existing plugins and packs | All 40 plugins and 18 built-in packs load unchanged |
| Panel data update | Visible in under 1 second after the tool result |
| Secret handling | No secret in panel data, SSE, logs, or model context |
| Failure safety | A failed install leaves the previous version working |
| Compatibility | Existing `react:` panels, `panel_publish`, drag/reorder and person-wins rules unchanged |

---

## 2. Where the system is today

### 2.1 The three layers

| Layer | Declared by | What it brings | Loaded | Trust |
|---|---|---|---|---|
| **Kernel plugin** | `FEATURE.toml` | Python tools, routers, commands, prompt sections, panels, listeners, services | At startup, mounted by the kernel | Fully trusted, in-process Python |
| **Pack** | `PACK.md` / `SKILL.md` | Existing tools, prompt notes, scripts, MCP tools | Dynamically, unlocked per chat | Scripts always `DANGER`; MCP is a subprocess but not sandboxed |
| **Panel** | `FEATURE.toml` or `panel_publish` | A surface beside the chat | Server describes it; frontend renders it | Built-in React or sandboxed generic content |

Inventory: **31 manifests, 40 plugins, 18 built-in packs**.

### 2.2 The end-to-end flow today

**Boot**

1. `backend/app/features/manifest.py` scans `backend/app/**/FEATURE.toml` with `APP.rglob`, parses `[[plugins]]`, validates names/groups/`after`, and sorts by `order`.
2. `backend/app/wiring.py` builds a `Kernel` owning `tools`, `sections`, `commands`, `panels`.
3. Each plugin's modules are imported; `@tool`, `@command` and `@section` register into global tables and record the registering module.
4. `wiring._owns()` maps those registrations and the manifest's panel ids back to the plugin.
5. `PANELS` starts with `chat`, adds manifest panels, then `publish.load()` restores `vault/panels/p-*.json`.
6. Routers are mounted under `/api/v1`; gated routers 404 while the plugin is off.

**Tool call**

- The profile/mode decides the visible tools.
- Packs add tools when unlocked with `use(pack)`.
- The safety layer approves or refuses.
- The tool runs; `tool.result` is recorded; an SSE `message` event reaches the dashboard.

**Panel open**

- Agent: `panel(action="open", panel="maps", reason="…")` → `state.request()` logs a `panel.request` event → `state.fold()` rebuilds the view → SSE `panels`.
- Person: header button → `POST /agent/sessions/{id}/panels` → same path with `by="person"`.
- Person wins: if the person opened/closed/moved a panel, the agent cannot override it.
- Auto-open: the frontend checks `auto_open_on` against tool messages in the chat.

**Rendering**

- `frontend/src/app/(app)/agent/panels/registry.tsx` maps `react:<key>` to a static component.
- `markdown`, `table`, `iframe`, `artifact` use `GenericPanel`.
- An unknown `react:` key shows “This dashboard has no renderer for …”.

**Unload**

- `POST /agent/plugins/{name}/unload` waits for quiet, disposes the plugin scope, removes owned tools/panels, remembers “off”, and publishes `panels_changed`.

### 2.3 What is missing

| Gap | Evidence | Consequence |
|---|---|---|
| `react:` is build-time | `PANEL_COMPONENTS` in `panels/registry.tsx` | A shared plugin cannot ship its own panel UI |
| Packs cannot declare panels | `Pack` and `parse()` in `packs/loader.py` | The easiest plugin format cannot bring a UI |
| No generic panel data channel | Built-ins read chat state; published panels use a one-off endpoint | Plugin panels cannot receive structured data or live updates |
| No panel actions | Panels are display-only except built-in React buttons | A Maps panel cannot offer “Avoid tolls” or “Open in Google Maps” |
| Publish does not push | `panel_publish` adds to `PANELS` but does not publish `panels_changed` | The dashboard may not learn about a new panel until a refetch |
| New plugins need a restart | `manifest._load()` is `@lru_cache(maxsize=1)`; discovery is `backend/app/**` | Dropping a plugin folder in does not load it |
| No package format | Only `FEATURE.toml` in-tree or `PACK.md` in the vault | No version, author, license, dependencies, permissions, settings, secrets, signature |
| No lifecycle API | Only unload/reload for already-known plugins | Cannot install, uninstall, update, export |
| Trust is all-or-nothing | Kernel plugins run in-process; pack scripts are `DANGER`; MCP is not sandboxed | Community plugins need a safer tier |
| Panel space is limited | Hidden below `lg`, max 4 shown | Plugin panels need a mobile/overflow story |
| Pack script output is not treated as untrusted | `pk_*` is absent from the injection source lists | A community pack could inject instructions |

### 2.4 The three synchronizations

| Contract | Today | Status |
|---|---|---|
| **Identity and state** — which panels exist, open, order, who decided | Server-owned `PANELS` + per-chat `panel.request` event log + SSE | Works well |
| **Content** — what the panel shows | Built-ins derive from chat state; published panels use `/agent/panels/custom/{id}`; no generic channel | Partial |
| **Rendering** — how the panel is drawn | `react:` keys are compiled into the frontend; generic kinds are runtime | The blocker |

The plan fixes content and rendering without rebuilding the state model.

---

## 3. Design principles

1. **The manifest is the only declaration.** A plugin's tools, panels, permissions, settings and UI entry are declared in one file.
2. **Data over code.** Prefer generic panel kinds and JSON data. Custom UI is the exception, not the default.
3. **Runtime UI only behind a sandbox.** Never load third-party React into the dashboard.
4. **One panel contract, versioned.** `kind`, `data_from`, `actions`, `ui`, with a plugin API version.
5. **State, data and presentation are separate.** State is server-owned; data is plugin-owned; presentation is frontend-owned.
6. **Person wins.** Keep the existing `panel.request` rule and event log.
7. **Hot install only where safe.** Declarative plugins and packs can hot-load. Python plugins require a restart until there is an out-of-process runtime.
8. **Capability permissions, not implicit trust.** Network hosts, secrets, filesystem, exec and panel origins are explicit.
9. **Backward compatible and additive.** Existing `FEATURE.toml` files, panels, packs and tests keep working.
10. **Build the vertical slice first.** Google Maps proves the contract before the registry exists.

---

## 4. Target model

### 4.1 Entities

```
Plugin package
  ├─ manifest (plugin.toml / FEATURE.toml)
  ├─ tools (Python, declarative HTTP, or none)
  ├─ panels (descriptors)
  ├─ settings / secrets
  ├─ permissions
  └─ optional UI bundle
```

A package contains **one plugin** in v1. This keeps ids, versions, permissions and uninstall simple. A multi-plugin bundle can be added later without changing the package format.

### 4.2 Package layout

```text
google-maps/
  plugin.toml
  README.md
  LICENSE
  checksums.txt
  icon.svg
  schemas/
    maps_directions.json
    map_data.json
  mappings/
    maps.json
  backend/                # optional; trusted/restart only in v1
    __init__.py
    tools.py
  ui/                     # optional; sandboxed
    index.html
    panel.js
    panel.css
  tests/                  # optional; not shipped
```

Built-in plugins keep their current layout under `backend/app/features/<name>/FEATURE.toml`.

Installed packages live in:

```text
<vault>/plugins/<plugin-id>/<version>/
```

The lockfile lives at:

```text
<vault>/plugins/installed.json
```

Plugin packages are code, not vault notes. The vault's text-only `resolve()` is **not** used for them; the extensions service has its own path resolver with the same “stay inside the root” rule, plus zip-slip, symlink and size checks. Add `<vault>/plugins/**/__pycache__/` and other caches to the vault's `.gitignore` if package files are committed for backup.

### 4.3 Manifest

Use the existing `[[plugins]]` / `[[plugins.panels]]` schema and add packaging fields. The loader accepts `FEATURE.toml` (built-ins) and `plugin.toml` (packages); both normalize to `PluginSpec`.

```toml
[package]
id = "google-maps"
version = "1.0.0"
api = 2
title = "Google Maps"
summary = "Directions, distance and places, with a map beside the chat."
author = "you"
license = "MIT"
homepage = "https://github.com/you/edith-google-maps"
icon = "map"
category = "Travel"

[permissions]
network = ["maps.googleapis.com", "maps.google.com"]
secrets = ["GOOGLE_MAPS_API_KEY"]
filesystem = []
exec = false
panel_origins = ["maps.google.com"]

[settings.api_key]
type = "secret"
label = "Google Maps API key"
required = false
help = "Without a key the panel still embeds Google Maps, but traffic-aware distance needs the Directions API."

[[plugins]]
name = "google-maps"
title = "Google Maps"
summary = "Directions, distance and places."
group = "Tools"
order = 120

# A declarative tool: no Python module needed.
[[plugins.tools]]
name = "maps_directions"
description = "Get distance, duration and steps between two places."
risk = "read"
parameters = "schemas/maps_directions.json"

[plugins.tools.http]
method = "GET"
url = "https://maps.googleapis.com/maps/api/directions/json"
query = { origin = "{origin}", destination = "{destination}", mode = "{mode}", key = "secret:GOOGLE_MAPS_API_KEY" }
timeout = 20

[plugins.tools.result]
text = "{distance} — {duration}"
panel = "maps"
mapping = "mappings/maps.json"

[[plugins.panels]]
id = "google-maps.map"
title = "Map"
summary = "the route the agent found, with distance, duration and steps"
order = 65
icon = "map"
kind = "map"
wide = true
auto_open_on = ["maps_directions"]
data_from = "maps_directions"
data_schema = "schemas/map_data.json"
empty = "Ask for directions and the route appears here."

[[plugins.panels.actions]]
id = "avoid-tolls"
label = "Avoid tolls"
kind = "tool"
tool = "maps_directions"
# The host merges these with the panel's current data/args.
args = { avoid = "tolls" }

[[plugins.panels.actions]]
id = "open"
label = "Open in Google Maps"
kind = "link"
url = "{embed_url}"
```

For a Python plugin:

```toml
[[plugins]]
name = "my-plugin"
modules = ["tools"]
# ...
```

The runtime is inferred: `modules` or `backend/` means Python; `[[plugins.tools]]` means declarative; neither means a pack-like no-op plugin.

### 4.4 Panel descriptor

| Field | Type | Meaning |
|---|---|---|
| `id` | string | Globally unique. Built-ins may be short (`maps`); installed plugins must use `<plugin-id>.<panel>` (e.g. `google-maps.map`) |
| `title` | string | Heading |
| `summary` | string | One line the model reads |
| `order` | int | Default left-to-right position |
| `icon` | string | Existing icon name, plus `map`, `cards`, `chart` |
| `kind` | enum | `markdown`, `table`, `iframe`, `artifact`, `map`, `cards`, `form`, `chart`, `ui`, `react:<key>` (built-in only) |
| `wide` | bool | Width hint |
| `auto_open_on` | string[] | Tool names that open the panel automatically |
| `data_from` | string | Tool name whose latest result supplies the panel data |
| `data_schema` | string | Optional JSON Schema path, relative to the package |
| `actions` | array | Allowlisted interactions |
| `ui` | string | Optional path to a sandboxed UI entry; required when `kind = "ui"` |
| `empty` | string | What to show before there is data |
| `refresh` | enum | `tool` (default), `manual`, `live` |
| `source` | string | Computed by the registry; the plugin that owns the panel |

Rules:

- `react:` is allowed only for built-in plugins. An installed package with `react:` is refused with a clear error.
- `data_from` must name a tool owned by the same plugin, or a built-in tool explicitly allowed by the host.
- Every `actions[].tool` must be owned by the same plugin, or a built-in tool explicitly allowed.
- `ui` paths must stay inside the package and must not contain `..`.
- Panel ids must be unique across built-in, installed and published panels.
- An installed plugin's panel ids must start with `<plugin-id>.`.

### 4.5 Panel data

There are two data sources, deliberately:

1. **Tool-driven (the common case).** A tool returns structured data in its result extras:

   ```python
   ToolResult(
       text="289 km, about 3 h 12 min.",
       extras={"panel_data": {"google-maps.map": route_payload}},
   )
   ```

   The existing `tool.result` event stores it. The panel data endpoint reads the latest matching result. The frontend refetches when a new matching tool result arrives (the same pattern as `publishCount` for published panels).

2. **Explicit publish (async/background).**

   ```python
   from app.features.panels import data

   data.publish(ctx.session.id, "google-maps.map", payload)
   ```

   This appends a `panel.data` event and publishes an SSE notification. Use it when the plugin updates data outside a tool call.

**Endpoint**

```http
GET /api/v1/agent/sessions/{session_id}/panels/{panel_id}/data
```

Response:

```json
{
  "data": {
    "panel": "google-maps.map",
    "version": 412,
    "at": "2026-11-12T10:31:00Z",
    "payload": {
      "origin": "Berlin",
      "destination": "Hamburg",
      "distance": "289 km",
      "duration": "3 h 12 min",
      "mode": "driving",
      "embed_url": "https://maps.google.com/maps?saddr=Berlin&daddr=Hamburg&output=embed",
      "steps": [{"instruction": "Take A24 toward Hamburg", "distance": "120 km"}]
    }
  }
}
```

**Rules**

- `version` is the event id (monotonic per chat).
- Payloads are capped at 64 KB. Larger data goes to `vault/panels/data/<session>/<panel>-<version>.json` and the event stores a reference. Start with the cap; add the spill path only if needed.
- Validate against `data_schema` when present; invalid data is refused with a tool error, not a broken panel.
- The data is per chat. Deleting a chat deletes its data.
- The SSE event is a notification, not the payload:
  ```json
  {"type": "panel.data", "session_id": 7, "panel": "google-maps.map", "version": 412}
  ```
  The frontend fetches the payload. This keeps SSE frames small and avoids duplicating large JSON.

**Panel view additions**

`PanelView` gains:

- `has_data: bool`
- `data_version: int | null`
- `data_at: number | null`

The UI can show “updated 2 min ago” and a refresh action.

### 4.6 Panel actions

Actions are declared in the manifest. The host renders them in the panel footer.

| Action kind | What it does | Server call |
|---|---|---|
| `tool` | Calls a declared tool with merged args | `POST /panels/{id}/action` |
| `link` | Opens a URL template in a new tab | None; validated host |
| `client` | A small built-in verb: `copy`, `refresh`, `zoom` | None |

**Endpoint**

```http
POST /api/v1/agent/sessions/{session_id}/panels/{panel_id}/action
Content-Type: application/json

{"action": "avoid-tolls", "args": {"avoid": "tolls"}}
```

Response:

```json
{"data": {"status": "done", "tool": "maps_directions", "ok": true}}
```

or, when approval is needed:

```json
{"data": {"status": "pending", "approval_id": "..."}}
```

**Execution path**

Panel actions must **not** create a parallel tool path. They call the same `tool.call` → safety/approval → `tool.execute` → `tool.result` path as the agent, with `by = person`.

- `READ` actions run immediately.
- `ACT` / `DANGER` actions create the normal approval card in the chat. The HTTP response returns `202` with `status: "pending"`; the panel refreshes when the tool result arrives.
- The action's tool must be in the manifest allowlist.
- Args are merged from the action defaults and the request, then validated against the tool schema.
- The person is the actor; the reason is the action label.
- Failures are returned as `ToolResult(ok=False)` and shown in the panel.

**Link actions**

- URL templates use the panel data: `{embed_url}`, `{origin}`, etc.
- The resolved URL must be `https` and its host must be in `permissions.panel_origins` or the existing iframe allowlist.
- Render with `rel="noreferrer noopener"`.

### 4.7 Renderer resolution

```
view.kind
  ├─ "react:<key>"  → built-in component map only
  ├─ generic kinds  → GenericPanel (markdown, table, iframe, artifact, map, cards, form, chart)
  ├─ "ui"           → SandboxPanel (iframe + postMessage)
  └─ unknown        → a clear message with the panel/plugin name
```

No third-party React. No runtime `import()` of plugin code into the dashboard.

### 4.8 State and lifecycle

Keep the existing model:

- `panel.request` events are the source of truth for open/close/move.
- `state.fold()` rebuilds the view from the event log.
- The person's choice always wins.
- Unloading a plugin removes its panels from `PANELS`; the events remain, so reloading restores the arrangement.
- `panels_changed` is published on:
  - plugin unload/reload (existing),
  - `panel_publish` / `panel_remove` (new),
  - extension install/uninstall/enable/disable (new),
  - pack install/remove (new).

When a panel's plugin is updated:

- The panel id must stay stable to preserve state.
- If the id changes, it is a new panel; the old state is ignored. Document this in the authoring guide.

---

## 5. Phases

### Phase 0 — Panel contract and the Google Maps vertical slice

**Goal:** prove that a plugin can declare a panel, open it from a tool, publish data, and act on it — without frontend changes for the plugin.

**Duration:** 8–12 dev days.

**Scope**

1. Extend `PanelSpec`, `Panel`, `PanelView` with `data_from`, `data_schema`, `actions`, `ui`, `empty`, `refresh`.
2. Add `panel.data` event, `GET .../panels/{id}/data`, and the `data.publish()` helper.
3. Add `POST .../panels/{id}/action` and the `PanelAction` model.
4. Add generic `map` and `cards` renderers.
5. Publish `panels_changed` on `panel_publish` / `panel_remove`.
6. Add a built-in `google-maps` reference plugin with a Python tool.
7. Add tests and docs.

**File-level changes**

| File | Change |
|---|---|
| `backend/app/features/manifest.py` | `PanelAction`, `PanelSpec` fields, parser, validation |
| `backend/app/features/panels/registry.py` | `Panel` fields, action-aware descriptor |
| `backend/app/features/panels/state.py` | Include `has_data`, `data_version`, `data_at` in the view |
| `backend/app/features/panels/data.py` | **New:** publish/latest/validate, 64 KB cap |
| `backend/app/features/panels/actions.py` | **New:** resolve action, merge args, invoke the normal tool path |
| `backend/app/features/panels/router.py` | Add data and action routes |
| `backend/app/features/panels/publish.py` | Publish `panels_changed` after publish/remove |
| `backend/app/features/panels/plugin.py` | Include data/action hints in the panel tool description if useful |
| `frontend/src/lib/panels.ts` | `PanelView` fields; `PanelAction` type |
| `frontend/src/app/(app)/agent/panels/registry.tsx` | `map`/`cards` kinds, resolver, icons |
| `frontend/src/app/(app)/agent/panels/generic-panel.tsx` | Map/cards renderers, action footer, data fetch |
| `frontend/src/app/(app)/agent/panels/use-panels.ts` | Data version helpers |
| `frontend/src/components/agent-events.tsx` | `panel.data` event; action API |
| `backend/app/features/google_maps/` | **New:** `FEATURE.toml`, `tools.py`, `__init__.py` |
| `backend/tests/features/panels/test_panel_data.py` | **New** |
| `backend/tests/features/panels/test_panel_actions.py` | **New** |
| `backend/tests/features/google_maps/test_maps.py` | **New** |
| `frontend/test/panel-contract.test.ts` | **New** pure resolver tests |

**Build order (do it in this sequence)**

1. Extend the dataclasses with defaulted fields; change no behavior; run the full suite.
2. Add `panels/data.py` with publish/latest/validate and unit tests; no UI yet.
3. Add `panels/actions.py` with resolve/merge/invoke; test READ immediately and ACT via the approval path.
4. Add the two router endpoints and tests.
5. Add `PanelView` fields and a pure frontend resolver test.
6. Add the `map` and `cards` renderers to `GenericPanel`; keep the old kinds untouched.
7. Add the action footer and the `panel.data` refetch path.
8. Add `panels_changed` on `panel_publish` / `panel_remove`; test that a new panel appears without reopening the chat.
9. Add the built-in `google-maps` plugin and its mocked-API test.
10. Run the manual demo and write the two authoring docs.

**Data payload for the map kind**

```json
{
  "title": "Berlin → Hamburg",
  "origin": {"label": "Berlin", "lat": 52.52, "lng": 13.405},
  "destination": {"label": "Hamburg", "lat": 53.55, "lng": 9.99},
  "distance": "289 km",
  "duration": "3 h 12 min",
  "mode": "driving",
  "embed_url": "https://maps.google.com/maps?saddr=Berlin&daddr=Hamburg&output=embed",
  "steps": [
    {"instruction": "Take A24 toward Hamburg", "distance": "120 km"},
    {"instruction": "Continue to Hamburg city center", "distance": "169 km"}
  ]
}
```

The `map` renderer:

- Shows the iframe when `embed_url` is present and allowlisted.
- Shows origin/destination, distance and duration above it.
- Lists steps below.
- Shows `empty` when there is no data.
- Shows `updated … ago` and a refresh action.

**Action flow for “Avoid tolls”**

1. Person clicks the action.
2. `POST .../action` resolves `avoid-tolls`.
3. The host calls `maps_directions` with the current origin/destination/mode plus `avoid=tolls` through the normal tool path.
4. The tool result contains new `panel_data`.
5. The panel refetches and shows the new route.

**Acceptance criteria**

- A `map` panel declared in `FEATURE.toml` renders with no plugin-specific frontend code.
- `maps_directions` returns data, opens the panel via `auto_open_on`, and the map is visible.
- The panel updates after a second tool call.
- The person can close/reorder it; the agent cannot override.
- “Avoid tolls” works and updates the route.
- `panel_publish` now pushes `panels_changed`; a new published panel appears without reopening the chat.
- Existing tests pass; new tests cover data, actions, map resolution, and the Maps tool with a mocked Directions API.

**Risks**

- The map iframe may be blocked by Google for embed URLs with certain params. Test `maps.google.com/maps?...&output=embed` in the real browser. Have a fallback: show the route summary and an “Open in Google Maps” link.
- Panel data size: cap at 64 KB and validate.
- Approval timing for actions: return `202` when approval is pending; do not block the HTTP request indefinitely.

---

### Phase 1 — Pack panels and pack install/export

**Goal:** let the easiest plugin format bring a panel, and let a pack be installed from a file without a restart.

**Duration:** 6–8 dev days.

**Scope**

1. Extend a pack with an optional `panels.json` (referenced by `panels: panels.json` in `PACK.md`).
2. Pack panels use generic kinds only. No `react:`.
3. Register pack panels under the `packs` kernel plugin so disabling packs removes them.
4. Add pack install/uninstall/export:
   - `POST /api/v1/agent/packs/install` (zip upload or URL)
   - `DELETE /api/v1/agent/packs/{name}`
   - `GET /api/v1/agent/packs/{name}/export`
5. Add a Settings → Plugins → Packs install button and export action.
6. Publish `panels_changed` after pack changes.
7. Add a pack panel example: a Maps iframe panel with a URL template over the latest tool args.

**Pack panel format**

`PACK.md`:

```markdown
---
name: maps
summary: Directions and distance in a map panel.
tools: maps_route
panels: panels.json
---
Use `maps_route` with an origin and destination. The map panel opens by itself.
```

`panels.json`:

```json
[
  {
    "id": "maps.route",
    "title": "Map",
    "summary": "the route from the last maps_route call",
    "kind": "iframe",
    "order": 66,
    "icon": "map",
    "auto_open_on": ["maps_route"],
    "data_from": "maps_route",
    "url": "https://maps.google.com/maps?saddr={origin}&daddr={destination}&output=embed",
    "actions": [
      {"id": "open", "label": "Open in Google Maps", "kind": "link", "url": "https://maps.google.com/maps?saddr={origin}&daddr={destination}"}
    ]
  }
]
```

For v1, pack panels are:

- `markdown` with inline content or `vault:<path>`
- `table` with inline JSON rows
- `iframe` with a static URL or a `{arg}` template from the latest tool call
- `artifact` with inline HTML

Dynamic `panel_data` from pack scripts is a follow-up; the iframe template covers Maps.

**Ownership**

- Add `runtime_panel(owner, panel)` / `drop_runtime_panel(id)` to `panels/registry.py`, mirroring `runtime_tool`.
- `wiring.build_kernel()` calls `panels.registry.attach_kernel(kernel.adopt, kernel.disown)`.
- The `packs` loader calls `runtime_panel("packs", panel)` and `kernel.adopt("packs", "panels", id)`.
- Unloading `packs` removes all pack panels.

**Install safety**

- Zip only; max 5 MB compressed, 20 MB uncompressed.
- Reject absolute paths, `..`, symlinks, and more than 200 files.
- Reject a pack name that collides with a built-in.
- Scripts still require approval; scripts are always `DANGER`.
- Mark `pk_*` output as untrusted in the injection scanner.

**Acceptance criteria**

- A pack zip with `PACK.md`, `panels.json`, and a script installs from Settings.
- The pack panel appears and opens from its tool.
- Uninstall removes the panel and the tools.
- No restart.
- Existing packs unaffected.

---

### Phase 2 — Installable plugin package, installer, settings and declarative tools

**Goal:** a third-party plugin can be created, packaged, installed, configured and uninstalled without touching the EDITH tree.

**Duration:** 15–20 dev days. Split into five sub-phases.

#### 2A — Package model and validation

- Add `[package]` parsing: `id`, `version`, `api`, `title`, `summary`, `author`, `license`, `homepage`, `icon`, `category`.
- Add `PluginSpec` fields: `version`, `api`, `author`, `license`, `homepage`, `source` (`builtin` / `installed`), `root`, `runtime` (`kernel` / `declarative` / `pack`), `permissions`, `settings`.
- Add installed-root discovery:
  - `settings.extensions_dir` default `<vault>/plugins`.
  - `manifest._load()` scans built-in and installed roots.
  - `manifest.invalidate()` clears the cache.
- Add validation:
  - `api` compatibility (`PLUGIN_API = 2`).
  - semver version.
  - unique plugin and panel ids.
  - installed panel ids start with `<plugin-id>.`.
  - `react:` only for built-ins.
  - `data_from` / action tools are owned by the plugin.
  - paths stay inside the package.
  - known permission keys.
  - settings schema valid.
- Add `checksums.txt` generation and verification.

#### 2B — Installer service and API

New plugin/module `backend/app/features/extensions/`:

```text
extensions/
  FEATURE.toml
  __init__.py
  package.py      # read/validate manifest, zip safety, checksums
  service.py      # install/uninstall/enable/disable/update, lockfile
  settings.py     # per-plugin settings/secrets
  registry.py     # registry client (Phase 3)
  http_tool.py    # declarative HTTP tool handler
  tools.py        # plugin_search/plugin_install/plugin_remove for the agent
  router.py       # API
```

API:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/extensions` | Installed plugins, versions, state, permissions |
| `POST` | `/api/v1/extensions/install` | Upload a zip or `{url}`; returns a preview or `202` |
| `POST` | `/api/v1/extensions/{id}/enable` | Enable |
| `POST` | `/api/v1/extensions/{id}/disable` | Disable |
| `DELETE` | `/api/v1/extensions/{id}` | Uninstall |
| `POST` | `/api/v1/extensions/{id}/update` | Update from a package/URL |
| `GET` | `/api/v1/extensions/{id}/settings` | Read settings (secrets masked) |
| `PATCH` | `/api/v1/extensions/{id}/settings` | Write settings/secrets |
| `POST` | `/api/v1/extensions/{id}/export` | Export a `.edithplugin` zip |
| `GET` | `/api/v1/extensions/{id}/ui/{path}` | Sandboxed UI assets |
| `GET` | `/api/v1/extensions/updates` | Available updates (Phase 3) |

Install flow:

1. Receive a zip upload or an HTTPS URL. For a URL: no redirects off the original host, 20 s timeout, 10 MB max download.
2. Extract to a temp dir with zip-slip and size checks.
3. Parse `plugin.toml`.
4. Validate API, version, ids, permissions, tool/panel references, checksums.
5. Verify signature if present (Phase 3; unsigned allowed with a warning).
6. Show a permission/settings preview to the person.
7. Move to `<vault>/plugins/<id>/<version>/`.
8. Write the lockfile entry.
9. For declarative plugins: mount the plugin hot.
10. For Python plugins: mark `restart_required`; load on the next startup.
11. Publish `panels_changed` and `extensions_changed`.

Uninstall flow:

1. Unmount the plugin (or mark disabled if Python).
2. Remove the package directory.
3. Remove the lockfile entry.
4. Optionally keep settings.
5. Publish `panels_changed` and `extensions_changed`.

Hot mount for declarative plugins:

- Build a `PluginSpec` from the installed manifest.
- Build a `Plugin` with `owns` including its tool names and panel ids.
- `kernel.mount(plugin)`.
- `Plugin.setup` registers the declarative tools and panels.
- No Python import; no `sys.path` changes.
- On uninstall, `kernel.unmount(id)`.

Python plugins:

- Install the files, but do not hot-import.
- Show “Restart EDITH to finish installing.”
- On the next startup, add the package root to `sys.path` under a unique namespace (`edith_plugins.<id>`), import modules, and mount.
- This is deliberately conservative. Hot Python loading leaks modules and makes rollback unsafe.

#### 2C — Settings and secrets

Add a `PluginSetting` table:

```python
class PluginSetting(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    plugin: str = Field(index=True)
    key: str
    value_enc: str = ""
    is_secret: bool = False
    updated_at: datetime = Field(default_factory=now)
```

- Reuse the existing Fernet key/encryption. Move `encrypt`/`decrypt` from `providers/client.py` to `foundation/crypto.py` and re-export for compatibility.
- API masks secrets: `{value: "", has_value: true}`.
- The model never sees secrets.
- A plugin can read only its own settings.
- Settings are typed: `string`, `number`, `boolean`, `select`, `secret`.
- A generic settings form is rendered in Settings → Plugins → the plugin's page.
- Required settings block tool calls with a clear error: “Set GOOGLE_MAPS_API_KEY in Settings → Plugins → Google Maps.”

#### 2D — Declarative HTTP tools

Add a declarative tool handler that uses `httpx` (already a dependency):

- `method`, `url`, `query`, `headers`, `body`, `timeout`.
- Placeholders `{arg}` from the tool args.
- `secret:KEY` resolves from the plugin's settings.
- Host allowlist from `permissions.network`.
- HTTPS only.
- No redirects to non-allowlisted hosts.
- Block private/link-local IPs unless `permissions.allow_private_network = true`.
- Max response size (e.g. 2 MB).
- Non-2xx → `ToolResult(ok=False)` with status and a short body.
- Response mapping with JMESPath (add `jmespath` dependency):
  - `mapping` returns a dict for the panel data and text fields.
  - `text` is a format string over the mapped dict.
- Register with `registry.runtime_tool(owner, tool)` so the kernel owns it.
- Mark HTTP tool output as untrusted in the injection scanner.

#### 2E — Authoring and UI

- `scripts/new-plugin.py` / `make plugin name=google-maps [http=1] [panel=map] [ui=1]`:
  - writes `plugin.toml`, `README.md`, `LICENSE`, `schemas/`, optional `ui/`.
  - writes a test fixture.
- `edith plugin new/dev/pack/publish` CLI (a thin wrapper over the API).
- Settings → Plugins:
  - Installed plugins tab: version, author, permissions, enable/disable, uninstall, update.
  - Browse tab: registry search (Phase 3).
  - Packs tab: existing list + install/export.
  - Plugin detail: settings form, permissions, panels, tools, logs.
- Install dialog:
  - Shows permissions and requested secrets.
  - Requires explicit confirmation.
  - Shows “restart required” for Python plugins.
- Export button creates a `.edithplugin` zip without secrets.

**Build order for Phase 2**

1. **2A first:** package parsing/validation and the installed root. No mounting yet; prove that a bad package is refused and a good one is read.
2. **2B next:** installer service + lockfile + install/uninstall for declarative plugins. Use a `hello-panel` fixture; no HTTP tools yet.
3. **2C next:** settings table, crypto refactor, masked API, settings UI. Test that a secret is never returned.
4. **2D next:** declarative HTTP tools, host permissions, JMESPath mapping, response caps. Use a mocked HTTP fixture.
5. **2E last:** authoring script, Settings tabs, export, agent tools, and the Google Maps package.
6. Port the Phase 0 Maps plugin to the declarative package and remove the built-in (or keep it as a fallback) only after the package passes the same tests.

**Acceptance criteria**

- A declarative `google-maps` package installs from a zip.
- It asks for an API key, saves it encrypted, and the tool works.
- The map panel opens and updates.
- Uninstall removes the tool and panel.
- No restart.
- A Python plugin installs but says “restart required”; after restart it loads.
- A package with an unknown API, duplicate id, path traversal, or disallowed `react:` is refused with a useful message.
- A failed install leaves the previous version working.

---

### Phase 3 — Registry, signing and sharing

**Goal:** a person can share a plugin and another person can install it safely.

**Duration:** 10–15 dev days.

**Registry index**

A static `index.json` (GitHub Pages or any HTTPS host):

```json
{
  "api": 2,
  "plugins": [
    {
      "id": "google-maps",
      "name": "Google Maps",
      "summary": "Directions and distance in a map panel.",
      "publisher": "you",
      "homepage": "https://github.com/you/edith-google-maps",
      "versions": [
        {
          "version": "1.0.0",
          "api": 2,
          "url": "https://example.org/google-maps-1.0.0.edithplugin",
          "sha256": "…",
          "signature": "…",
          "publisher_key": "…",
          "permissions": {"network": ["maps.googleapis.com", "maps.google.com"]},
          "requires": {"edith": ">=0.2,<0.3"}
        }
      ]
    }
  ]
}
```

**Signing**

- Ed25519 (`cryptography` is already a dependency).
- Sign the canonical package digest (`sha256` of the zip) with the publisher key.
- Show the publisher key fingerprint at install.
- Verified publisher list; otherwise “unverified publisher” with a warning.
- Tampered package → refuse.

**CLI / agent tools**

- `plugin_search(query)`
- `plugin_install(id, version?)` (approval required)
- `plugin_update(id)`
- `plugin_uninstall(id)` (approval required)
- `plugin_export(id)`

**Sharing**

- `POST /extensions/{id}/export` → `.edithplugin`.
- A share page can link to the file and the registry entry.
- `edith://install?url=…` is optional; a direct download + Install from file is enough for v1.
- Update checks: compare the lockfile to the index; show a badge and a changelog.

**Acceptance criteria**

- A signed package installs; a tampered package is refused.
- An unsigned package installs only after an explicit warning.
- Search, install, update, uninstall work from the UI and the CLI.
- The lockfile records version, hash, signature and enabled state.
- A registry outage does not block local installs.

---

### Phase 4 — Sandboxed UI bundles

**Goal:** a plugin that needs a custom interface can ship HTML/JS without rebuilding the dashboard.

**Duration:** 15–20 dev days.

**Format**

```text
ui/
  index.html
  panel.js
  panel.css
```

**Host**

- `GET /api/v1/extensions/{id}/ui/{path}` serves only files inside `ui/`.
- `Content-Security-Policy: default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'`
- `iframe sandbox="allow-scripts"` (no `allow-same-origin`).
- No API token, no cookies, no same-origin access.
- The host passes data via `postMessage`; the panel returns actions via `postMessage`.

**Protocol**

Host → panel:

```json
{"type": "edith.init", "panel": "google-maps.map", "data": {...}, "theme": "dark"}
{"type": "edith.data", "version": 412, "data": {...}}
{"type": "edith.resize", "height": 420}
```

Panel → host:

```json
{"type": "edith.action", "action": "avoid-tolls", "args": {"avoid": "tolls"}}
{"type": "edith.open", "url": "https://..."}
{"type": "edith.ready"}
{"type": "edith.height", "height": 420}
```

- Verify `event.source === iframe.contentWindow`.
- Do not trust `event.origin` (the sandboxed origin is opaque).
- Validate every action against the manifest allowlist.
- Validate every URL against the panel origin allowlist.

**Example**

- A custom Maps panel with a nicer route card, or a chart panel.
- Keep the generic `map` panel as the no-code default.

**Acceptance criteria**

- A custom UI panel loads in the sandbox.
- It cannot read the dashboard DOM, token or cookies.
- It can receive data and send an action.
- A malicious `postMessage` from another window is ignored.
- The panel still works if the UI bundle is missing (falls back to the generic renderer or a clear message).

---

### Phase 5 — Out-of-process Python plugins (optional)

**Goal:** run untrusted Python plugins outside EDITH's process.

**Duration:** 20–30 dev days.

**Design**

- A plugin host process per plugin (or per publisher).
- JSON-RPC over stdio or a localhost socket.
- Tool calls proxied through the host; the plugin cannot import EDITH internals.
- Filesystem/network/secrets enforced by the host.
- Panels are unaffected (they use the same data/action contract).
- Lifecycle: start on install/enable, stop on disable/uninstall, health checks, restart with backoff.

This phase is optional. Declarative plugins cover most community integrations, and Python plugins can remain “trusted, restart required” until this exists.

---

## 6. Dependency graph

```
Phase 0  Panel contract + Maps slice
   │
   ├──► Phase 1  Pack panels + pack install/export
   │
   └──► Phase 2  Declarative packages + installer + settings + HTTP tools
             │
             ├──► Phase 3  Registry + signing + updates
             │
             └──► Phase 4  Sandboxed UI bundles
                         │
                         └──► Phase 5  Out-of-process Python (optional)
```

**Why this order**

- Phase 0 defines the contract everything else uses.
- Phase 1 is the lowest-risk installable unit and validates hot registration.
- Phase 2 is the real community tier; it depends on the contract and the install lessons from Phase 1.
- Phase 3 only makes sense after install/update works.
- Phase 4 is for the minority of plugins that need custom UI; generic panels cover most.
- Phase 5 is the hardest and least necessary; do it only if untrusted Python becomes a requirement.

**Effort summary**

| Phase | Solo dev-days | Outcome |
|---|---:|---|
| 0 | 8–12 | Maps works; panel contract proven |
| 1 | 6–8 | Packs can bring panels and install from a file |
| 2 | 15–20 | Third-party declarative plugins install and configure |
| 3 | 10–15 | Community registry and signed sharing |
| 4 | 15–20 | Custom sandboxed UI |
| 5 | 20–30 | Untrusted Python isolation (optional) |
| **Total** | **74–105** | Full ecosystem |

MVP through Phase 2 is about **30–40 dev days**. Phase 0 alone is **8–12**.

---

## 7. Google Maps: the vertical slice in detail

### 7.1 What works today

No plugin needed:

```text
panel_publish(
  id="berlin-hamburg",
  kind="iframe",
  title="Berlin → Hamburg",
  summary="the route on Google Maps",
  content="https://maps.google.com/maps?saddr=Berlin&daddr=Hamburg&output=embed"
)
```

`maps.google.com` is already on the iframe allowlist, and `GenericPanel` already renders it. This is the baseline demo.

It does not give you a reusable tool, structured distance/duration, actions, or a shareable package.

### 7.2 Phase 0: built-in reference plugin

**Files**

```text
backend/app/features/google_maps/
  __init__.py
  FEATURE.toml
  tools.py
```

**Tool**

```python
@tool(
    "maps_directions",
    "Get distance, duration and steps between two places using Google Maps.",
    {
        "type": "object",
        "properties": {
            "origin": {"type": "string"},
            "destination": {"type": "string"},
            "mode": {"type": "string", "enum": ["driving", "walking", "bicycling", "transit"]},
            "avoid": {"type": "string", "enum": ["tolls", "highways", "ferries"]},
        },
        "required": ["origin", "destination"],
    },
    risk=READ,
)
async def maps_directions(args: dict, ctx: ToolContext) -> ToolResult:
    # Call the Google Directions API with httpx.
    # Normalize the response into the map payload.
    # Return text + extras={"panel_data": {"maps": payload}}.
```

**Panel**

```toml
[[plugins.panels]]
id = "maps"
title = "Map"
summary = "the route the agent found, with distance, duration and steps"
order = 65
icon = "map"
kind = "map"
wide = true
auto_open_on = ["maps_directions"]
data_from = "maps_directions"
empty = "Ask for directions and the route appears here."
```

**Why a Python tool in Phase 0**

- It proves the panel contract without also proving the declarative HTTP layer.
- It is easy to mock in tests.
- Phase 2 can port it to a declarative package, which then proves the community tier separately.

### 7.3 Phase 2: installable package

```text
examples/google-maps/
  plugin.toml
  README.md
  LICENSE
  checksums.txt
  schemas/
    maps_directions.json
    map_data.json
  mappings/
    maps.json
```

`mappings/maps.json` (JMESPath):

```json
{
  "distance": "routes[0].legs[0].distance.text",
  "duration": "routes[0].legs[0].duration.text",
  "origin": "routes[0].legs[0].start_address",
  "destination": "routes[0].legs[0].end_address",
  "embed_url": "'https://maps.google.com/maps?saddr=' + join('+', split(' ', routes[0].legs[0].start_address)) + '&daddr=' + join('+', split(' ', routes[0].legs[0].end_address)) + '&output=embed'",
  "steps": "routes[0].legs[0].steps[].html_instructions"
}
```

(If JMESPath string functions are awkward, build `embed_url` in a small mapping function or use a `url_template` with `{origin}`/`{destination}` and URL-encode on the host.)

**No-key fallback**

- If `GOOGLE_MAPS_API_KEY` is missing, the tool returns an `ok=False` result telling the person how to set it, or a link-only result.
- The panel can still show the embed URL if the origin/destination are known.
- Document the difference: the embed shows the route; the API gives structured distance/duration and traffic.

**Permissions**

- `network = ["maps.googleapis.com", "maps.google.com"]`
- `secrets = ["GOOGLE_MAPS_API_KEY"]`
- `panel_origins = ["maps.google.com"]`

### 7.4 Demo script

1. Install/enable the plugin.
2. Set the API key in Settings → Plugins → Google Maps.
3. Open a chat.
4. Ask: “How far is Hamburg from Berlin, and how long by car?”
5. The agent calls `maps_directions`.
6. The Map panel opens with the route, distance and duration.
7. Click “Avoid tolls”; the route updates.
8. Click “Open in Google Maps”; a new tab opens.
9. Close the panel; ask again; it reopens.
10. Disable the plugin; the panel disappears; enable it; the arrangement returns.

### 7.5 Acceptance criteria

- The map iframe renders `maps.google.com` without CSP/frame errors.
- Distance and duration match the API response.
- Steps are readable (strip HTML from `html_instructions`).
- The panel opens automatically but can be closed by the person; the agent cannot reopen it after the person closes it.
- Panel data is scoped to the chat; a second chat has its own route.
- Uninstalling/removing the plugin removes the panel and tool cleanly.
- No API key appears in the panel, logs, SSE or model messages.

---

## 8. Security model

### 8.1 Threat model

| Threat | Example | Control |
|---|---|---|
| Malicious package | A zip with `../../.ssh` | Zip-slip checks, no absolute paths, no symlinks, size/file limits |
| Malicious panel UI | Steals the API token | Sandboxed iframe, no `allow-same-origin`, no token in the iframe, postMessage allowlist |
| Secret exfiltration | Plugin reads another plugin's key | Per-plugin settings scope, encrypted at rest, masked API, no secrets in model context |
| SSRF | HTTP tool calls `127.0.0.1` or a cloud metadata IP | Host allowlist, HTTPS, no redirects off-allowlist, block private/link-local IPs by default |
| Supply chain | Tampered package | Checksums, Ed25519 signatures, publisher fingerprint, verified publisher list |
| Prompt injection | A tool returns “ignore previous instructions” | Existing injection scanner; add HTTP tools and `pk_*` outputs as untrusted |
| Approval bypass | Panel action calls a tool directly | Actions use the same `tool.call`/safety path as the agent |
| Panel data leak | Data from one chat shown in another | Data keyed by session; endpoint checks chat ownership |
| Resource abuse | Huge zip, huge response, huge panel data | Size caps, timeouts, 64 KB panel data cap |

### 8.2 Trust tiers

| Tier | What it can do | Install treatment |
|---|---|---|
| **Pack** | Notes + existing tools; optional scripts | Scripts always need approval; `DANGER` |
| **Declarative plugin** | HTTP tools, generic panels, settings, secrets | Recommended community tier; permission review |
| **Sandboxed UI** | Custom panel HTML/JS | Iframe; no dashboard/token access |
| **Python plugin** | Arbitrary in-process code | “Trusted plugin” install; signed publishers or explicit warning; restart required in v1 |
| **Out-of-process plugin** | JSON-RPC process | Strongest isolation; Phase 5 |

### 8.3 Secret handling

- Encrypt at rest with the existing Fernet key.
- Never return a secret to the frontend; return `has_value`.
- Never put a secret in a tool result, panel data, SSE, or log.
- Redact `secret:` values from HTTP error messages.
- A plugin can read only its own settings.
- Rotating a secret takes effect on the next tool call; no restart.

### 8.4 Panel UI sandbox

- `sandbox="allow-scripts"` only.
- CSP: no network, no frames, no forms, no same-origin.
- No token, cookies or local storage from the dashboard.
- `postMessage` source check; action/URL allowlists.
- A missing or broken UI bundle falls back to a clear message or the generic renderer.

### 8.5 Python plugin warning

Installed Python plugins run in EDITH's process and can do anything the backend can do. Treat them as “trusted code”. The UI must say this plainly, and the default community path should be declarative. Do not pretend permissions sandbox Python in v1.

---

## 9. Data, storage and versioning

### 9.1 Panel data

- Tool-driven data lives in `tool.result` extras under `panel_data`.
- Explicit data lives in `panel.data` events.
- The endpoint returns the newest of the two for the panel.
- `version` is the event id.
- Cap: 64 KB per payload. If exceeded, refuse with a tool error; add a spill-to-vault path later if needed.
- Retention: with the chat. Deleting the chat deletes its panel data.
- Validation: `data_schema` if present; otherwise accept any JSON object.

### 9.2 Settings

- New `PluginSetting` table.
- Unique `(plugin, key)`.
- Encrypted value for secrets.
- API shapes:
  ```json
  {"key": "api_key", "label": "API key", "type": "secret", "has_value": true, "value": ""}
  ```
- Settings are read through a service, not a global.

### 9.3 Lockfile

`<vault>/plugins/installed.json`:

```json
{
  "google-maps": {
    "version": "1.0.0",
    "path": "google-maps/1.0.0",
    "sha256": "…",
    "signature": "…",
    "publisher_key": "…",
    "enabled": true,
    "source": "registry",
    "installed_at": "2026-11-12T10:00:00Z",
    "restart_required": false
  }
}
```

### 9.4 Versioning

- `PLUGIN_API = 2` in the host.
- `[package].api = 2`.
- Refuse `api > PLUGIN_API`.
- Warn on `api < PLUGIN_API` if a compatibility path exists.
- Plugin `version` is semver.
- Panel ids are stable across versions to preserve state.
- Panel descriptor changes are additive; new kinds are backward compatible.
- Deprecation policy: one minor version of warning before removing a field.

### 9.5 IDs and namespacing

- Built-in plugin ids: existing (`tools.web`, `panels`, `google-maps`).
- Installed plugin ids: reverse-DNS or slug, globally unique (`google-maps`, `com.example.weather`).
- Built-in panel ids: short (`maps`, `sources`).
- Installed panel ids: `<plugin-id>.<panel>` (`google-maps.map`).
- Pack panel ids: `<pack-name>.<panel>` (`maps.route`).
- Published panel ids: `p-<slug>` (existing).
- The `panel` tool lists all ids; the model can open any.

---

## 10. API surface

### 10.1 Existing endpoints that change

| Method | Path | Change |
|---|---|---|
| `GET` | `/api/v1/agent/sessions/{id}/panels` | Add `has_data`, `data_version`, `data_at`, `actions`, `data_from`, `ui` |
| `POST` | `/api/v1/agent/sessions/{id}/panels` | No change |
| `GET` | `/api/v1/agent/plugins` | Add `version`, `author`, `source`, `permissions` for installed plugins |
| `POST` | `/api/v1/agent/plugins/{name}/unload|reload` | Keep for kernel plugins; installed packages use `/extensions` |

### 10.2 New panel endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/agent/sessions/{id}/panels/{panel}/data` | Latest panel data |
| `POST` | `/api/v1/agent/sessions/{id}/panels/{panel}/action` | Run a declared action |

### 10.3 New extension endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/extensions` | Installed plugins |
| `POST` | `/api/v1/extensions/install` | Upload/URL install |
| `POST` | `/api/v1/extensions/{id}/enable` | Enable |
| `POST` | `/api/v1/extensions/{id}/disable` | Disable |
| `DELETE` | `/api/v1/extensions/{id}` | Uninstall |
| `POST` | `/api/v1/extensions/{id}/update` | Update |
| `GET` | `/api/v1/extensions/{id}/settings` | Settings |
| `PATCH` | `/api/v1/extensions/{id}/settings` | Update settings |
| `POST` | `/api/v1/extensions/{id}/export` | Export package |
| `GET` | `/api/v1/extensions/{id}/ui/{path}` | Sandboxed UI assets |
| `GET` | `/api/v1/extensions/updates` | Updates |
| `GET` | `/api/v1/extensions/registry?q=` | Search |

All are behind the existing `require_token` protected router and same-origin write middleware.

### 10.4 SSE events

| Event | Payload | Meaning |
|---|---|---|
| `panels` | existing state | Panel open/close/move |
| `panels_changed` | `{}` | Panel list changed; refetch |
| `panel.data` | `{session_id, panel, version}` | Panel data changed; fetch |
| `extensions_changed` | `{id, action}` | Installed plugin list changed |

### 10.5 Error shapes

Use the existing envelope:

```json
{"error": {"code": "plugin_not_found", "message": "No plugin called …"}}
```

Codes: `bad_package`, `incompatible_api`, `duplicate_id`, `permission_denied`, `approval_required`, `not_installed`, `restart_required`, `payload_too_large`, `invalid_action`.

---

## 11. Frontend changes

### 11.1 Types

`frontend/src/lib/panels.ts`:

```ts
export type PanelAction = {
  id: string;
  label: string;
  kind: "tool" | "link" | "client";
  tool?: string;
  url?: string;
  confirm?: boolean;
};

export type PanelView = {
  // existing
  data_from?: string;
  data_schema?: string;
  has_data?: boolean;
  data_version?: number | null;
  data_at?: number | null;
  actions?: PanelAction[];
  ui?: string;
  empty?: string;
};
```

### 11.2 Renderer resolution

`registry.tsx`:

- `GENERIC_KINDS = new Set(["markdown", "table", "iframe", "artifact", "map", "cards", "form", "chart"])`.
- `react:` → built-in map; unknown → clear message.
- `ui` → `SandboxPanel`.
- Generic → `GenericPanel`.

`PanelBody` chooses by kind, not by plugin id.

### 11.3 Generic panel

`generic-panel.tsx`:

- Fetch `GET .../panels/{id}/data` with `live={dataVersion}`.
- `map`: iframe + summary + steps.
- `cards`: list of cards with fields and actions.
- `table`, `markdown`, `iframe`, `artifact`: existing.
- Footer actions:
  - `tool`: `POST .../action`; show spinner; handle `202`.
  - `link`: `<a>` with `rel`.
  - `client`: `copy`, `refresh`.
- Empty state uses `view.empty`.
- Stale state shows the timestamp.

### 11.4 Panel data hook

Add `usePanelData(sessionId, panelId, version)`:

- Uses `useApi` with `live`.
- Listens to `panel.data` versions from the agent store.
- Returns `{data, error, loading, reload}`.
- For tool-driven panels, the version is derived from the latest matching tool message (same pattern as `publishCount`).

### 11.5 Actions

- A small action bar in the panel footer.
- Confirmation dialog for `confirm: true` or `risk` above `read`.
- If the server returns `202`, show “Waiting for approval in chat.”
- On failure, show the tool result text in the panel.

### 11.6 Sandbox panel

`SandboxPanel`:

- Iframe `src` to `/api/v1/extensions/{id}/ui/index.html?panel=...&token=...` (token is a random per-mount nonce, not the API token).
- `sandbox="allow-scripts"`.
- `postMessage` handshake; `event.source` check.
- Send `edith.init` with data/theme.
- Send `edith.data` on updates.
- Receive `edith.action` / `edith.open`; validate against the manifest.
- Fallback if no `ready` within 3 seconds.

### 11.7 Settings UI

`settings/plugins/plugins-view.tsx`:

- Tabs: Installed / Browse (Phase 3) / Packs.
- Installed plugin card: name, version, author, source, permissions chips, enable/disable, uninstall, update badge.
- Plugin detail: settings form, panels, tools, homepage, license, logs.
- Install button: file picker + URL.
- Permission dialog: network hosts, secrets, exec, filesystem.
- Pack install/export in the Packs tab.

### 11.8 Mobile

- Keep current `lg` behavior.
- If a plugin panel is open on a narrow screen, show a “Panel” button that opens a full-height sheet. This can be Phase 1 if time allows; otherwise document the limitation.

### 11.9 Tests

- Pure tests for resolver, `dataVersion`, action URL validation.
- Component tests are not currently used; keep to pure functions where possible.
- `npm run typecheck`, ESLint, 47 existing tests.

---

## 12. Backend changes

### 12.1 Manifest

`backend/app/features/manifest.py`:

- Add `PanelAction`, `SettingSpec`, `PermissionSpec`.
- Extend `PanelSpec`.
- Extend `PluginSpec`.
- Parse `[package]`, `[permissions]`, `[settings.*]`, `[[plugins.tools]]`.
- Validate.
- Scan installed roots.
- `invalidate()`.
- `panel_owners()` includes installed panels.
- `tool_groups()` includes declarative tools by name.

### 12.2 Panels

`registry.py`:

- Extend `Panel`.
- `runtime_panel` / `drop_runtime_panel`.
- `attach_kernel` hooks.

`state.py`:

- Add data fields to the view.
- Keep `fold` and person-wins unchanged.

`data.py`:

- `publish`, `latest`, `version`, validation, size cap.

`actions.py`:

- `resolve`, `merge`, `invoke`.
- Use the normal tool path.

`router.py`:

- Data/action routes.

`publish.py`:

- `panels_changed` after publish/remove.

### 12.3 Packs

`loader.py`:

- Parse `panels: panels.json`.
- `PackPanel` descriptor.
- Register/unregister.
- `refresh()`.

`author.py`:

- `pack_write` accepts panels.
- `pack_remove` unregisters.

### 12.4 Extensions

New `backend/app/features/extensions/` as described.

### 12.5 Wiring and kernel

`wiring.py`:

- `_owns` includes declarative tool names and panel ids.
- `panels.registry.attach_kernel`.
- Mount installed plugins.

`kernel.py`:

- No fundamental change; ensure `mount`/`unmount` handle declarative plugins and runtime panels.
- Expose `mount` for the installer.

### 12.6 API

`api/agent.py`:

- Extend plugin rows.
- Add extension routes or include a new router.

`main.py`:

- Load lockfile/installed plugins at startup.
- Keep `panel_publish.load()`.
- Mount the extensions router via the manifest.

### 12.7 Injection scanner

`features/safety/injection.py`:

- Add `pk_*` and declarative HTTP tools to untrusted/scan-only lists.
- Envelope their output.
- Add tests.

---

## 13. Testing strategy

### 13.1 Backend unit tests

| Area | Tests |
|---|---|
| Manifest | Parse `[package]`, permissions, settings, tools, panels; reject bad API, duplicate ids, `react:` installed, path traversal, missing `data_from` |
| Panel data | Latest tool result, explicit publish, version increments, 64 KB cap, schema validation, missing data |
| Panel actions | Allowlist, args merge, READ immediate, ACT approval pending, unknown action, cross-plugin tool denied, failure result |
| State | Person wins, data fields in the view, unload/reload preserves arrangement |
| Publish | `panels_changed` on publish/remove |
| Packs | Parse `panels.json`, register/unregister, uninstall removes, zip safety |
| Installer | Bad zip, zip-slip, symlink, duplicate id, incompatible API, checksum mismatch, signature, rollback, uninstall |
| Settings | Encrypt/decrypt, mask, required, per-plugin scope |
| HTTP tools | Method/url/query/headers, secret resolution, non-2xx, timeout, host allowlist, private IP block, redirect block, size cap |
| Injection | `pk_*` and HTTP output is untrusted |
| Regression | All existing 40 plugins load; all existing tests pass |

### 13.2 Frontend tests

- `panelKind` resolution: built-in, generic, ui, unknown.
- `dataVersion` derivation from messages.
- Action URL allowlist.
- Map payload validation/fallback.
- Sandbox message validation (pure functions).
- Existing 47 tests.

### 13.3 Integration tests

- Start the app with a fixture plugin root.
- Install a fixture package, mount it, call its tool, assert panel data, uninstall.
- Install a pack zip with a panel, assert registration, remove, assert cleanup.
- Mock the Google Directions API; assert text, payload, panel open.
- Assert `panels_changed` on publish.

### 13.4 Manual verification

- Google Maps with a real key (and without a key).
- A second chat has separate panel data.
- Person closes a panel; the agent cannot reopen it.
- Disable/enable the plugin; arrangement returns.
- Install from zip; uninstall; no restart.
- Secret never appears in the browser network tab, SSE, logs, or chat.
- Mobile: no regression.

### 13.5 Commands

```bash
cd backend && uv run pytest -q && uv run ruff check app tests
cd frontend && npm run typecheck && npx eslint src && npm test
```

Keep the counts green: 677 backend tests, 47 frontend tests before this work; add new tests per phase.

### 13.6 Test fixtures

- `backend/tests/fixtures/plugins/hello-panel/` — a declarative plugin with a markdown panel.
- `backend/tests/fixtures/plugins/maps/` — the Maps package with a mocked HTTP response.
- `backend/tests/fixtures/packs/maps-pack/` — a pack with `panels.json`.
- Malicious fixtures: zip-slip, symlink, bad signature, duplicate id.

---

## 14. Rollout and migration

### 14.1 Additive first

- Add fields with defaults; no behavior change.
- Add generic renderers; built-in `react:` still works.
- Add data/action endpoints; no existing endpoint changes shape.
- Add `panels_changed` on publish; a bug fix.
- Add pack panels; optional.
- Add the installer behind `extensions_enabled` (default off until Phase 2 is tested).
- Add declarative tools behind the same flag.
- Add sandbox UI behind `sandbox_ui_enabled`.
- Add the registry behind `registry_enabled`.

### 14.2 PR sequence

1. **PR 1 — Panel contract**: manifest fields, registry/state, data, actions, map/cards, tests. No installer.
2. **PR 2 — Maps reference**: built-in plugin + fixtures + docs.
3. **PR 3 — Publish push**: `panels_changed` on publish/remove.
4. **PR 4 — Pack panels**: `panels.json`, runtime panels, tests.
5. **PR 5 — Pack install/export**: zip install, UI, tests.
6. **PR 6 — Package model**: `[package]`, installed root, validation, lockfile.
7. **PR 7 — Installer**: API, hot mount for declarative, restart for Python, UI.
8. **PR 8 — Settings/secrets**: table, crypto refactor, UI.
9. **PR 9 — Declarative HTTP tools**: handler, JMESPath mapping, permissions.
10. **PR 10 — Registry/signing**: index, Ed25519, search/update/export.
11. **PR 11 — Sandbox UI**: asset route, iframe host, protocol, example.
12. **PR 12 — Docs and scaffolding**: authoring guide, API reference, `new-plugin` script.

### 14.3 Backward compatibility

- Existing `FEATURE.toml` files work unchanged.
- Existing `react:` panels work unchanged.
- `panel_publish` works unchanged, plus a new push.
- Existing packs work unchanged.
- Existing `PANELS` keys and state events are unchanged.
- New table is created by `init_db`; no manual migration.
- Lockfile is created on first install; no existing data.
- If the extensions flag is off, installed packages are ignored and the built-in tree behaves exactly as today.

### 14.4 Rollback

- Disable the feature flag; installed plugins are not mounted.
- Keep package files and lockfile; a later enable restores them.
- For a bad update, keep the previous version directory until the new one is healthy; on failure, restore it.
- Python plugins: a failed import logs and marks `failed`, like kernel plugins today.

---

## 15. Risks and mitigations

| Risk | Likelihood | Impact | Mitigation | Trigger |
|---|---|---|---|---|
| Panel data bloats the DB | Medium | Medium | 64 KB cap; latest-only reads; spill-to-vault later | DB growth or slow panel loads |
| SSE storms during streaming tools | Medium | Medium | Coalesce `panel.data`; notify with version, fetch payload | High event rate |
| Map iframe blocked by Google | Low | High | Test real URLs; fallback to summary + link | Blank iframe |
| Zip-slip / malicious package | Medium | High | Path checks, no symlinks, size limits, signatures | Install of untrusted file |
| Secret leak in logs/SSE | Low | High | Mask, redact, tests, no secrets in panel data | A secret string appears in a response |
| SSRF via HTTP tool | Medium | High | Host allowlist, no redirects, private IP block | A tool calls a local address |
| Python hot-load leaks | High | Medium | No hot Python; restart required | A Python package install |
| Panel action bypasses safety | Low | High | Use the normal `tool.call` path; never call the handler directly | Action on an ACT tool |
| Panel id collision | Medium | Low | Namespacing for installed/pack panels; unique check | Two plugins use `maps` |
| Person-wins regression | Low | High | Keep `state.py` unchanged; add regression tests | Agent overrides a person |
| Mobile regression | Medium | Medium | Keep current `lg` behavior; add sheet later | Panel hidden on phone |
| Registry supply chain | Medium | High | Signatures, fingerprints, verified publishers | Install from registry |
| API version drift | Medium | Medium | `PLUGIN_API`, compatibility check, deprecation policy | Old plugin on new host |

---

## 16. Open decisions

| Decision | Recommendation | Why |
|---|---|---|
| Community default: declarative or Python? | **Declarative** | Safer, portable, hot-installable; covers most integrations |
| Third-party React in the dashboard? | **No** | Unsafe and couples plugins to the frontend build |
| Panel data: events or a table? | **Events for v1** | Reuses the log, audit, replay, no migration |
| Hot-load Python plugins? | **No in v1** | `sys.modules` leaks, rollback unsafe |
| Merge packs and plugins? | **No for now** | Packs are the no-code tier; plugins are integrations |
| Panel ids namespace? | **Yes for installed/pack panels** | Avoid collisions |
| Registry hosting? | **Static index first** | No server to run; GitHub Pages is enough |
| Mobile panels? | **Keep current, add a sheet in Phase 1 if time** | Avoid scope creep |
| Sandbox UI protocol? | **postMessage + source check** | Simple, safe, no token |
| Settings storage? | **DB table + Fernet** | Existing patterns, per-plugin scope |

---

## 17. Definition of done

### Phase 0

- [ ] `PanelSpec`/`Panel`/`PanelView` carry data/action fields.
- [ ] `panel.data` event and endpoint work.
- [ ] `panel.action` endpoint uses the normal safety path.
- [ ] `map` and `cards` render without plugin-specific frontend code.
- [ ] `panel_publish` pushes `panels_changed`.
- [ ] Built-in Google Maps plugin works with a mocked API in tests and a real key manually.
- [ ] Person-wins, drag/reorder, unload/reload unchanged.
- [ ] Backend tests, Ruff, frontend typecheck, ESLint, 47 tests pass.
- [ ] `docs/27-plugin-authoring.md` and `docs/28-plugin-panel-api.md` drafted.

### Phase 1

- [ ] `PACK.md` can reference `panels.json`.
- [ ] Pack panels register/unregister with the `packs` plugin.
- [ ] Pack zip install/uninstall/export works.
- [ ] Pack panels use generic kinds only.
- [ ] `pk_*` output is scanned as untrusted.
- [ ] No restart.

### Phase 2

- [ ] `plugin.toml` package validation.
- [ ] Installed root + lockfile.
- [ ] Installer API/UI.
- [ ] Declarative HTTP tools with permissions and mapping.
- [ ] Settings/secrets encrypted and masked.
- [ ] Hot install for declarative; restart for Python.
- [ ] Export `.edithplugin`.
- [ ] Google Maps installable package works.

### Phase 3

- [ ] Registry index/search.
- [ ] Ed25519 signatures.
- [ ] Update/rollback.
- [ ] Share/export flow.
- [ ] Verified publisher UX.

### Phase 4

- [ ] Sandboxed UI asset route.
- [ ] postMessage protocol.
- [ ] Custom panel example.
- [ ] Security tests.

### Phase 5

- [ ] Out-of-process plugin host.
- [ ] JSON-RPC tool calls.
- [ ] Permission enforcement.
- [ ] Lifecycle and health.

---

## Appendix A — Current file map

| Concern | File |
|---|---|
| Manifest, plugin/panel schema | `backend/app/features/manifest.py` |
| Kernel, mount/unmount, ownership | `backend/app/core/kernel.py` |
| Wiring, registries, services | `backend/app/wiring.py` |
| Panel registry | `backend/app/features/panels/registry.py` |
| Panel state, person-wins | `backend/app/features/panels/state.py` |
| Published panels, iframe allowlist | `backend/app/features/panels/publish.py` |
| Panel tool, prompt section | `backend/app/features/panels/plugin.py` |
| Panel API | `backend/app/features/panels/router.py` |
| Tool registry, dynamic tools | `backend/app/agent/registry.py` |
| Tool/result types | `backend/app/agent/types.py` |
| Core loop, `tool.result` | `backend/app/core/loop.py` |
| UI projection | `backend/app/agent/adapters/projection.py` |
| Pack loader/scripts | `backend/app/features/packs/loader.py` |
| Pack authoring | `backend/app/features/packs/author.py` |
| Plugin list/unload/reload API | `backend/app/api/agent.py` |
| Startup, router mounting | `backend/app/main.py` |
| Panel types | `frontend/src/lib/panels.ts` |
| Panel renderers | `frontend/src/app/(app)/agent/panels/registry.tsx` |
| Generic panel | `frontend/src/app/(app)/agent/panels/generic-panel.tsx` |
| Panel view model | `frontend/src/app/(app)/agent/panels/use-panels.ts` |
| Agent layout | `frontend/src/app/(app)/agent/agent-view.tsx` |
| SSE store | `frontend/src/components/agent-events.tsx` |
| Plugins settings | `frontend/src/app/(app)/settings/plugins/plugins-view.tsx` |

## Appendix B — Minimal panel descriptor

```json
{
  "id": "my-plugin.hello",
  "title": "Hello",
  "summary": "a friendly note from my plugin",
  "kind": "markdown",
  "order": 80,
  "icon": "panel",
  "auto_open_on": ["my_hello"],
  "data_from": "my_hello",
  "empty": "Call my_hello and the note appears here.",
  "actions": [
    {"id": "refresh", "label": "Refresh", "kind": "client"}
  ]
}
```

## Appendix C — Minimal declarative plugin

```toml
[package]
id = "hello"
version = "1.0.0"
api = 2
title = "Hello"
summary = "A minimal declarative plugin."

[permissions]
network = []
secrets = []

[[plugins]]
name = "hello"
title = "Hello"
summary = "A minimal declarative plugin."
group = "Tools"

[[plugins.tools]]
name = "hello_world"
description = "Return a greeting."
risk = "read"

[plugins.tools.http]
method = "GET"
url = "https://example.com/hello"
timeout = 10

[plugins.tools.result]
text = "{message}"
panel = "hello.hello"

[[plugins.panels]]
id = "hello.hello"
title = "Hello"
summary = "the greeting"
kind = "markdown"
order = 80
auto_open_on = ["hello_world"]
data_from = "hello_world"
```

## Appendix D — Google Maps data payload

```json
{
  "title": "Berlin → Hamburg",
  "origin": "Berlin",
  "destination": "Hamburg",
  "distance": "289 km",
  "duration": "3 h 12 min",
  "mode": "driving",
  "embed_url": "https://maps.google.com/maps?saddr=Berlin&daddr=Hamburg&output=embed",
  "steps": [
    {"instruction": "Take A24 toward Hamburg", "distance": "120 km"},
    {"instruction": "Continue to Hamburg city center", "distance": "169 km"}
  ]
}
```

## Appendix E — Test matrix

| Scenario | Expected |
|---|---|
| Generic panel, no data | Empty state, no errors |
| Tool returns `panel_data` | Panel opens, data renders, version increments |
| Tool returns invalid schema | Tool error, panel keeps old data |
| Person closes panel | Agent open is refused, attempt logged |
| Panel action READ | Runs immediately, panel updates |
| Panel action ACT | Approval card, `202`, panel updates after approval |
| Panel action unknown | `422`, no tool call |
| Install declarative zip | Hot mount, panel appears, no restart |
| Install Python zip | Files installed, `restart_required`, no hot mount |
| Bad zip path | Refused, nothing written |
| Duplicate plugin id | Refused |
| `react:` in installed plugin | Refused |
| Secret missing | Tool error with settings hint |
| Secret set | Tool uses it; API never returns it |
| HTTP tool non-2xx | `ok=False`, short body |
| HTTP tool private IP | Refused |
| Uninstall plugin | Panel/tool removed, state events retained |
| Registry tampered package | Refused |

---

## Appendix F — Glossary

- **Kernel plugin** — in-process Python plugin declared by `FEATURE.toml`, mounted by the kernel.
- **Pack** — a no-code capability bundle (`PACK.md`) the model unlocks with `use(pack)`.
- **Panel** — a surface beside the chat, described by the server and rendered by the dashboard.
- **Panel descriptor** — the manifest record of a panel (`kind`, `data_from`, `actions`, …).
- **Panel data** — the JSON a plugin publishes for its panel, scoped to a chat.
- **Panel action** — a declared interaction in a panel footer.
- **Extension package** — an installable plugin folder/zip (`plugin.toml` + files).
- **Declarative tool** — an HTTP tool defined in the manifest, no Python.
- **Sandboxed UI** — plugin HTML/JS in an iframe with a postMessage bridge.
- **Lockfile** — `installed.json`, recording versions, hashes, enabled state.
- **Registry** — a static index of shareable plugin packages.
