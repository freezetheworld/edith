# 08 — One light core, everything at the edges

Written 2026-11-03. Status: **implemented** (see section 9 for what exists and where). Based on a read of Sanctuary's `backend/app/agent/` and of the Hermes agent (`~/Desktop/hermes-agent`, a clone of NousResearch/hermes-agent).

> **Correction to section 3 below.** The claim that Hermes sends every tool schema on every call was too strong. Hermes does defer some tools (MCP, plugin and a curated set of core tools) behind three bridge tools, `tool_search`, `tool_describe` and `tool_call` (`tools/tool_search.py`). Packs are therefore not a first. What differs here: an unlocked pack's tools become ordinary first-class schemas on the next step (no `tool_call` indirection), tools, notes and playbooks are one artifact, and the agent can author packs.

## 1. Goal

A tiny agent core that knows only: *take input, ask a model, run tools, repeat, emit events.* Tools, skills, goals, memory, approvals, titling, scheduling, loops, persistence and the UI all live at the edges and plug in through one uniform mechanism. Adding a capability must never mean editing the core, `profiles.py`, or a central prompt.

Target: core under ~300 lines, importing no DB, HTTP client, browser or FastAPI.

## 2. Where Sanctuary is today

The harness is ~3k lines and already has the right seed: `@tool` + `profile()` in `registry.py`, a `Profile` that is just prompt + tool names, `policy.decide`. But the core is still coupled to things that should be edges:

| Coupling | Where | What it should be |
| --- | --- | --- |
| Persistence | `loop.py` `add` / `update_message` / `set_status` open `Session(engine)` and write `AgentMessage` rows | The loop emits events; a store subscribes |
| Provider | `loop.py` calls `providers.stream`, handles `route` / `fallback` events | A `Model` port; routing and failover live behind it |
| Policy and approvals | `_run_tool`: `policy.decide`, DB autonomy re-read, `set_status("waiting")`, approval cards | A subscriber that can veto a `tool.call` |
| Goals and plans | `runner._run_with_goal`, `context.build` goal block, `commands.goal`, `plan_set` / `goal_*` tools, `goal_*` columns on `AgentSession` | One extension |
| Context | `context.build` hard-wires charter, memory, project, goal | Each source contributes its own section |
| Skills | Markdown in the vault, reachable only when the user types `/skill name`; the model cannot discover them | Discoverable packs the model can load |
| Capability docs | `profiles.py` ASSISTANT prompt has paragraphs about brave / ssh / adb / web and hand-lists ~50 tool names | Docs travel with the tool group |
| Runner | Queueing mixed with the browser singleton, auto-title, owner claims, restart recovery | A scheduler edge; anything that starts a turn is a trigger |
| Events | `bus.publish` imported directly; `ToolContext.web()` bakes a web event into the core type | Generic typed events |

## 3. What Hermes does, and what we take from it

Hermes states the same philosophy ("the core is a narrow waist; capability lives at the edges", a *footprint ladder*: extend code, then CLI plus skill, then gated tool, then plugin, then MCP, and a new core tool last).

**Worth borrowing**

- Tools self-register at import and are auto-discovered (no manual import list).
- `check_fn`: a tool is hidden when its key or service is unavailable.
- Skills as `SKILL.md` with frontmatter.
- The **prompt-cache invariant**: never mutate the prefix mid-conversation. Anything that changes the toolset or prompt takes effect next session, or is appended at the end.
- Tool schemas must not mention tools from other toolsets (the model hallucinates calls to missing tools).

**Not worth copying**

- Its practice contradicts the principle: `agent/` is ~136k lines, `auxiliary_client.py` is 8k, there are 80+ `hermes_state_*.py` files, and every god file is a "facade plus siblings".
- About 50 named lifecycle hooks (`pre_tool_call`, `pre_verify`, `transform_llm_output`, `on_kanban_*`, Telegram reaction hooks…). Each new need adds a name. Their own rubric rejects "hooks with no concrete consumer", which shows the sprawl keeps recurring.
- Every tool schema is sent on every call; all handlers return JSON strings.

