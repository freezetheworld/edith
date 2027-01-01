# 34 — Swarm speed: making a team of agents faster than one

**Status:** Phase A implemented 2026-11-15 (warm worktrees + planning brief). Phases B–C planned.
**Goal:** a mission's crew should *finish an app faster than a single agent would*, not slower. Today it
is often slower, for reasons that are overhead, not model speed — and overhead is fixable.

## 0. The law this rests on

A swarm beats one agent only when **parallel speedup > coordination overhead**. Ten agents are not
10× faster unless the work is genuinely parallel and the cost of splitting, syncing and merging it is
small. Every change below moves one of those two terms: widen the parallel part, or shrink the
overhead. Nothing here needs a smarter model.

Measured on the EDITH Mobile overnight run (docs/33), the overhead was dominant:

- **Per-ticket environment tax.** Every ticket gets its own worktree and the builder runs a *fresh*
  `npm install` before it can do anything; one builder even spent a cycle repairing a lockfile after
  an interrupted install. On a small ticket the install + full `jest`/`tsc`/`eslint`/`expo export`
  suite costs many times the actual code.
- **Over-decomposition.** 18 tickets for one React Native app. Each small ticket pays the full
  worktree + install + review + merge toll.
- **A dependency *chain*, not a *fan*.** EM-5→EM-7→EM-8, EM-10→EM-11/12→EM-13→EM-14. Builders wait on
  each other, so the swarm runs nearly serially — all of the coordination cost, little of the
  parallel benefit.
- **Review ceremony on everything.** A separate review attempt before every merge, even for a types
  or theme file.

## 1. The four levers

1. **Warm, shared environments** — install dependencies once; every worktree starts warm.
2. **Contract-first planning** — define the seams (types, interfaces, folders) before any parallel
   work, so agents never collide and never rework.
3. **A flat dependency graph** — many independent leaves off a thin trunk, so agents actually run at
   once.
4. **Cheap coordination + continuous integration** — the lead delegates and integrates rather than
   reviewing every file; low-risk work auto-approves; agents merge into the trunk in small steps.

## 2. Phase A — implemented now

### 2.1 Warm worktrees (`worktree.create` → `_warm`)
After a worktree is created, the base checkout's heavy, **gitignored** dependency directories
(`node_modules`, `.venv`, discovered by name up to `orchestra_warm_depth` levels, so a monorepo's
`mobile/node_modules` is caught too) are **hardlink-cloned** into the new worktree with `cp -al` — the
same instant, inode-sharing trick `a deploy script` already uses. A builder therefore starts
with `node_modules` already present: no install when deps are unchanged, and only the changed packages
re-materialize when they are. Hardlinks share disk, and npm/pip's replace-on-write (write-new, rename
over) keeps each worktree isolated — a write breaks that file's link into a private copy while the rest
stays shared. The step is best-effort: a cross-filesystem or missing-`cp` failure never blocks the
worktree, it just falls back to a cold install. Turn it off by clearing `orchestra_warm_dir_names`.

| Setting | Default | Meaning |
|---|---|---|
| `orchestra_warm_dir_names` | `node_modules,.venv` | Gitignored dep dirs to hardlink-clone into a new worktree; empty disables it. |
| `orchestra_warm_depth` | `5` | How deep under the repo root to look for them. |

### 2.2 Planning brief: contract-first, flat, parallel (`spawn.LEAD_BRIEF`)
The lead's brief now tells it, before fanning out, to **lock the seams first** (shared types,
interfaces, folder layout, API shapes as one small foundation ticket every other ticket depends on),
then to **prefer a wide flat graph over a chain** — many independent tickets off that one foundation,
sized so a ticket is a coherent unit of work rather than a fragment — and to **lean on auto-approval**
for low-risk kinds instead of a review per ticket. This is guidance, not a hard constraint: the lead
still plans, but it is steered toward the shape that lets the crew run in parallel.

`progress.review_required` already skips review for `size == "S"` and `chore`/`research`/`spike`
kinds, and a ticket may set `review.mode = "none"`; the brief now puts that to use.

## 3. Phase B — planned

- **A dependency-graph linter** on the plan: warn when the graph is a chain (low width, long critical
  path) and suggest where tickets could be independent, so over-serialized plans are caught before the
  crew starts.
- **Coarser default sizing** and a soft cap on ticket count per mission relative to its scope, to stop
  over-decomposition paying the per-ticket tax many times over.
- **Wider fan-out** when memory allows (`orchestra_max_running`), since warm worktrees make a new
  builder cheap to start.

## 4. Phase C — planned

- **Continuous integration into a trunk**: short-lived ticket branches merge into a mission trunk
  frequently, so integration is incremental instead of a big-bang merge at the end, and later tickets
  build on earlier ones without waiting for the whole mission.
- **Role specialization that is actually parallel**: a UI agent, an API agent and a test agent each
  owning a disjoint surface defined by the Phase A contract, running at the same time.
- **Review concentrated on the seams** (the integration points) rather than spread evenly over every
  file.

## 5. Honest scope

Phase A removes the single biggest wall-clock cost (per-worktree installs) and steers the plan toward
a parallel shape; it does not rewrite the planner or the graph. For a small-to-medium project a single
capable agent in one workspace can still beat a swarm — swarms earn their overhead only when the work
is genuinely wide and independent. The point of this program is to make that condition the default,
not the exception. It builds on the resilience work in docs/33: a swarm that freezes is not fast at
anything, so self-resumption comes first, speed second.
