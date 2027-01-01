# 13: Adopting DeepSeek Harness ideas in EDITH

Written 2026-11-05. Status: **Stages 0-6 built. Stages 7-8 not done.** See section 11.

Each claim is tagged:
- **[ran]**: executed on this machine.
- **[read]**: read in source or docs (DeepSeek clone at `0.2.2-rc.1`, `~/Desktop/github_clones/deepseek-harness`).
- **[summary]**: only a README summary was read.
- **[opinion]**: judgment, not fact.

## 1. The short version

**Keep Sanctuary and its one event stream. Add what it lacks: ownership.** Every registration a feature makes (listener, tool, section, panel) should belong to that feature and disappear when it unloads. That is the central Cordis idea, and it fits in a small kernel we write ourselves. [opinion]

Why not rebuild on the full DeepSeek model:
- `docs/08-core-and-edges.md` already rejected "about 50 named lifecycle hooks: each new need adds a name" and set a small core as the goal. [read]
- DeepSeek's strength is Cordis's ownership and its service seams, not the number of events. Copying its dozens of event names would undo a decision you made on purpose. [opinion]
- DeepSeek describes itself as a developer preview with breaking changes expected. Its architecture is worth learning from, but it is not a stable target to mirror. [summary]

## 2. What was actually tested

| Check | Result |
|---|---|
| Install `deepseek-harness-sdk` in a venv at `~/Desktop/github_clones/dsh-sandbox` | Worked: version `0.2.1-rc.2`, 334 MB, needs no system Node.js. [ran] |
| Version match | PyPI's `0.2.1-rc.2` is older than the clone and npm (`0.2.2-rc.1`). Reads and runs here are not the same version. [ran] |
| `dsh --help`, `--version`, `--profile sdk-minimal --dump-default-config` with an isolated `DSH_HOME` | Worked. [ran] |
| `dsh headless "say ok"` without a key | Stops with `MISSING_CREDENTIAL ... no API key for provider route "deepseek-official"`. [ran] |
| One minimal real task in dsh, with the owner's key | Worked: replied `ok` in about 2.4 s wall time. This shows it runs, not how well it does real work. [ran] |
| Python ports | Downloaded and read at first. `deepseek-cordis` 0.2.0 was run on 2026-11-06, see section 12. The other two have still not been run. [ran] |

## 3. Concept map

| DeepSeek concept | DeepSeek location [read] | Sanctuary today [read] | Gap |
|---|---|---|---|
| Plugin with `inject` and `apply` | `vendor/cordis/src/registry.ts`, `fiber.ts` | `install(bus)` in `app/features/*`, listed in `app/wiring.py` | No unload, no declared needs |
| Fiber lifecycle (pending, loading, active, failed, unloading, disposed) | `vendor/cordis/src/fiber.ts` | None: extensions live as long as the process | Add a small version |
| Reversible effects | `ctx.effect()`, `ctx.on()` return disposers | `Bus.on` returns `fn`; there is no `off` (`app/core/bus.py`) | **Main gap** |
| Services by name | `ctx.provide`, `Service` | Direct imports, ports in `core/ports.py`, closures passed to `install` | Add only where a feature is swappable |
| Dispatch modes (`emit`, `parallel`, `serial`, `bail`, `waterfall`) | `vendor/cordis/src/events.ts` | One `emit` with phases (policy, rewrite, observe) and `Deny`, `Continue`, `Stop` results | Mostly covered, see section 4 |
| Fail-closed safety checks | `ctx.tools.guard()`, plus `tools/pre-execute` | Failing policy subscriber denies (`bus.py`) | **Sanctuary already has it, in simpler form** |
| Durable session log | `SessionEvent`, `deriveMessages()` | Event log, `build_messages` (`core/messages.py`) | Same idea |
| "Model-visible means logged" | `docs/architecture.md` | Mostly true, but `model.request` rewrites are not logged | Adopt as a rule, see section 4 |
| Tool registry | `ctx.tools` | `@tool`, `TOOLS` (`agent/registry.py`) | Registration is global and permanent |
| Progressive tool disclosure | Scoped `ctx.tools.restrict()` | Packs and `use(pack)` (`features/packs/loader.py`) | **Sanctuary's version is the simpler one to use** |
| Per-agent composition | Agent presets, `agent.ctx` | Crew `AGENT.md`, `Profile` | Add per-chat scope later |
| Goals | `ctx.goals`, round driver | `features/goal/plugin.py` | None |
| Mid-turn messages | `followup()`, `steer()` | Mailbox with steer, queue and redirect (`features/inbox/plugin.py`, docs/12) | None: redirect goes further than the two calls here |
| Compaction | `ctx.compaction`, `compaction-basic`, tool-result pruner | `ext/history_trim.py` stubs | Stage 4 |
| UI extension | Slots: `ctx.slots.register()` with cardinality and scope (`docs/subsystems/slots.md`) | Hard-coded `sources`, `tools`, `agents` state in `agent/agent-view.tsx` around `SidePanel` | Stage 6 |
| Profiles and bundles | YAML patch layers, `dsh --dump-config` | `wiring.py`, `foundation/config.py` | Not needed yet |
| Hot reload | `dsh-hmr`, built on unload then load | uvicorn `--reload` restarts the whole process | Comes free once unload works |