## 4. The design

### 4.1 One event stream instead of named hooks

The core only ever produces and consumes **typed events**. A feature is a *subscriber* registered for event types, and it may do one of:

- **observe**: return nothing.
- **veto**: return `Deny(reason)`.
- **rewrite**: return a modified payload.
- **inject**: return extra events or messages to append.

Core event types (small and closed):

```
turn.start      model.request    model.delta     model.reply
tool.call       tool.result      turn.end        input (a trigger fired)
```

Extensions may define their own event types (`goal.updated`, `approval.requested`, `source.found`). The core never needs to know them. A "new hook point" costs zero API surface: it is just another event type.

Everything Hermes does with named hooks maps onto this:

| Hermes hook | Here |
| --- | --- |
| `pre_tool_call` | subscriber on `tool.call` returning `Deny` |
| `transform_tool_result` | subscriber on `tool.result` returning a rewrite |
| `pre_llm_call` | subscriber on `model.request` |
| `pre_verify` (keep going) | subscriber on `turn.end` returning `Continue(message)` |
| session start / end | `turn.start` / `turn.end` plus a `session` scope |

### 4.2 The log is the only state

The transcript is an **append-only event log**. Everything else is a projection (a fold) over it: UI messages, goal state, plan checklist, usage counters, titles.

Consequences:

- Rewind, branch, replay and deterministic tests come nearly free (Hermes spends dozens of `hermes_state_*` files on these).
- Goal state stops being columns on `AgentSession`; it is a fold over `goal.*` events. This removes the biggest migration risk from the first draft of this plan.
- The core needs only `Store.append(events)` and `Store.read(session)`. An in-memory store makes the core testable with no database.
- The UI stays as it is: a projection subscriber turns events into `AgentMessage` rows and keeps `bus.py` event shapes stable.

### 4.3 Capability packs that unfurl

Tools, skills and plugins collapse into **one artifact: a pack**.

```yaml
# pack manifest (illustrative)
name: ssh
summary: Run commands and move files on other machines over SSH.   # always visible, one line
requires: { env: [], service: ssh-agent }                           # gating (check_fn equivalent)
risk: act                                                           # default risk for its tools
tools: [ssh_hosts, ssh_run, ssh_upload, ssh_download, ssh_trust]
prompt: ssh.md        # usage doc, only shown once unfurled
```

- The model sees only a **stub per pack** (name plus one-line summary) and one meta-tool, `use(pack)`.
- `use(pack)` **unfurls** it: the pack's tool schemas and prompt fragment are appended to the end of the context, so the cached prefix is never touched.
- A small always-on set (`ask_user`, `use`, `vault_read`, `remember`) is the only fixed surface.
- Tools therefore carry their own docs. `profiles.py` shrinks to "which packs are pre-unfurled for this kind of agent".
- Prompt cost scales with what the task uses, not with what is installed. This fixes Hermes' "every tool sent every call" and our hand-listed 50 names.
- Today's vault `skills/*.md` playbooks become packs with no tools: a stub plus a prompt. One model-facing mechanism covers tools and skills.

### 4.4 Loops are policies

A loop is a function on `turn.end`: `after_turn(log) -> Continue(message) | Stop(reason)`.

- **goal**: continue until `goal_complete` / `goal_blocked`, within a cycle budget.
- **verify**: before finishing after edits, nudge once to check.
- **plan-then-execute**, **critic** (a second model reviews), **cron wake-up**: same shape.
- A chat composes several. Subagents are child sessions running the same core.

`runner._run_with_goal` disappears into a ~40-line `goal` extension.

### 4.5 Triggers

Anything that starts work calls `submit(session, input)`: a chat message, a slash command, cron, a webhook, the voice wake word, another agent. The scheduler (queueing, one turn at a time per shared resource, stop, restart recovery) is an edge subscriber, not part of the loop.

