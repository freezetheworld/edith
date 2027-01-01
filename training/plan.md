# Scaling EDITH up

The loop: **measure → find the habit or gap → change one thing (prompt, pack, guard, tool, model) → measure again**.
Every change must show up in an eval before it counts. Findings that motivate each step are in `reports/`.

## 1. Make the measurement trustworthy (first)

- **Isolated runs.** Run evals against a separate backend with its own database, vault, HOME and workspace root, like
  `benchmark/run.py` already does for the DeepSeek Harness comparison. No memory or vault write may leak into the
  owner's EDITH or into the next run. Port that server into `evals/harness.py`.
- **Repeats.** At least 3 runs per task and lane; report pass@1, pass@3, and the spread of time and cost.
- **Pin everything.** Provider, model, mode version, step budget and price schedule are stored with each result.

## 2. Make the tasks hard enough to separate skill

- **Level 5:** a real-sized repo (2–5k lines), an issue that names a symptom, not a file; tests exist but cover little.
- **Level 6:** bugs that need running and debugging (state, concurrency, I/O), a refactor across 10+ files with an API
  to keep, and a task with a wrong premise she must push back on.
- **Public tasks:** a slice of SWE-bench-Lite style issues from small open-source Python repos, run offline.
- Keep the `--selfcheck` rule: hidden tests fail on the original and pass on a reference fix, or the task does not ship.

## 3. Habits to fix, each tested by an eval

| Habit (first run) | Change to try | Expected effect |
|---|---|---|
| Edits through `shell_run` / `code_run` | Default EDITH hands real coding to Coding EDITH (auto mode does); Coding EDITH's prompt states the edit tools first | Guarded edits only; fewer refusals |
| Scratch scripts in `/tmp` | Prompt: scratch files go in the workspace, removed at the end | 0 workspace refusals |
| Brute-force self-checks on full-size inputs | Prompt: verify with a small reference size, then time the real one | L4 time ↓ without losing correctness |
| Vault lookups before every task | Only when the task names a playbook or the mode lists one | Fewer steps to first edit |
| Memory writes during routine tasks | Save a lesson only when it is general and new, and never during evals | No leakage |

## 4. Choose models by evidence

Run the suite on `deepseek-flash`, `deepseek-v4-pro`, Z.ai `glm-5.3` (Coding Plan, quota) and OpenCode Go models. Per
model: solve rate, cost (priced at the hour of each call), credits used, time. Then set each mode's default model from
the data instead of by feel, and let Auto prefer off-peak or cheaper models when the task is easy.

## 5. Learn from trajectories

`trajectories/export.py` turns runs into the exact message sequences the model saw. Uses, in order of payoff:
1. **Playbooks:** the cleanest solved run of each task type becomes a vault skill the mode can unlock.
2. **Lessons:** steps a guard refused become candidate lessons for the learning plugin, tried and retired by evals.
3. **Preference pairs:** a good and a bad run of the same task, for prompt tuning now and fine-tuning later.
4. **A regression gate:** a change to EDITH's prompt, packs or loop ships only if the suite does not get worse.
