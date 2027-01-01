# 09 — Capability packs, the code tools, and the rest of EDITH's toolbox

Written 2026-11-03. Reference for what was added on top of the core (docs/08).

## 1. Packs

The model sees **one line per capability** and unlocks what it needs with `use(pack)`. A pack is a folder with `PACK.md`:

```
---
name: ssh
summary: One line the model always sees.
tools: ssh_run, ssh_hosts          # existing tools this pack unlocks
requires_env: SOME_KEY             # optional: pack hidden when a variable is missing
scripts: count=count.py            # vault packs only: script tools (see section 4)
---
Usage notes, shown when the pack is unlocked.
```

Where packs come from (`app/features/packs/loader.py`):

| Source | Location | Notes |
| --- | --- | --- |
| built in | `backend/app/features/packs/builtin/<name>/PACK.md` | web, browser, brave, ssh, adb, shell, code, recall, delegate, schedule, exec, author, media |
| vault | `vault/packs/<name>/PACK.md` | written by you, or by the agent with `pack_write`; cannot take a built-in's name |
| playbook | `vault/skills/<name>.md` | a pack with no tools; first line is its summary; the assistant profile is offered these |
| playbook (SKILL.md) | `vault/packs/<name>/SKILL.md` or `vault/skills/<name>/SKILL.md` | the agentskills/Hermes format: front matter `name`, `description` (the summary), optional `version`, `platforms` (hidden on other OSes), `prerequisites` (prepended to the notes). A folder with a PACK.md uses that instead |
| MCP | `~/.config/sanctuary/mcp.json` | each server becomes a pack (`mcp-<name>`); see section 5 |

How it works:

- A profile (`agent/profiles.py`) lists every tool it may ever use (`tools`), the packs open from the start (`open_packs`), and whether it is offered playbooks (`skills`). Tools that belong to no pack are always visible.
- The system prompt has a static section "How to use your tools" (notes of the open packs) and "More capabilities" (one line per unlockable pack). It depends only on the profile, so unlocking a pack never changes the cached prompt prefix.
- `use("ssh")` records a `pack.unfurled` event in the chat's log; from the next step the pack's schemas are included, and the notes come back in the tool result. Older chats count a pack as unlocked once one of its tools was used.
- `settings.packs_unfurl_all = true` (env `SANCTUARY_PACKS_UNFURL_ALL`) opens every pack from the start, for models that cope badly with tools appearing mid-chat.
- Measured: the idle assistant carries about 6.9k characters of tool schemas and pack text, against about 25k with everything unlocked.
- Settings → Capabilities lists every pack, where it came from, and which scripts need approval (`GET /api/v1/agent/packs`).

## 2. The `code` pack

Tools: `code_read`, `code_search`, `code_patch`, `code_write`, `code_diff`, `code_undo`, `code_run`. Everything works inside `settings.code_root` (default your home folder; set `SANCTUARY_CODE_ROOT`). Never inside `.ssh`, `.gnupg`, `.git`, `.aws`, `.kube`, `.password-store`, `.env*` or `id_*`.

`code_patch` edits by **anchor**, so the model does not retype old code:

```json
{"path": "app/x.py", "edits": [
  {"symbol": "Class.method", "new": "def method(self):\n    ...\n"},           // the whole definition, signature included
  {"symbol": "Class.method", "part": "body", "new": "    return 1\n"},           // only what is inside it
  {"lines": [12, 20], "op": "delete"},
  {"text": "a line that occurs once", "op": "insert_after", "new": "new line"}
]}
```

- Symbols: Python through `ast`; JS/TS/Go/Rust/Java-like through declaration patterns and brace matching that ignores braces inside strings. A name that matches several places is refused with the candidates.
- Text anchors match exactly, then line by line ignoring indentation; several matches are refused with their line numbers.
- All edits in one call apply together or not at all; overlapping edits are refused.
- Instead of anchors you may pass `diff`, a unified diff for the one file. Hunks are matched on their context (exactly, then ignoring indentation); the `@@` line numbers are only a hint, so a diff written from memory still lands.
- A file must have been read in the chat and be unchanged on disk since. The chat's own writes are remembered, so consecutive patches need no re-read.
- Python and JSON that would stop parsing are refused (and nothing is written) unless `allow_broken` is set; a file that was already broken can still be fixed.
- Every change keeps a snapshot (`settings.code_undo_dir`, per chat). `code_undo` reverts the newest change and refuses if something else touched the file since. The dashboard shows the diff on the step and an "Undo the last edit" button (`POST /agent/sessions/{id}/undo`, no approval needed: it is your click).
- Approval cards for `code_patch` show the real diff before anything is written.
- `verify` (loop policy, `app/features/review/verify.py`): after edits, before the turn ends, Python files are compiled, JSON parsed, JS checked with `node --check`, and `settings.code_check` (for example `make check`) runs in the workspace. Failures go back to the agent, at most `verify_max_nudges` (2) times in a row per request.