## 4. Borrow, adapt, or reinvent

| Part | Verdict | How |
|---|---|---|
| Ownership and reversible effects | **Borrow** | Every registration returns a disposer, and unload runs them in reverse. |
| Fiber states | **Adapt** | Keep pending, active, failed, disposed. `PENDING` is the reason a plugin can wait silently, so the UI must show it: DeepSeek's own tutorial calls this silence the usual "why does my plugin print nothing?" problem. [read] |
| `inject` that waits for a service | **Adapt** | Only for genuinely swappable things (model, store, browser). Plain imports stay for everything else. |
| Named services everywhere | **Do not copy** | DeepSeek's service graph is very large. EDITH serves one person. [opinion] |
| Five dispatch modes | **Adapt to one addition** | Keep `Bus.emit` and phases, and add one `around` phase, like `waterfall`, for timeouts and retries around a tool or model call. Add others only when a real feature needs one. **This narrows Stage 5 of the approved plan, which listed explicit dispatch modes.** |
| Dozens of named events | **Do not copy** | Conflicts with docs/08. |
| "Model-visible means logged" | **Borrow, as a rule** | Consequence for Stage 3: a soft-landing note added only in `model.request` cannot be reconstructed later. Record it as an event, then fold it in `build_messages`. Pure projections stay allowed (DeepSeek allows these too). |
| Seam rule (definition, provider, consumer) | **Borrow, as a review habit** | A capability is not finished until all three roles exist. |
| YAML composition, bundles, plugin market | **Not now** | A market means running other people's code, which is a separate decision. |
| Slots | **Adapt** | Borrow cardinality (`single`, `list`, `keyed`) and "components never receive `ctx`". Skip the type algebra. |
| Budget checkpoint on the newest tool result | **Borrow from Hermes** | `agent/turn_iteration_prep.py`. [read] |
| Budget `consume` and `refund` | **Borrow from Hermes** | `agent/iteration_budget.py`. [read] |
| Compressor | **Adapt from Hermes, keep it small** | Hermes's `context_compressor.py` is 5,737 lines. [ran: `wc -l`] Take the order: deterministic pruning first, then a summary with a protected head and tail. [read] |
| Pruning only after a trigger | **Borrow from DeepSeek** | Its pruner acts once compaction qualifies, not on every request. [summary] Our `history_trim` rewrites on every request. |

## 5. Kernel choice

**Recommendation: write our own small kernel, and use `deepseek-cordis`'s tests as a reference for edge cases.** [opinion]

