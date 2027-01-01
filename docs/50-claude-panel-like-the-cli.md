# 50 — The Claude panel works like the CLI (23 Nov)

## Problem

The owner: "the claude panel needs to update too, its too limiting", and, asked what it should do: pick model + account,
pick tier + folder, talk while it works, past sessions, "as close to the features of the cli as possible".

Today (`frontend/src/app/(app)/agent/panels/claude-panel.tsx`, `backend/app/features/claude/`):

- The header only *shows* the model and tier. The model comes from `settings.claude_model` or EDITH's `model` arg; the
  account is the global active one (docs/49); the tier comes from the chat's autonomy; the folder is always the Agent
  workspace. None of it can be chosen in the panel.
- Every turn is a new `claude -p` process. The composer is disabled while Claude works ("Claude is working"), so the
  owner can only wait or Stop (which kills the process).
- Only the latest session exists for the panel (`engine.session_for` = last `claude.session` row). "New session" hides
  the old one for good; older sessions cannot be resumed.
- No slash commands, no images, no plan mode, no effort.

## What the CLI can do headless (checked 22–23 Nov, Claude Code 2.1.330, haiku, scratch folder)

- `--input-format stream-json` keeps **one process** for many messages. A second user message written while the first
  was still running was queued and answered as its own `result` (ALPHA, then BRAVO).
- `{"type":"control_request","request":{"subtype":"interrupt"}}` stops the running turn
  (`result` `error_during_execution`); the next message continues the **same session** (it answered AFTER).
- `/compact` sent as a message works: `system` `status: compacting` → `compact_boundary` → empty `result`.
- The `system`/`init` event lists `slash_commands` (built-ins such as compact, clear, context, model, effort, plus the
  skills/commands of the folder), `model`, `permissionMode`, `cwd`, `tools`.
- Flags: `--effort low|medium|high|xhigh|max`, `--permission-mode plan|acceptEdits|auto|bypassPermissions|…`,
  `--add-dir`, `--fork-session` (with `--resume`), `--fallback-model`.

## What changes

### A. One live Claude process per chat (`engine.py`, new `live.py`)

- The first message of a chat starts `claude -p --input-format stream-json --output-format stream-json --verbose
  --include-partial-messages …` with `--session-id` (new) or `--resume` (existing) and the chat's settings (B), on the
  session's account (docs/49). The deny policy, `--strict-mcp-config` and the child env rules stay exactly as they are.
- Each `result` closes one turn, stored as today (`claude.turn`), so history, costs and the panel's replay are unchanged.
- The process stays up between turns and exits after 10 idle minutes (stdin closed); the next message resumes it.
- **Queue:** a message sent while Claude is busy is held by the backend (`claude.queue`, removable) and written when the
  turn ends. **Send now** = interrupt, then send. EDITH's `claude_ask` goes through the same queue and waits for its own
  result, so she and the owner never fight over the session.
