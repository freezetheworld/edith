# EDITH

A personal AI agent you run on your own machines. EDITH keeps one memory for years, works in her own browser, runs
commands and code, schedules work for herself, and grows through plugins that can be switched off without a trace.

This is the community edition of the project that is also called Sanctuary inside the code (package names, settings
prefix `SANCTUARY_`, database name).

- **Backend:** FastAPI, SQLModel and Postgres 17. Port 4000.
- **Frontend:** Next.js 16, React 19, Tailwind 4 and base-ui. Port 3100; `/api/v1/*` is proxied to the backend.
- **Agent browser:** a real, non-headless Chromium in Docker (`onkernel/chromium-headful`), driven over CDP. Nothing
  opens on your desktop; you watch it and take control in the dashboard.

## Quick start

You need Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 20+, and Docker.

```bash
make setup   # install dependencies, create backend/.env from .env.example
make db      # start Postgres on 127.0.0.1:5433
make dev     # backend on :4000 and frontend on :3100; Ctrl-C stops both
make help    # every other command
```

Open http://localhost:3100, go to **Settings → AI providers**, and add a provider (about 50 presets: OpenAI, Anthropic,
Gemini, Groq, OpenRouter, DeepSeek, Z.ai GLM, Ollama and any OpenAI-compatible endpoint). Keys are encrypted at rest.
API docs are at http://localhost:4000/docs.

Every setting lives in `backend/app/foundation/config.py` and can be set in `backend/.env` with the `SANCTUARY_` prefix;
`backend/.env.example` lists them all at their defaults.

**Expose it carefully.** The dashboard can drive a signed-in browser and run commands on your machine. Keep it on
localhost or a private network, and set `SANCTUARY_API_TOKEN` if anything else can reach it.

## How it works

The short version: a small core, and everything else is a plugin.

- **The core** (`backend/app/core/`) takes an input, asks a model, runs the tools it calls and repeats until a plain
  answer. It talks to the outside through three ports (Model, Store, Tools) and imports no database, HTTP client or
  browser.
- **One event bus** instead of named hooks. Subscribers run in three phases, `policy`, `rewrite` and `observe`, and can
  answer `Deny`, `Continue` or `Stop`. A policy subscriber that fails denies (fail closed).
- **The log is the only state.** Every turn is an append-only list of events; the chat, goals, titles and usage are
  folds over it. Whatever the model saw can be rebuilt.
- **Plugins own what they register.** Each plugin's setup gets a `Scope`; unloading runs its disposers newest first,
  so listeners, tools, prompt sections and panels all leave with it. The idea comes from Cordis, the framework behind
  the DeepSeek agent harness (`docs/13-adoption-design.md`).
- **One manifest per feature.** A `FEATURE.toml` in the feature's folder declares the plugin, its modules, routes,
  panels, what it needs and its mount order. The app discovers every manifest on start.

Design notes: `docs/08-core-and-edges.md`, `docs/25-architecture-cleanup.md`, and the index in `docs/README.md`.

```text
backend/app/
├── main.py, wiring.py   the app, and every manifest plugin mounted on one kernel
├── FEATURE.toml         the core plugins (projector, context)
├── core/                loop, event bus and plugin kernel; knows nothing about the rest
├── agent/               runner, tool registry, profiles, slash commands, system prompt
├── features/            one folder per feature: FEATURE.toml, tools, plugin, routes
├── providers/           AI providers: client, routing, pricing, data policy
├── api/                 routes for the agent, event stream, monitoring, files
└── foundation/          settings, database, models, security
backend/tests/           the same shape as app/
frontend/src/            the dashboard
notch/                   optional Linux desktop widget (chat and voice)
ops/                     MCP servers: talk to EDITH from Claude Code, or let it lead her crew
training/, benchmark/    evaluation harnesses
```

No folder holds more than 12 files; `tests/agent/test_layout.py` enforces it.

## What she can do

- **Browser:** her own Chromium with persistent sign-ins (`backend/.agent-browser/`). Page text is what is on screen,
  older pages shrink to receipts, and deletes are checked on the page before she may claim them.
- **Web research:** `web_search` merges several engines (optional Brave Search API, Tavily or your own SearXNG) and
  `web_fetch` reads pages, PDFs and feeds. Sources show in a panel with numbered citations.
- **Code and shell:** read, search, patch and run code in one workspace folder, with undo for every change. Every
  command streams into a Terminals panel, with obvious secrets masked.
- **Other machines:** SSH with her own key and strict host keys, and Android devices over adb.
- **Memory:** facts in Postgres, and a git-backed markdown vault (`vault/`) for notes, skills, packs and the charter.
  Every vault write is a commit.
- **Learning:** failures and corrections become lessons on trial; lessons that recur become packs; successful browser
  tasks become reusable skills.
- **Packs:** less common abilities stay out of the prompt until she calls `use(pack)`. She can write packs herself.
- **Crew and missions:** delegate to specialist agents, or run missions where a Claude Code lead plans tickets and the
  crew builds them in separate git worktrees.
- **Goals and schedules:** `/goal` keeps her working across turns; scheduled jobs run on their own.

## Safety

Each chat has a permission level: read only, ask first, or YOLO (no approvals). Even in YOLO:

- `self_edit_apply` (changing her own code) always asks you.
- A chat that read text trying to instruct her asks before any further action (`docs/10-prompt-injection.md`).
- Catastrophic commands (wiping disks, `rm -rf` of home or system folders, hypervisor access) are refused.
- Secret files (`.env`, keys, the browser profile) can't be read, and the files holding the safety gates can't be written.
- Her browser can't open this machine's own service ports.

These are guard rails, not a sandbox. Run her as a user, and on machines, you are comfortable letting an agent act on.

## Add a feature

```bash
make feature name=weather panel=1 router=1   # scaffold; scripts/new-feature.py weather --remove undoes it
```

This writes `backend/app/features/weather/` (manifest, tools, router), a pack, one test, and with `panel=1` a panel.
Write the tools, list them in a profile or mode, and run `make test`: the platform tests fail if a tool is unreachable,
a panel has no renderer or a router isn't mounted. See `AGENTS.md` for how changes are documented and tested.

## Tests

```bash
make test    # backend and frontend unit tests (needs `make db`)
make e2e     # drives the running app in a browser; start `make dev` first
make check   # lint, typecheck and tests
```

The backend tests create a throwaway database on the Postgres from `make db`. To use another server, set
`SANCTUARY_TEST_SERVER=user:password@host:port`.

## Credits

The web search pill, source cards and citation chips are the Web Search component from
[Rare UI](https://www.rareui.com) (`frontend/src/components/ui/web-search.tsx`).
