# 49 — EDITH logs Claude Code in, with several accounts (22 Nov)

## Problem

EDITH runs Claude Code (`claude_ask`, orchestra leads, Claude reviews) inside the backend: on the server that is the
`sanctuary-backend-1` container (HOME=/data). Logging that CLI in means a shell on the server, `docker exec`, and an
interactive `claude` in a TTY. When the login expires (`claude auth status` on the PC shows `loginExpiresAt`, about a
week out), or when the 5-hour limit is used up (`sanctuary-overnight-mission-limit`: missions freeze), the owner has no
way to fix it from the app. The owner has several Claude accounts and wants to switch between them.

Checked on the PC with Claude Code 2.1.330 and a scratch `CLAUDE_CONFIG_DIR`: `claude auth login --claudeai` works over
plain pipes. With `BROWSER=/bin/false` it prints `If the browser didn't open, visit: https://claude.ai/oauth/authorize?…`
and then `Paste code here if prompted >`, reading the code from stdin (an empty line gives "That doesn't look like the
full code. Copy all of it, including the # in the middle."). `claude auth status --json` reports `loggedIn`, `email`,
`subscriptionType`, `loginExpiresAt`, `configDirectory`.

## What changes

**Accounts = config folders** (`backend/app/features/claude/accounts.py`, new):

- `default` is the folder Claude Code already uses (`~/.claude`, or `$CLAUDE_CONFIG_DIR`); nothing about it changes,
  and its runs get no `CLAUDE_CONFIG_DIR` at all, exactly as today.
- Every other account is `~/.claude-accounts/<name>/` (The server: `/data/.claude-accounts`, on the persisted home
  volume), mode 0700. Names: lowercase letters, digits, dashes, 1–32.
- The active account is named in `~/.claude-accounts/active`; missing or removed → `default`.
- Credentials are never read by the backend; status comes only from `claude auth status --json`.

**Login flow:**

1. `start_login(name, email?)` creates the folder and runs `claude auth login --claudeai [--email]` in the background
   (stdin/stdout pipes, `BROWSER=/bin/false`, no DISPLAY), waits up to 30 s for the authorize link and returns it.
   One pending login per account; a new start replaces it; a pending login is killed after 15 min.
2. The owner opens the link on any device, signs in to the account they want, copies the code from the page.
3. `finish_login(name, code)` writes the code to the waiting process, waits up to 60 s, then checks
   `claude auth status`. Not logged in → an error with the CLI's last lines (the link removed) and "start a new login".

**Every Claude run uses the active account:** `policy.build_env(config_dir_env=…)` adds `CLAUDE_CONFIG_DIR` for a
non-default account; `engine` (EDITH's and the owner's Claude turns, leads) and `review` pass it.
A Claude session belongs to the account it was started on (its transcript lives in that folder), so the session record
gains `account`; when the active account differs from the session's, the next turn starts a fresh session with the
note "Claude account changed, started a fresh Claude session". `session_holder` looks in that account's `sessions/`.

**EDITH's tools** (`features/claude/tools.py`, in the assistant profile next to `claude_ask`):

| tool | risk | does |
|---|---|---|
| `claude_accounts` | read | every account: logged in, email, plan, expiry, which is active, a login pending |
| `claude_login` | act | start a login for an account (new or existing), return the link for the owner |
| `claude_login_code` | act | hand over the owner's code, report the account that is now logged in |
| `claude_account_use` | act | make an account active for new Claude sessions |
| `claude_account_remove` | danger | log out and delete an added account's folder (never `default`, never the active one) |

Her prompt section says: give the owner the link as is, ask for the code, never guess or reuse a code, and treat the
code as single-use.

## Out of scope

- A Settings UI for accounts (the tools are enough for now; the routes can follow).
- Automatic failover to another account when one hits its 5-hour limit (a later step; the data is here for it).
- The navbar "AI accounts" usage chip still reads only the PC's `~/.claude/.credentials.json`.
- Console (API-billing) logins work through the same flow (`console=true`) but are not the point.

## How it is checked

- One test with a fake `claude` (prints a link, reads a code, writes a status file): link returned, a wrong code gives
  the error and no login, the right code gives `logged_in`, the env of a run on a non-default account carries its
  `CLAUDE_CONFIG_DIR` and switching accounts starts a fresh session.
- Live: on the server, EDITH runs `claude_login` for a new account, the owner opens the link and pastes the code,
  `claude_accounts` shows it logged in, `claude_account_use` + `claude_ask` answers from that account.

## As built (22 Nov)

As planned above. Files: `features/claude/accounts.py` (new), `tools.py` (five tools + prompt lines), `engine.py`
(session `account`, fresh session on an account change, env + `sessions/` of the session's account), `review.py`
(active account), `policy.build_env(account_env=)`, `plugin.py` (pending logins killed on unload), `agent/profiles.py`.
Test: `tests/features/claude/test_accounts.py` with `fake_login.py`.

Checked:
- Backend suite: 836 passed (on a scratch Postgres; Docker is down on the PC).
- Real Claude Code 2.1.330 on the PC, scratch `CLAUDE_ACCOUNTS_DIR`: `start_login("test")` returned the
  `https://claude.ai/oauth/authorize?…` link, `claude_accounts` showed `default` logged in and `test` pending, a wrong
  code came back as "Couldn't log in: That code wasn't accepted…".

Open:
- Not deployed to the server yet; the live check (a real code, then `claude_ask` on that account) waits for the deploy.
- In ask mode, the `claude_login_code` approval card shows the code; it is single-use, so this is accepted.
- `claude_ask` does not yet say which account answered; failover between accounts on a usage limit is a later step.

## 22 Nov, part 2: failover, Settings page, usage per account (plan)

The three open items above, asked for by the owner ("lets do the not build yet items").

**Evidence for failover.** the server's `agentevent` holds Claude turns that ended `status=error` with
`error="You've hit your 5-hour limit · resets 6:40am (UTC)"` (ids 7246–7276, the 15 Nov mission freeze) and
`… resets 10:40pm (UTC)` (ids 3923–3926). One account at its limit stopped every Claude run until the reset.

**1. Failover on a usage limit** (`accounts.py`, `engine.py`, `review.py`):

- `accounts.limit_text(text)` recognises `hit your … limit` / `usage limit reached`; `note_limit(name, text)` records
  `{name: {until, text}}` in `~/.claude-accounts/limits.json`. `until` comes from `resets 6:40am (UTC)` (the next such
  time in that zone, a date such as `resets Nov 25, 3pm` too); unreadable → one hour.
- With failover on (`~/.claude-accounts/settings.json` `failover`, default **on**), the account then switches: the next
  logged-in account that is not limited, in name order after the current one. None left → stay, and the error says so.
- `engine._run_locked`: a turn that ends on a limit records the turn as it is, then, when another account was switched
  to, runs the same prompt once more on a fresh session there, with the note `Claude account work hit its 5-hour
  limit (resets 6:40am (UTC)); switched to personal and started a fresh Claude session`. At most one switch per call
  per account, so it cannot loop.
- `review.py`: a review that fails on a limit records it the same way (it already falls back to the crew reviewer).
- `claude_accounts` shows `limited until …`; a limit whose time has passed is dropped.

**2. Settings → Claude accounts** (`/settings/claude-accounts`, frontend; routes `features/claude/accounts_api.py`
under `/api/v1/claude/accounts`, mounted through the plugin's router):

- List: name, email, plan, login expiry, active badge, limited-until, pending login.
- Add account / Log in again: name (+ optional email) → shows the link (open + copy) and a code box → done.
- Use, Log out, Remove (confirm), and the failover switch.
- Routes: `GET ""`, `POST /{name}/login`, `POST /{name}/code`, `POST /{name}/use`, `POST /{name}/logout`,
  `DELETE /{name}`, `PUT /settings`. The code goes only in the POST body; it is not logged or stored.

**3. The usage chip per account** (`providers/accounts.py`): one "Claude" row per account that has a
`.credentials.json` in its folder, named `Claude · <name>` (just `Claude` when there is only `default`), marked
active. Same read-only rule as before: the token is never refreshed.

**Out of scope:** picking the account per chat; switching back automatically when a limit resets (the limited
account simply becomes eligible again); failover for API-key (console) logins.

**Checked by:** one more test (a fake `claude` turn that ends on the limit text → the retry runs on the second
account, the first is marked limited until the parsed reset), the existing suite, and the page in a headless
Playwright screenshot against the PC backend.

### As built (part 2)

As planned. Also: `accounts.env_for("default")` passes the backend's own `CLAUDE_CONFIG_DIR` through (the child env
drops it otherwise, so default runs would have used a different folder than the one listed); the account files
(`active`, `limits.json`, `settings.json`) are resolved from `ACCOUNTS_DIR` on every call. Settings page:
`frontend/src/app/(app)/settings/claude-accounts/`, nav entry "Claude accounts". Routes in
`features/claude/accounts_api.py`, mounted by `router.py` next to the chat routes.

Checked: `tests/features/claude` 9 passed (incl. the failover test); full suite 828 passed, 7 errors only in
`test_browser_tabs.py` (Playwright's chromium-1248 is missing on the PC, unrelated). Live on the PC (backend :4100):
`GET /claude/accounts` listed default (logged in, pro) and a test account, `POST /work/login` returned a real
claude.ai link. Not yet seen: the page in a screenshot (stopped by the owner), a real code end to end on the server.