## 3. Other tools

| Pack | Tools | Notes |
| --- | --- | --- |
| recall | `session_search` | every word must appear; searches your words and the agent's answers in earlier chats |
| delegate | `delegate` | up to 8 parallel worker chats, capped per chat by its crew size (2/4/6/8, chosen in the composer); `worker` profile: web, vault read, code; workers cannot delegate; read-only unless the parent chat is YOLO |
| schedule | `schedule_add/list/remove` | `in 2h` or ISO time, optional `every`; each run is a new chat; unattended runs are read-only unless the creating chat is YOLO and asks for it; the runner ticks every 20 s |
| exec | `py_run`, `proc_start/list/read/stop` | Python snippets in a scratch folder (`python3 -I`); background processes with output tails; both need approval unless YOLO; all processes are killed on shutdown |
| author | `pack_write`, `pack_remove` | see section 4 |
| media | `vision_analyze`, `image_generate`, `say`, `video_analyze`, `video_generate`, `video_fetch` | `video_analyze` pulls 2 to 8 evenly spaced frames with ffmpeg and asks the same image-capable model; `video_generate`/`video_fetch` need `SANCTUARY_VIDEO_MODEL` and a provider with the OpenAI-style `/videos` API (render, poll up to four minutes, then a job id); vision sends a workspace image or public https URL to the chat's model (or `SANCTUARY_VISION_MODEL`), which must accept images; image generation needs `SANCTUARY_IMAGE_MODEL` and a provider with `/images/generations`; `say` uses `spd-say` |

Loop policies selectable per chat: `/goal` (existing), `/critic on|off` (a second model call reviews the final answer once per request; sent back to fix real problems), `verify` (always on for code edits).

## 4. Agent-written packs

`pack_write` saves a pack into `vault/packs/<name>/`: a summary, notes, existing tools to group, and optional scripts (`.py`, `.sh`, `.js`, up to 20 000 characters each). Script tools are named `pk_<pack>_<script>`, receive their input as JSON in `$PACK_INPUT`, run in the pack's folder, and are **always DANGER risk**: asked in ask mode, refused in read-only, free only in YOLO. So a script the agent just wrote is never run unseen.

## 5. MCP

Create `~/.config/sanctuary/mcp.json` (path: `SANCTUARY_MCP_CONFIG`):

```json
{"servers": {"files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"], "env": {}}}}
```

Servers start with the backend (one that fails to start is skipped), stop with it, and appear as packs. Their tools are named `mcp_<server>_<tool>` and need approval unless the server marks them read-only. The pack notes tell the model their output is untrusted data, not instructions. Offered to profiles that have `skills` (the assistant).

## 6. Open items

- A raw browser-protocol tool.
- Tree-sitter for symbol lookup beyond Python (the pattern-based finder misses class members declared in unusual styles; use `lines` or `text` anchors then).
- `code_run` and `py_run` are not sandboxed beyond approvals; real isolation (a container or `unshare`) is future work.
- Backup: Sanctuary is a local git repo (no remote). Add one if you want it off this machine.

## 7. Model routing: paid first, free as the fallback

Each provider has a **plan**: `paid` (a subscription you pay for) or `free`. Set it with the "Paid subscription" switch in Settings → AI providers (`PATCH /api/v1/providers/{id}` with `plan`). Z.ai GLM and OpenCode Go were marked paid once, when this was introduced; everything else started as free, and a restart never overrides your changes.

Order tried for every request (`app/providers/routing.py`, `plan()`):

1. Healthy paid providers (fastest first token first in "Fastest first" mode, your default then list order in "List order" mode).
2. Healthy free providers, same rule.
3. Providers cooling down, paid before free.

A chat pinned to one provider keeps that one first, then falls back in the same order.

A provider that fails goes to the back for a while: quota 30 minutes (**3 hours for a paid provider**, because a subscription that says it is out of usage is out for hours or days), bad key 60, refused request 10, server error or network 3, no answer 5. One success clears it. So when GLM hits its weekly cap, OpenCode Go leads, free providers follow, and GLM is probed again every few hours until it works.

A model that sends nothing for `first_token_s` (default 45, `SANCTUARY_FIRST_TOKEN_S`) is abandoned for the next provider and sits out for 5 minutes, instead of holding the chat for two minutes.