### 4.6 Agent-written packs (later)

The agent can author a pack (manifest plus script) into the vault. It starts quarantined at `ask` autonomy, and the owner promotes it. Sanctuary already has the vault, `skills/` and approval cards, so most of the pieces exist.

## 5. Core interface (sketch)

```python
class Model(Protocol):   async def stream(self, messages, tools) -> AsyncIterator[Event]: ...
class Store(Protocol):   def append(self, session, events): ...; def read(self, session) -> list[Event]: ...
class Tools(Protocol):   def visible(self, session) -> list[Schema]: ...; async def call(self, name, args, ctx) -> Result: ...

async def run_turn(session, input, *, model, store, tools, bus):
    # emit turn.start; loop: model.request -> stream -> model.reply
    # for each tool call: bus.emit(tool.call) (veto?) -> tools.call -> bus.emit(tool.result)
    # emit turn.end; if a subscriber returns Continue, go again; else stop
```

`bus.emit(event)` runs the subscribers in registration order and returns the (possibly rewritten) event or a `Deny`. That is the whole extension mechanism.

## 6. Extension map: today's code to its new home

| Today | Becomes |
| --- | --- |
| `policy.py` + approval cards in `loop._run_tool` / `runner._approve` | `policy` extension: veto on `tool.call`, emits `approval.requested` |
| `context.py` | `context` subscribers: charter, memory, project, goal, now |
| `runner._run_with_goal`, `commands.goal`, `plan_set`, `goal_*` | `goal` extension |
| `runner._auto_title` | `title` extension on `turn.end` |
| `history.py` trimming old page dumps | rewrite subscriber on `model.request` |
| `tools/*.py` | packs (`browser`, `brave`, `web`, `ssh`, `adb`, `memory`, `vault`, `shell`) |
| vault `skills/*.md` | tool-less packs |
| `providers.stream` | `Model` port implementation (routing and failover stay inside) |
| `AgentMessage` rows | projection subscriber over the log |
| `bus.py` | the same SSE fan-out, subscribed to events |
| `owners.py`, restart recovery | scheduler edge |

## 7. Plan (each step ships alone, behavior unchanged)

1. **Prototype the core standalone** (`app/core/`): `run_turn`, event types, subscriber bus, `Store` / `Model` / `Tools` ports. Tests use a fake model and an in-memory log. No imports from the rest of the app. Nothing wired yet.
2. **Adapters**: `Model` over `providers.stream`; `Store` that writes the log *and* projects `AgentMessage` rows so the frontend is untouched.
3. **Port policy and approvals** to a veto subscriber, and `context` to section subscribers.
4. **Port goals** to the loop-policy extension; delete `_run_with_goal`.
5. **Packs**: manifest loader, `use(pack)`, then convert `tools/` one module at a time. Convert vault skills last.
6. **Switch** `runner` to call the new core, retire `loop.py`.
7. Agent-written packs and the extra loop policies (verify, critic).

## 8. Risks and open questions