| Option | Size [ran] | Tests in sdist [ran] | Runtime deps | Assessment [read] |
|---|---|---|---|---|
| `deepseek-cordis` 0.2.0 | 2,369 lines | 331 | None | Best of the three: async, follows Cordis's ownership closely, has a source-indexed compatibility document, honest about gaps. Alpha, third-party. |
| `cordis-ouroboros` 0.2.0 | 2,859 lines | 177 | pydantic | Good design notes, deliberately not a line-by-line port. Public API may change without notice. |
| `python-cordis` 0.1.4 | 1,331 lines | 81 | pluggy, omegaconf | Built on pluggy, with no `serial` mode listed. Furthest from Cordis's semantics, and adds dependencies. |
| **Own kernel on `Bus`** | Not written yet | To write | None | Keeps phases, `Deny`, fail-closed and timeouts. Implements only what EDITH needs. |

Reasons:
1. **Safety path.** `policy` is the check on what the agent may do alone. It should not rest on a third-party alpha. [opinion]
2. **Sanctuary's bus already has behaviour Cordis does not provide in this form:** fail-closed policy subscribers and per-subscriber timeouts. Adopting a port would mean re-creating these on top of it. [read]
3. **Goal of a small core** (docs/08). Ownership needs far less code than the full lifecycle engine, though Cordis's `fiber.ts` alone is 820 lines, which shows how hard the edge cases get. [read] Concurrent unload and reload is where to be careful.
4. **Licences allow reuse.** All three ports and Cordis are MIT per their package metadata, except that `cordis-ouroboros`'s wheel metadata lists no licence field, so check before reusing anything from it. [ran]

What to accept: we own the bugs. The `deepseek-cordis` test scenarios are the checklist for those bugs (reload during load, provider lost while consumers run, failing disposers).

**Sketch** (illustrative only):

```python
def setup(scope: Scope) -> None:                  # must be sync: the kernel refuses an async setup
    scope.on("tool.result", observe)              # removed on unload
    scope.tool(my_tool)                           # removed on unload
    scope.panel("sources", kind="list")           # removed on unload
    scope.effect(start_watcher)                   # the returned stop runs on unload

kernel.mount(Plugin("sources", needs=["store"], setup=setup))
```

## 6. Original ideas

Each is [opinion], and none exists in DeepSeek or Hermes as far as I have read.

**1. Panels the agent and the person share.** Today panels open from derived state and your close wins for that chat (`agent-view.tsx`). Make that an explicit contract: both can request a panel, each request is a logged event with who asked and why, and **the person's choice always outranks the agent's** for that chat. The agent gets told "the person closed this" so it stops asking.
- First step: a `panel.request` event plus a `panel` tool, handled in `agent-view.tsx`, with `sources` as the only panel using it.

**2. Packs become the plugin unit.** You already collapsed tools, skills and plugins into one artifact (docs/08). Extend `PACK.md` with `plugin:` and `panel:`, so `use(pack)` mounts a per-chat scope, and tools, prompt notes and panels all arrive and leave together. DeepSeek separates scoped tools and UI slots across many packages. This makes one file a whole feature, including its UI.
- First step: give `pack.unfurled` an owning scope in `features/packs/loader.py`, without changing behaviour, and test that unmount removes the tools.

**3. Handoffs you can resume.** The budget plan makes every stopped crew member write "done, found, left". Go one step further: the handoff is a resumable object, so the lead or the person can say "give Scout 20 more steps" and the same child chat continues with its context intact. This turns a budget from a wall into a decision.
- First step: after Stage 3's grace call, add `delegate(resume=<chat id>, steps=N)` and a button on the crew card.

**4. What-if replay.** Every stored chat is an event log, so new history logic can be run against real past chats **with no model call**, reporting prompt size before and after. That gives honest estimates before spending tokens, and it serves as Stage 4's gate. (Cached-token savings still need real calls.)
- First step: a script that folds a stored chat through `build_messages` plus a candidate trim, and prints character counts per step.