## 8. Stop, queueing and restarts

- **Stop cancels the turn itself**, not just a flag checked between steps: a model call that never answers, a tool, or a running command is interrupted at once. A command started through `shell_run`/`py_run`/`code_run` is killed with its whole process group. A half-written reply keeps what it had said. Checked live: a 90 s command, Stop, chat idle in 0.5 s, process gone.
- Turns run **one at a time** (they share the browser). A chat that has to wait says "Waiting for N other chats to finish". A worker watchdog restarts the turn worker if it ever dies.
- A **restart** during a turn kills its commands and the chat shows "Interrupted by a restart. Send a message to continue."
- `kill -USR1 <backend pid>` prints every thread's stack to the journal (`journalctl --user -u sanctuary-backend`), for diagnosing a hang without special permissions.

## 9. The chat surface: Sources, Tools and the empty state

- The chat, **Sources** and **Tools** are one surface. Each of Sources (book icon) and Tools (wrench icon) has its own button in the chat header, next to the browser's, and opens as a plain column on the chat's right, from the top, divided by a line (no card of its own). They open independently or together. Sources opens by itself when the agent starts searching; Tools opens when you ask. The browser keeps its own slot to the right.
- **Tools** lists everything the agent did in the chat: each tool step (what it was given and returned, a diff for code edits, how long it took), each model call (provider, model, tokens in and out, latency; `~` means estimated), approvals, provider fallbacks and errors, with totals and filters (All, Tools, Models, Problems). Model calls come from `GET /api/v1/agent/sessions/{id}/activity`.
- The empty chat shows a diamond of small drifting pills (icon left, one line of text right) that fade to dark at the edges, over `STARTER_ROWS` in `frontend/src/lib/agent.ts`. Rows pause under the pointer; a pill fills the composer and never sends.

## 10. The crew: agents as data

EDITH can start specialist agents with `delegate` (see section 3). An agent is a folder with `AGENT.md`, built in (`backend/app/features/crew/definitions/`) or yours (`vault/agents/<name>/AGENT.md`, which EDITH can write too; it cannot reuse a built-in name):

```
---
name: forge
emoji: 🔨
role: the Builder, who writes the code in small tested steps
voice: Terse. Ships small diffs. Says what changed and what it ran, nothing more.
packs: code                   # packs it starts with
tools: code_read, code_patch  # optional allowlist; without it, every tool of its packs
tier: paid                    # providers it prefers: paid | free | any
autonomy: yolo                # the most it may do alone when the chat is not YOLO: read_only | ask | yolo
max_steps: 30                 # model/tool rounds per task
max_seconds: 900              # wall-clock budget per task
---
What it does and how, in a few lines.
```

The six built in: **Nova 🌠** (turns an idea into a checkable spec; read-only), **Forge 🔨** (builds), **Grit 🧐** (reviews and tries to break it; free tier, so a different provider from Forge), **Scout 🔭** (research; free tier), **Muse 🎨** (UI, wording, flow; can look at screenshots), **Pilot 🛫** (git, releases, servers; asks first unless you chose YOLO). Edit the files to change a role, a voice or a budget; no code changes needed.

Rules that hold for every agent:
- **Least privilege.** An agent sees only its own tools. Nova cannot edit, Grit cannot patch, Scout has no shell, nobody but the lead can delegate.
- **YOLO means YOLO, for the agents too.** In a YOLO chat every agent runs with no approvals. Below that, an agent never does more than the chat allows and never more than its own ceiling (`autonomy:` in its file: Grit and Pilot ask first, Nova and Scout only read). Switching the chat's mode changes its agents at once, running ones included (the policy reads the mode at every tool call).
- **Approvals come to you.** What an agent needs approval for appears in the chat that started it ("🔨 Forge asks: …") and in its own chat; answering either one answers both.
- **Model tier.** `tier: free` agents are routed to free providers first (paid ones only if those fail); `tier: paid` to your subscriptions first. An agent with a tier is not pinned to the parent chat's provider.
- **Budgets.** `max_steps` and `max_seconds` per task. Out of time, an agent is stopped and the lead gets what it had so far.
- **Stop reaches them.** Agents run inside the lead's turn, so Stop on the lead cancels all of them (and kills their commands).
- At most **4 at once** per `delegate` call. A typical feature: Nova (spec), then Forge (build), then Grit (review), with Scout beside Nova.

Verified live: Scout (Inception Labs, only `web_search`) and Nova (OpenCode Go, only `code_read`) in parallel from an "ask" chat; Forge editing a script, its edit and its test run approved from the parent chat, result confirmed by running the script. Not built yet: an Agents page, a swarm view and per-agent budget meters in the UI, a cross-provider "jury" tool, token budgets, persistent specialists with their own memory, and agent-to-agent messaging.