- **Interrupt** (button + Esc) uses the control request; **Kill** (the old Stop) stays for a hung process.
- A settings change that the CLI only reads at start (account, folder, tier/permission mode, extra dirs, effort, model
  if `set_model` is not accepted) ends the process after the current turn; the next message restarts it with `--resume`.
  A different account means a fresh session (its transcript lives in the other account's folder), with a note.
- Lead missions and Claude reviews stay one-shot (unchanged).

### B. Per-chat Claude settings (`claude.prefs` event per root chat, latest wins)

| setting | choices | rule |
|---|---|---|
| model | default, sonnet, opus, haiku, or a full id | EDITH's `model` arg still applies to her own turn |
| effort | default, low, medium, high, xhigh, max | `--effort` |
| account | auto (the active one, with failover) or a named account | a pinned account at its limit says so, no switch |
| tier | restricted, tests, full | **capped by the chat's autonomy** (`policy.tier_for`): read-only refuses, full only in yolo |
| plan mode | on/off | `--permission-mode plan`: Claude reads and plans, edits nothing |
| folder | the Agent workspace or a folder under it | must exist; resolved path must stay under the workspace root; never a credentials/VCS folder (`workspace` rules) |
| extra dirs | folders under the workspace root | `--add-dir`, same rule |

### C. The panel (`claude-panel.tsx` + small parts)

- Header toolbar: model menu, effort menu, account menu (each account's 5-hour use from `/system/accounts`), tier menu
  (choices above the cap greyed with the reason), plan toggle, folder chip → folder picker. Cost and turns stay.
- Composer is never disabled by a running turn (only by a read-only chat). Enter sends (queues when busy); queued
  messages show as chips with remove and **Send now**. Esc interrupts.
- Slash commands: typing `/` lists the `slash_commands` from the last init (plus the panel's own: `/clear` = new
  session, `/model`, `/effort`, `/plan`, `/cost`, `/resume`). Panel commands act locally; the rest are sent to Claude.
- Images: paste or drop up to 4 images (≤ 5 MB each), sent as image content blocks.
- `/compact` shows the compaction in the transcript.

### D. Past sessions

- **Sessions** drawer: every `claude.session` of the chat with first prompt, date, turns, cost, account, folder.
- **Resume** makes it current (a `claude.current` event) and continues it; **Fork** resumes with `--fork-session` (a
  new id starting from that history). A session on another account can only be resumed by switching to that account.
- The transcript groups turns by session with a divider; the current session is marked.

### E. API (`router.py`, under `/agent/sessions/{id}/claude`)

`GET ""` (+ prefs, allowed tiers, queue, sessions summary, slash commands), `PUT /prefs`, `POST /say {prompt, images?,
now?}`, `DELETE /queue/{qid}`, `POST /interrupt`, `POST /stop` (kill), `GET /sessions`,
`POST /sessions/{session_id}/resume {fork}`, `GET /folders?path=` (folders under the workspace root, for the picker).

## Out of scope

- Per-call permission prompts (the CLI's "ask before each edit"): runs keep `--permission-prompts none`. A later step
  could answer `can_use_tool` control requests from the panel.
- Managing MCP servers, plugins, hooks, `/login` (Settings → Claude accounts has it), terminal rendering, vim mode.
- Lead missions and reviews.

## How it is checked

- Tests (only where AGENTS.md asks): the tier cap and plan mode (safety), the folder confinement (safety), and the live
  process with a stream-json fake `claude`: queue order, interrupt then continue, a settings change restarts with
  `--resume`.
- Live on the server after deploy: two messages while busy, Send now, Esc, switch model and account, resume and fork an
  old session, `/compact`, a pasted screenshot.

## As built (23 Nov)

Backend: `features/claude/live.py` (new: the live process, interrupt, idle close, the owner's queue), `engine.py`
(prefs/`chat_tier`/`allowed_tiers`/`chat_account`, `check_folder`, `sessions`/`resume_session`, `new_session(account=,
fork_from=)`, `_live_turn`, `stop` = interrupt, new `kill`), `policy.build_argv` (stream input, `--effort`, plan mode as
the one `--permission-mode`, `--add-dir`, `--resume X --fork-session --session-id Y`), `router.py` (routes as planned,
plus `POST /kill`), `tools.py` (claude_ask uses the chat's tier). Frontend: `claude-panel.tsx` (composer, queue chips,
transcript grouped by session, local slash commands), new `claude-controls.tsx` (chips, model/folder/sessions
popovers), `lib/claude.ts`, `lib/live-store.ts` (a `queue` phase; before this an unknown phase was read as "end").

Differences from the plan:
- The queue only holds the owner's panel messages; EDITH's `claude_ask` still waits on the chat lock (the same order,
  but she does not appear as a chip).
- Model and effort changes restart the process with `--resume` (no `set_model` control request).
- A live process reports `total_cost_usd` as a running total (checked: 0.0017 then 0.0033 for two turns), so a turn's
  cost is the difference; `--max-budget-usd` counts the whole process, so the process is closed once its total passes
  half the per-call budget and the next turn resumes in a fresh one.
- A chat pinned to an account that hits its limit records the limit and stays (no failover), as planned.

Checked:
- `tests/features/claude`: 10 passed. New/rewritten: one live process for turns in order with per-turn cost and a
  model change restarting with `--resume`; interrupt keeps the session, kill ends the process group; the tier cap,
  plan mode and folder confinement (safety).
- Full backend suite: 829 passed; the 7 errors are `test_browser_tabs.py` (Playwright chromium-1248 missing on the PC).
- Real Claude Code 2.1.330 on the PC (haiku, a scratch folder, through `engine.run`): two turns on one process (the
  second remembered PELICAN), an interrupt mid-story recorded `stopped`, the next message answered, an effort change
  restarted the process on the same session (still PELICAN); costs per turn 0.0003–0.003.
- Frontend: `tsc` and eslint clean.

Open: the panel itself not yet seen in a browser; the server runs Claude Code 2.1.325 (stream-json input and interrupt
to be confirmed there after deploy); per-call permission prompts remain out of scope.