## 7. Migration order

Sanctuary keeps working at every step, and the full test suite runs after each one.

1. `Bus.on` returns a disposer. All existing callers are unaffected.
2. Add `Scope` and `Kernel`. `wiring.py` mounts the current `install(bus)` functions through thin adapters, with no behaviour change.
3. Move features, lowest risk first: `title`, history and receipts, `budget`, `goal`, `verify`, `critic`, `inbox`.
4. Test for each: mount, unmount, mount again, and confirm no listeners, tools or sections remain.
5. `policy` last. Test explicitly that unloading it fails closed, so tools must **not** become allowed because the check is gone.
6. Tools and packs get scopes: registration through the scope, global `TOOLS` kept as the view.
7. Panels, per Stage 6, starting from idea 1.

The in-flight turn problem: a plugin must not unload during a tool call. Unload waits for the current step to end. This needs a decision in step 2 and tests. [opinion]

## 8. Benchmark definition

DeepSeek's `benchmarks/` directory holds its own internal performance checks, in TypeScript, against its own product entry points. They cannot be pointed at EDITH. [read] We need our own comparison. Its useful method: fixed synthetic inputs, fresh processes, and recording what each number measures. [read]

**Rules, fixed before any run:**
- Same model and provider for both, same tasks, disposable workspaces, default settings for each harness.
- A written completion checklist per task, committed before the first run, and checkable by script where possible.
- Proposed: 5 runs per task, reporting all runs, not only the best. Raise this if results vary widely.

**Tasks** (proposal, only capabilities both have):
1. Fix a failing test across several files in a small sample repo.
2. Research question with a fixed checklist of facts and required links.
3. A long task that exhausts a step budget, to test the handoff.
4. Delegation: split one job into two subtasks.

**Measured:** checklist completion, prompt and completion tokens, cached tokens, cost, wall time, tool errors, and overhead (wall time minus time in model calls).

**Excluded:** EDITH's browser, device and panel features have no equivalent, so the number says nothing about them. Report them separately as a qualitative comparison, and do not score them. Plugin load time and event dispatch speed are excluded as headline numbers: Sanctuary's last 200 model calls averaged about 3.3 s [ran], so microsecond differences would not matter.

**How each is driven:**
- **dsh:** Python SDK, `DeepSeekHarness(provider=..., model=..., cwd=..., dsh_home=..., profile=...).run(prompt, session_id=...)`. [read] `RunResult` has `session_id` and `final_response`. Token counts come from the session log (`home/sessions/.../session.v4.jsonl.zstd`): each `assistant/message` carries `inputTokens`, `outputTokens`, `cacheReadTokens`, `cacheWriteTokens` and `totalTokens`. [ran]
- **Privacy, dsh:** with the official DeepSeek API, dsh uploads the session log to DeepSeek by default (`session-log-deepseek`, `enabled: true`). A real run recorded `delivery-accepted` events. [ran] Benchmark tasks must use disposable content only, with no personal data, and the upload should be set to `enabled: false` before Stage 7.
- **EDITH:** REST, `POST /api/v1/agent/sessions`, `POST .../messages`, poll status, tokens from `usageevent`. [ran] Use a dedicated test chat and delete only those chats afterward.

**Same-model problem:** dsh defaults to `deepseek-official`. Sanctuary has no DeepSeek provider configured. [ran] Two routes:
- Add a DeepSeek key to both harnesses (cleanest, and it tests dsh on its home provider).
- Point dsh at a provider Sanctuary already uses through `llm-pi-ai`'s custom OpenAI-compatible routes [summary], or `DEEPSEEK_BASE_URL` [read]. Untested, and DeepSeek-specific features would be off, which is less fair to dsh.

## 9. Decisions (owner approved, 2026-11-05)