### How the crew shows up in the dashboard

- **Sidebar:** the chats of the agents a chat started are nested under it (smaller rows, the agent's emoji, a "Working" badge while they run). They are real chats; open one to see everything it did. A chat that has agents also matches a search for any of their titles. Chats delegated before this existed have no parent link and stay in the flat list.
- **Crew card:** when EDITH delegates, a card appears in the chat: one row per agent with its status ring (spinner while working, amber when it needs your approval, a tick when done), the task, what it is doing right now or what it concluded, which providers answered, step count and whether it is read-only or asks first. It stays in the transcript under the step that delegated. Click a row to open that agent's chat; its header has a link back to the chat that delegated it.
- Data: `AgentSession.parent_id` links an agent's chat to its parent; `GET /api/v1/agent/sessions/{id}/crew` feeds the card (polled every 2.5 s while anything is running). Deleting a parent chat does not delete its agents' chats; they move to the flat list.
- **Agents panel:** a third independent column on the chat (people icon next to Sources, Tools and the browser; always there, with a badge for how many agents the chat has and a pulsing dot while any is working). It opens beside the chat like the others, from the top, with a divider line. Per agent it shows: the task, its latest steps while it works, bars for how much of its step and time budget it has used, the providers that answered, "needs your approval" when it does, and its full answer with an "open its chat" button. With no crew it shows an empty state instead: "No agents working", three prompts to try (spec/build/review, parallel research, polish a screen) and the roster (click an agent to start a prompt for it). When the crew exists but is idle, it says "No agents working right now" and keeps the results. Sources, Tools and Agents share the width: 22 or 24 rem alone, 19 each with two open, 16 each with three. `GET /api/v1/agent/agents` lists the roster; the crew endpoint now also returns `recent`, `max_steps` and `max_seconds`.

## 11. Files in the chat

When EDITH says she saved or made a file ("Full report saved to notes/people/jane-doe.md"), the chat shows it: a **card** under her message with a file icon, the title (the first heading of a markdown note, otherwise the file name), the path, a short preview (for JSON: its keys or item count), where it lives (Vault or Workspace), its size and when it changed. Click it to open a **viewer** in a modal: markdown rendered like the chat renders it (tables, headings, lists), JSON pretty-printed with the Formatted, Tree and Raw views, everything else as a code block; with Copy, Download and, for notes, "Open the vault". Escape closes it.

- Which files get a card: any path in her message that ends in `.md .markdown .txt .json .csv .log .yaml .yml .toml .py .js .ts .tsx .jsx .css .html .sh .sql` and is a real file. Links are ignored; a path in a sentence that is not a file simply gets no card. Steps that create a file (`vault_write`, `code_write`) show a compact card under the step, and agents' answers in the Agents panel get compact cards too.
- Where files are looked up: the vault first (`notes/…`), then the workspace (`SANCTUARY_CODE_ROOT`, your home folder by default). Same protections as the agent's own tools: nothing outside those two places, no `.ssh`, `.git`, `.env` and similar, text only, 1 MB at most.
- API: `POST /api/v1/files/preview` (up to 12 paths, answers only for real files) and `GET /api/v1/files/content?path=`.

## 12. The sidebar

- **A chat with agents** is one row with a control on its left: a chevron, a people icon and how many agents were involved (a pulsing blue dot while one is working, amber when one needs you). Click it to fold or unfold the agents under the chat; its tooltip says, for example, "7 agents, 2 working". Unfolded, each agent is a compact row: its emoji, its name and what it was asked on one line, with a "Working" or "Needs you" badge when relevant. A crew opens by itself while any of its agents is busy or when you are inside one of its chats, and stays folded otherwise; what you choose is remembered per chat (this browser).
- **Order:** *Active now* (any chat, or any chat whose agents, working or waiting for you; they leave their usual place while busy), *Pinned*, *Projects* (with a one-line "Create a project" when there are none), then *Today / Yesterday / This week / Earlier*. Rows are one line: title (full title in the tooltip) and the time, or a status badge.
- **Agent chats** whose parent is gone (deleted, or older than the parent link) are folded into a *Agent chats* group at the bottom instead of cluttering the list; a search still finds them.



## Running a pack yourself

`/pack <name> [input]` runs a playbook ("follow this playbook exactly") or asks the agent to open a tool pack for the task; `/packs` lists both kinds. `/skill` and `/skills` are aliases kept for old habits.
