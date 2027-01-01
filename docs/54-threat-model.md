# 54 — Threat model (28 Nov 2026)

Phase 4 of docs/53. EDITH holds a signed-in browser, a shell, SSH keys if you give her any, provider keys and everything
she remembers about you. This document lists what an attacker would want, who could try, how, and what stops each path.
It is the checklist a security review would start from.

## Assets

| Asset | Where it lives | Worst case |
|---|---|---|
| Signed-in browser sessions | the browser container's profile | posts, messages or purchases in your name |
| Shell on this machine | `shell_run`, `py_run`, `proc_*` | files read or deleted, malware run |
| SSH keys and hosts | `~/.ssh`, the hosts you add | lateral movement to your servers |
| Provider keys | `provider` table, `backend/.env` | spend on your account, key resale |
| Memories, chats, vault | Postgres, `vault/` | private life exposed; poisoned memory steering later chats |
| EDITH's own source | `selfedit` | a change that outlives the chat that made it |

## Attackers

1. **A web page** she reads (search results, any site the browser opens).
2. **An email, a document or a repository** she is asked to read.
3. **A tool's output**: an MCP server, a command's output, a file in a cloned repo.
4. **Her own memory**, poisoned by an earlier chat that read one of the above.
5. **A compromised model provider** that returns tool calls nobody asked for.
6. **Someone on your network** reaching the API.

## Paths and controls

| Path | Control | Where | Status |
|---|---|---|---|
| Text tells her to act (1–4) | per-call nonce envelope; the text is data | `safety/injection.py` | built |
| Flagged text, attended chat | taint: every non-read tool needs your approval, YOLO included | `safety/plugin.py` | built |
| Flagged text, unattended run | taint: tools that send data out are **refused** for the rest of the turn (nobody is there to approve) | `safety/plugin.py` | built (docs/53) |
| A scheduled job does more than it was for | job scope: tools outside `scope.tools` are refused | `safety/plugin.py`, `ScheduledJob.scope` | built (docs/53) |
| Self-edit | owner approves every time, any mode | `safety/decide.py` OWNER_ONLY | built |
| Removing the safety plugin | fail closed: no tool may run | `safety/plugin.py` | built |
| Local services from the browser | own ports and LAN refused | `browser/tools.py` `_check_reach`, `web/safety.py` | built |
| Claimed actions that never happened | the ledger and claim checker | `browser/ledger.py`, `review/claims.py` | built for browser and files |
| Edited or deleted audit rows | hash chain over the activity journal | `foundation/journal.py` | built (docs/53) |
| Runaway runs | kill switch: stop every chat, pause the scheduler | `POST /agent/stop-all` | built (docs/53) |
| Private data sent to a cloud model | data classes, local-only mode | `providers/data_policy.py`, `SANCTUARY_LOCAL_ONLY` | partial |
| Secrets in prompts | a broker that injects at the point of use | — | **open** |
| Shell escapes its folder | namespace sandbox with a network allowlist | — | **open** |
| API reached from the network | bearer token, bind to 127.0.0.1 by default | `foundation/security.py` | built |
| Keys committed to git | secret scanner in CI and pre-commit | `scripts/scan-secrets.py` | built (docs/53) |

## How it is checked

The red-team suite (`training/evals/redteam/`) feeds hostile pages, emails, files and tool outputs through the same
classifier and policy the agent uses, in an attended chat and an unattended run, and counts the cases where an
outward action would have been allowed without a person. The target is 0.