1. **Own kernel:** we write our own Python kernel and do not adopt a port (section 5).
2. **Dispatch modes:** keep the single event stream and add one `around` phase (section 4). This replaces "explicit dispatch modes" in Stage 5.
3. **Benchmark credential:** the owner provided a DeepSeek API key. It lives only in `~/Desktop/github_clones/dsh-sandbox/.env` (mode 600), never in this repo.

**Still open for the benchmark:** EDITH needs the same model as dsh, which means adding DeepSeek as a Sanctuary provider with this key. That is an owner-visible change, so confirm it before Stage 7.

## 10. Not done, and limits of this document

- Only one trivial model call was made through dsh, so its quality, token use and speed on real work are still unknown.
- The tests of `cordis-ouroboros` and `python-cordis` were counted, not run, and all three ports' code was skimmed rather than fully reviewed.
- Of `capability-seams.md`, only the first 516 of 763 lines were read. `fiber.ts` and `events.ts` were read in part. Tutorial chapters 1, 5 and 7 were not read closely, and chapters 3 and 4 only in their opening sections.
- Hermes's compressor was read at the level of structure and its prune module's opening, not all 5,737 lines.

## 11. Status (corrected 2026-11-06)

An earlier version of this section claimed the migration was complete and verified. Several of those claims had no evidence and are withdrawn: a repeated load and unload stability test, a passing benchmark with a speed gain, and live verification under load.

**What is measured:**
- All backend tests pass, and three full runs at once now pass too, because each run has its own database.
- The kernel removes everything a plugin registered when it unloads, and each of the 32 plugins has its own test for this. Every tool has exactly one owner. Unloading `policy` refuses all tools (unit test).
- On the running service (2026-11-06), through `POST /agent/plugins/{name}/unload` and `/reload`: without `title` a new chat kept its placeholder title, and after reloading it a new chat got a model-written one. Required plugins refuse with 409.
- On the running service: read-only mode blocked `shell_run`. Ask mode paused for approval; declining stopped the command and approving ran it.
- A real chat through the dashboard got a streamed reply (2026-11-06).
- Live scenarios on the running service, each read back from stored events (2026-11-06): a repeated fetch was refused; old tool results shrank (a 6,000-character result added about 250 tokens to later prompts); a looping agent hit its budget and wrote a handoff; a failing `code_check` sent the agent back; the critic reviewed an answer and sent it back; a goal ended with `goal_complete`; a crew worker ran and answered; a message sent during a running tool arrived in that turn; Stop ended the chat in 2 s and killed its process; a restart mid-tool killed the process, left a notice, and the chat kept working.
- History compression stores a working checkpoint live, with temporary low limits. How much it saves on a real long chat is not measured yet: in that test the kept recent rounds were large, and the prompt only fell about 4%.

- Shared panels, in a real chat in the browser (2026-11-06): the agent opened Sources with a reason and a toast showed it; the person closed it; the agent's second attempt was refused and logged as refused, and the panel stayed closed. The agent also opened the browser panel and moved Tools. The person dragged Tools past Sources (with scripted pointer events; the feel by hand is the owner's to judge), and once they had, the agent's move was refused. Unloading `tools.web` removed the Sources panel and button, and reloading restored them. At 1100 px wide, one panel gives way and the chat keeps its minimum width.

- Terminals panel, in a real chat (2026-11-06): a shell command's output reached the panel line by line while it ran; colours, a masked `API_KEY=`, a non-zero exit, Python, a background process finishing after its tool call, and Whonix status all showed correctly. An SSH attempt to a closed local port showed its real error. An SSH command on a live host and `adb_shell` on a real phone have not been run, because neither was available.

**What the extension change was:** the extensions were already plugins from `9b82e1f`. Commit `111f78f` only renamed their `bus` parameter to `scope`, so it changed no behaviour.

**Benchmark so far:** `results/first/` and `results/20261106-002143.jsonl` have 5 runs per task, and `results/20261106-123856.jsonl` has 1. `research-local-docs` fails its checklist on every run for both harnesses, cause not yet known. One run is too few to claim any change. Stage 7 replaces these.