- **Event shapes the frontend depends on** (`message` upsert by id, `delta`, `session`, `deleted` in `bus.py`) must stay stable. Step 2's projection exists for this.
- **Over-abstraction** is the real danger. Rule: the core stays under ~300 lines; if it grows, something belongs at an edge. Do not add event types without a concrete consumer (Hermes' own lesson).
- **Subscriber failure**: one bad extension must not crash a turn. Run subscribers isolated, with a timeout, and fail open for observers and fail closed for policy vetoes.
- **Ordering**: veto and rewrite subscribers run in a fixed priority order (policy first). Decide whether priority is an explicit number or a declared phase.
- **Unfurl and weak models**: some providers may handle a mid-conversation toolset change badly. Needs a test against each configured provider, with a fallback of "unfurl at session start".
- **Migrating existing sessions**: old chats are `AgentMessage` rows with no event log. Either import them as `legacy` events or let the projection treat them as read-only history.
- **Event log storage**: reuse the existing Postgres table with a JSON column, or a new `agent_event` table. Leaning to a new table, with `AgentMessage` as a derived view.


## 9. What was built (2026-11-03)

| Piece | Where | Notes |
| --- | --- | --- |
| The core | `backend/app/core/` (events, bus, ports, loop, messages, fakes) | ~330 lines in `loop.py` + `bus.py` + `events.py`; imports nothing from the app (a test enforces it) |
| Adapters | `backend/app/agent/adapters/` | `ProviderModel` (over `providers.stream`), `SqlStore` (the `agentevent` table, importing old chats lazily), `RegistryTools` (tools + packs), `Projector` (events to the dashboard's `AgentMessage` rows and live stream, unchanged shapes), `rows` |
| Extensions | `backend/app/features/` | `context` (prompt sections), `receipts`, `policy` (veto + approvals), `goal`, `title`, `verify`, `critic`, `packs`, `mcp` |
| Wiring | `backend/app/wiring.py` | one place that plugs every extension into the bus; the runner calls it |
| Packs | `backend/app/features/packs/builtin/*/PACK.md` | see docs/09 |
| Tools added | `features/code/tools.py`, `recall.py`, `delegate.py`, `schedule.py`, `execute.py`, `author.py` | see docs/09 |

Differences from the plan above, and why:

- The old `loop.py`, `history.py` and `agent/context.py` are gone; `runner.py` now calls the core directly. No per-chat flag was needed because `SqlStore` imports a pre-core chat into the log the first time it is read.
- A subscriber that returns `Continue` marks the `turn.end` event `continued=True`, so later loop policies (goal, title, verify) do not also fire for a turn that is already going on.
- Pack prompt text for packs that are not open yet is delivered in the `use` tool result (appended, cache-safe), not as a mid-conversation system message, which some providers reject.
- Anchor patching shipped as `symbol` / `lines` / `text` anchors with a `part: "body"` option. A live run showed the model replacing a function with only its body; `symbol` replaces the whole definition, so a replacement that drops the signature is now refused with an explanation.
- Media (`vision_analyze`, `image_generate`, `say`) and a unified-diff input mode for `code_patch` were built after the first pass; video generation and analysis are not available.

### Gap analysis against Hermes (tool names from `hermes-agent/toolsets.py`)

| Hermes tool(s) | EDITH |
| --- | --- |
| `patch`, `read_file`, `write_file`, `search_files` | `code` pack: `code_patch` (anchors or unified diff), `code_read`, `code_write`, `code_search`, plus `code_diff`, `code_undo` |
| `terminal`, `process_manage` | `shell_run`; `proc_start/list/read/stop` (exec pack) |
| `execute_code` | `py_run` (no tool RPC sandbox) |
| `delegate_task` | `delegate` (parallel worker chats) |
| `todo_list` | `plan_set` (goal checklist) |
| `memory`, `session_search` | `remember`/`forget`, `session_search` |
| `cronjob_manage` | `schedule_add/list/remove` |
| `skills_list`, `skill_view`, `skill_manage` | vault playbooks as packs; `use`; `pack_write`/`pack_remove` (can also carry scripts) |
| `web_search`, `web_extract`, `x_search` | `web_search`, `web_fetch` (no X search) |
| `browser_exec`, `browser_cdp`, `browser_dialog` | `browser_*` and `brave_*` packs (no raw CDP tool) |
| `vision_analyze`, `image_generate`, `text_to_speech` | `vision_analyze`, `image_generate` (needs `SANCTUARY_IMAGE_MODEL`), `say` |
| `video_generate`, `video_analyze` | not available |
| `computer_use` | not available |
| `clarify` | `ask_user` |
| `kanban_*`, Feishu/Yuanbao/messaging tools, `manage_connections` | not applicable to a single-owner dashboard; MCP bridge covers external services |
| `tool_search` / `tool_call` deferral | packs + `use` |
| `pre_verify` hook | `verify` loop policy; `/critic` adds a second-model review |
