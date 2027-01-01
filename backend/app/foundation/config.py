from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="SANCTUARY_")

    database_url: str = "postgresql+psycopg://sanctuary:sanctuary@127.0.0.1:5433/sanctuary"
    # The origins a dashboard page may connect from (also checked on the live sockets: a page here can drive a signed-in browser).
    # Add any other address you serve the dashboard from (a reverse proxy, a VPN name); without it the live browser view is refused there.
    cors_origins: list[str] = ["http://localhost:3100", "http://127.0.0.1:3100"]
    # Optional bearer token. When set, every /api/v1 route except /health requires it.
    api_token: str | None = None

    # The phone app's backend (app/features/mobile, docs/55). The public URL a pairing QR points at: keep it private (a
    # tailnet name, a VPN address), never a new exposed port. The pepper (optional) keys device-token and pairing-code
    # hashes; unset, it is generated once into backend/.mobile-pepper (0600, gitignored).
    mobile_public_url: str = ""
    mobile_token_pepper: str | None = None
    # Push to paired iPhones through Apple (app/features/mobile/push.py): an APNs auth key (.p8) in a file outside the
    # repo, read only. Unset key file: no pushes, and nothing else changes. The topic is the app's bundle id.
    apns_key_file: str | None = None
    apns_key_id: str | None = None
    apns_team_id: str | None = None
    apns_topic: str = ""
    # docs/53 Phase 9: every model call stays on this machine or its network. A provider whose address is not local
    # (localhost, 127.x, a private 10./172.16-31./192.168. address, *.local) is refused, so Auto falls over to a local one.
    local_only: bool = False

    # The agent's own browser: a real, non-headless Chromium on a virtual display inside Docker (kernel-images'
    # chromium-headful, app/features/browser/container.py). Nothing appears on the owner's desktop.
    browser_cdp_url: str = "http://127.0.0.1:9230"
    agent_browser_image: str = "onkernel/chromium-headful:4a3c65d"  # pinned; bump deliberately
    agent_browser_dir: str = "./.agent-browser"  # the container's profile (sign-ins) lives here on the host
    agent_browser_api_port: int = 9231
    agent_browser_tz: str = "UTC"
    # False when something else runs the browser (for example a compose service on a server).
    # The backend then only attaches to browser_cdp_url and never calls docker.
    agent_browser_managed: bool = True

    # Plain-markdown knowledge the agent reads and writes: CHARTER.md, notes, skills/. Back it up; it is the agent's long-term self.
    agent_name: str = "EDITH"  # the name the agent goes by
    # An Auto chat that has used the browser asks the provider serving this model first (failover kept; "" = off). docs/37
    browser_model: str = "glm-5.3"
    owner_timezone: str = "UTC"  # where the owner lives: a scheduled job's active hours are in this zone
    node_bin: str = ""  # optional: the node executable, when it is not on PATH or in ~/.nvm
    vault_dir: str = str(Path(__file__).resolve().parents[3] / "vault")
    goal_max_cycles: int = 12
    # Chats that run at the same time. Chats that use the browser still take turns (they share one), the rest run side by side.
    max_parallel_turns: int = 3
    browser_wait_s: int = 120  # how long a browser tool waits for another chat to finish with the browser
    # A model that sends nothing for this long is treated as down for now and the next provider is tried (reasoning models need a while).
    first_token_s: int = 45
    # Unlock every capability pack from the start (for models that cope badly with tools appearing mid-chat).
    packs_unfurl_all: bool = False
    # Files EDITH moves to and from remote machines (ssh_upload/ssh_download, adb_push/adb_pull). Kept outside the vault so binaries never
    # enter its git history or the backup, and it is the ONLY local place those tools may read or write.
    # The code tools (code_read, code_patch, ...) work inside this folder only, and never in secrets folders.
    # The owner can change it at runtime in Settings → Agent workspace (stored in the `meta` table).
    code_root: str = str(Path.home() / "Desktop")
    code_undo_dir: str = str(Path.home() / ".local" / "share" / "sanctuary" / "code-undo")
    # Optional command run in code_root after the agent edits code (for example `make check`); failures go back to the agent.
    code_check: str = ""
    verify_max_nudges: int = 2
    # The orchestra (docs/31): agent worktrees live OUTSIDE every repo, so hot reload never sees an agent's edits.
    orchestra_worktrees: str = str(Path.home() / ".local" / "share" / "sanctuary" / "worktrees")
    orchestra_max_running: int = (
        0  # EDITH agents at once across all missions; 0 = one per CPU core (cheap mode caps it at 2)
    )
    orchestra_min_free_mb: int = (
        2048  # RAM always left for the owner: no new agent starts below this (running ones go on)
    )
    # Reviews run on Claude Code with this model ("claude"), or on the crew reviewer's own model ("crew"). A Claude review
    # that cannot run (logged out, out of usage) falls back to the crew reviewer.
    orchestra_review_engine: str = "claude"
    orchestra_review_model: str = "sonnet"
    orchestra_agent_mb: int = 768  # the room a new agent needs above the floor (its builds, tests, installs)
    orchestra_max_tasks: int = 40  # per mission, lifetime (protects against runaway spawning)
    orchestra_task_minutes: int = 60  # the default budget of one attempt
    orchestra_task_minutes_max: int = 240  # what a task spec may ask for
    orchestra_task_tokens_max: int = 4_000_000
    orchestra_goal_cycles: int = 30
    orchestra_stall_s: int = 300  # no new message for this long marks a running attempt stalled
    # Lead reconciler (docs/33): re-wake a dormant lead when a mission is active with work left but nothing running, so a
    # mission resumes itself after the lead dies (a Claude usage limit, a crash) instead of freezing. 0 disables it.
    orchestra_reconcile_s: int = 150  # how often to check every active mission for a stuck-but-unfinished lead
    orchestra_reconcile_cooldown_s: int = 600  # min gap before re-waking a lead on an unchanged board (anti-thrash)
    orchestra_reconcile_max_retries: int = 3  # unchanged-board wakes before giving up until the board changes
    # When set, the mission lead runs on API billing (docs/33 §2.2): no 5-hour subscription cap on an overnight mission.
    orchestra_lead_api_key: str = ""
    # Warm worktrees (docs/34 §2.1): hardlink-clone these gitignored dependency dirs from the base checkout into every new
    # worktree so a builder starts warm instead of re-installing. Empty disables it; depth bounds the search for them.
    orchestra_warm_dir_names: str = "node_modules,.venv"
    orchestra_warm_depth: int = 5
    # Self-growing skills (docs/35): after a successful multi-step browser task, keep the steps as a vault skill, and
    # surface a matching skill when the owner asks again. skills_enabled is the master switch.
    skills_enabled: bool = True
    skills_min_steps: int = 4  # browser steps a turn needs before it is worth keeping as a skill
    orchestra_mode: str = (
        "coding-edith"  # the mode (slug) every mission's lead chat, and so its crew, works in; default mode if missing
    )
    # Claude Code as a sub-agent (features/claude, docs/30): EDITH can hand it one task and continue the same session.
    # claude_tier is the owner's default permission tier (restricted | tests | full; full only takes effect in yolo).
    claude_bin: str = str(Path.home() / ".local" / "bin" / "claude")
    claude_model: str = ""  # empty = Claude Code's own default
    claude_timeout_s: int = 900
    claude_max_budget_usd: float = 2.0  # per call; 0 = no cap
    claude_tier: str = "restricted"
    claude_allowed_bash: list[str] = [
        "Bash(pytest:*)",
        "Bash(uv run pytest:*)",
        "Bash(npm test:*)",
        "Bash(npm run lint:*)",
        "Bash(git diff:*)",
        "Bash(git status:*)",
    ]
    claude_live_tick_s: float = 0.1  # coalesce text deltas before publishing
    claude_event_text_cap: int = 4000  # per stored event (tool input/result/text)
    # Optional overrides for the media tools. Empty vision_model = the chat's own model (it must accept images); image_model must be set to enable image_generate.
    vision_model: str = ""
    image_model: str = ""
    video_model: str = ""  # enables video_generate; the provider must offer the OpenAI-style /videos API
    mcp_config: str = str(Path.home() / ".config" / "sanctuary" / "mcp.json")
    transfers_dir: str = str(Path.home() / ".local" / "share" / "sanctuary" / "transfers")
    # EDITH's own SSH identity and known hosts (never your personal ~/.ssh keys).
    ssh_dir: str = str(Path.home() / ".local" / "share" / "sanctuary" / "ssh")

    # Encrypts provider API keys at rest. Generated into ./.secret.key on first use when unset.
    secret_key: str | None = None

    # WhatsApp (app/features/channels, docs/55) through Evolution API, pinned v2.3.8 (never latest, never 2.4.x: that
    # line needs licence activation). The key is Evolution's AUTHENTICATION_API_KEY. The webhook base is this backend's
    # own URL as Evolution can reach it.
    evolution_url: str = "http://127.0.0.1:8085"
    evolution_api_key: str = ""
    evolution_webhook_base: str = "http://127.0.0.1:4000"

    # Fallback provider, seeded once when none exist (any OpenAI-compatible endpoint; defaults to Z.ai GLM).
    agent_base_url: str = "https://api.z.ai/api/coding/paas/v4"
    agent_model: str = "glm-5.3"
    agent_api_key: str | None = Field(
        default=None, validation_alias=AliasChoices("SANCTUARY_AGENT_API_KEY", "GLM_API_KEY")
    )
    agent_max_steps: int = 100
    # One model call may take at most this long. A provider that stops answering must not leave a chat 'running' forever.
    model_call_timeout: int = 120
    # Code reads since the last successful change before read-only code tools are refused for the rest of the turn
    # (0 disables). This is a fuse, not a reading ration: keep it high enough that a normal review never touches it.
    # Receipt re-fetches (tool_result) never count, and any successful mutation (patch, write, note, test) resets it.
    agent_look_limit: int = 40
    # /quick: one task, a strict do-exactly-this prompt, this many tool rounds at most, and no critic/title model call.
    quick_max_steps: int = 6
    # Summarise older turns when a prompt passes this share of the model's window (the window is a default, not per model).
    model_window_tokens: int = 128000
    compress_at: float = 0.6
    # A hard agent-context budget. The compression threshold is the smaller of the model share above and this number.
    # 0 disables the extra cap and lets the model's own window decide. The old 32k cap was amnesia for 200k models; 64k
    # still made a coding task re-fetch its own reads (chat 16). With prompt caching, re-sent context is cheap.
    agent_context_tokens: int = 128000
    # Memory budgets in characters (Hermes-style): small on purpose, so memory stays a few facts that matter in every
    # chat. When one fills up, EDITH has to consolidate instead of piling on. Task know-how goes in vault skills.
    memory_owner_chars: int = 1500
    memory_environment_chars: int = 2500
    # Optional cheaper model for compaction summaries. Empty = the chat's own provider/model.
    summary_provider_id: int = 0
    summary_model: str = ""
    # How many complete rounds stay verbatim after a summary. One is enough for the next action; older rounds are summed.
    compress_keep_rounds: int = 1
    # Token ceilings, 0 = none. They warn at 80%; guardrail_blocks makes a reached ceiling end the run with a handoff.
    # Blocking is the default: a run past its ceiling burns money without finishing the task.
    chat_token_ceiling: int = 0
    daily_token_ceiling: int = 0
    guardrail_blocks: bool = True
    cheap_mode: bool = False  # half the steps, free providers first, at most two crew members at once
    # Loop guards (docs/14): a receipt may be fetched again this many times per turn, one file path read this many
    # times, before the model is told to stop; a single kept tool result is capped at this many characters.
    # A total cap on receipts stops the "read a result, then read the result that returned it" chain, where every
    # call id is new and the per-id cap never fires.
    reread_fetch_max: int = 2
    reread_fetch_total: int = 12
    reread_path_max: int = 5
    round_cap_chars: int = 32000
    # docs/42: browser steps in a row that bring nothing new (no new page-text line, no new item, no action). At the first
    # number she is told to answer; at the second, the browser's read tools are refused for the turn (acting tools stay).
    browser_look_note: int = 12
    browser_look_limit: int = 20
    browser_reopen_note: int = 4  # opens of one page (sorting and tracking ignored) in a turn before she is told so
    # Learning (docs/self_healing_learning.md): only incidents trigger a review, and a lesson must earn its place.
    learn_enabled: bool = True
    learn_review_idle_s: int = 600  # your follow-up corrections are part of the incident
    learn_reviews_per_day: int = 20
    learn_max_tokens_per_review: int = 8000
    learn_holdback: int = 5  # a review-made rule on trial is withheld on 1 in 5 matching occasions
    learn_rule_chars: int = 280
    learn_playbook_chars: int = 3000
    learn_standing_chars: int = 1200  # all always-on owner rules together
    learn_per_turn: int = 3
    learn_replay_share: float = (
        0.05  # a trigger may fire on at most this share of stored turns unless the owner taught it
    )
    learn_trial_days: int = 30

    # Web search and page reading for the agent (app/web). It works with no keys at all (DuckDuckGo + Mojeek + Wikipedia);
    # each key or URL below just adds another engine whose results are merged in.
    brave_search_api_key: str = ""  # https://brave.com/search/api/ (free tier)
    tavily_api_key: str = ""  # https://tavily.com (free tier)
    searxng_url: str = ""  # your own SearXNG, e.g. http://127.0.0.1:8888 (needs the json format enabled)
    web_render: bool = (
        True  # when a page needs JavaScript or blocks plain requests, render it in a private headless browser here
    )
    web_fallback_reader: bool = (
        True  # last resort: ask r.jina.ai for a readable copy. It sees the URL (never your cookies).
    )
    web_fallback_archive: bool = True  # last resort: the Wayback Machine's copy



settings = Settings()