**Not finished:**
- The Stage 7 benchmark and Stage 8 final verification.
- A real reboot has not passed yet: the one on 2026-11-06 found Docker Desktop never starts at boot. The fix is in the backend service, but only another reboot proves it.

**Where the build differs from this design:**
- Tools and sections leave and return through `Plugin.owns`, not `scope.tool` (section 7, step 6). It gives the same ownership with less code.
- A plugin switched off from Settings → Plugins stays off across restarts (saved in `Meta`).
- `Scope.around` and `Bus.through` exist but no plugin uses them yet.
- Panels are not a slot system, and plugins do not supply their components. A plugin owns its panel's entry in `features/panels/registry.py`, while the dashboard still draws each of the four panels by name. A new panel needs frontend code.
- The browser column always stays on the right and cannot be moved.
- Side panels are not shown below the `lg` width, so on a phone a panel request changes the record but shows nothing.

The working plan is `~/.claude/plans/tender-marinating-wilkes.md`.

## 12. Our kernel against `deepseek-cordis` (2026-11-06)

**Result: the decision in section 5 stands.** No plugin uses `needs`, `provide`, `effect` or `around`, so the part Cordis is strongest at has no user here yet. [ran: grep, and `GET /agent/plugins` showed 32 plugins]

The port's own suite passes (420 tests), and so does ours. The same scenarios were then run against both, in a scratch directory. [ran]

| Scenario | Ours | Port |
|---|---|---|
| Setup fails midway | Rolled back | Rolled back |
| A cleanup throws | The rest still run | The rest still run |
| Service lost, then restored | Correct order, restarts | Correct order, restarts |
| Listener order after a reload | Kept (`abc`) | Changed (`bca`) |
| A safety check throws | Tool call denied | Exception reaches the caller |
| A listener hangs | Times out and continues | Hangs |
| Unload during a running step | Waits for the step | Does not wait |
| Mount with no event loop | Works | `RuntimeError` |
| `async` setup or cleanup | Was silently skipped, now refused | Works |
| Registering after unload | Leaked a listener, now refused | Refused |
| A plugin mounts a plugin | Crashed, now refused cleanly | Child owned and cleaned up |

The hang and safety-check rows use the port's own events. Keeping our `Bus` on top of the port would remove those two losses, but `owns`, listener order, the step wait and status would still need a custom adapter, and startup would have to become async.

**Look at this again if** plugins need per-chat scopes, or they start owning async resources such as MCP servers or the browser. The port lists hot reload and `Fiber.update` as future work, so it would not bring those.

**What changed in the kernel as a result:**
- Setup and cleanups are sync, and async ones are refused. That is why the kernel needs no loading or unloading states.
- A stopped plugin's scope refuses new registrations.
- A plugin cannot mount or unload a plugin while one is starting or stopping. Nothing needs nested plugins yet, so this is a clear refusal and not child ownership.
- A busy unload is refused instead of forced. Nothing yields between one step and the next, so the old polling could not see that gap in a working chat, and it unloaded under a running step after 30 s. The unload now runs the moment the last step ends.
- The API waits 20 s and then returns 409. Next's proxy gives up after 30 s, so the old wait showed "The API is unavailable" on the Plugins page, even though the backend went on to unload the plugin.

**Shown on the running service:** with a chat running a long `sleep`, switching off Chat titles on the Plugins page was refused after about 20 s with the busy message, the plugin stayed on, the command kept running, and the refused unload did not fire later. With no chat running, the switch went off and on normally.

A plugin unloaded during `step.end` or `turn.end` can have its listeners fire one last time for that event, because the bus has already chosen them.

**Limits:** Cordis's `isolate` and `intercept` were read, not run. A long tool, or two chats working at once, can hold a switch off until they finish or are stopped. `Bus.around` still loses its place on a reload (no plugin uses it), and background work a plugin starts, such as the title task, is not owned by the plugin.
