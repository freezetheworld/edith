# Training: the scripts and data for scaling EDITH up

Measure what EDITH does, find what holds her back, change one thing, measure again. The roadmap is `plan.md`.

```text
training/
├── plan.md                 the roadmap: trustworthy evals, harder tasks, habits to fix, models, learning
├── evals/
│   ├── harness.py          an isolated EDITH (own DB, HOME, vault copy, browser) every eval runs on
│   ├── web/                research, browser (her own browser, local test site) and scheduled-job tasks
│   └── swe/                SWE-style coding tasks at 4 levels, judged by hidden tests
│       ├── tasks.py        the tasks, their hidden tests and reference fixes; `python3 tasks.py <dir>` self-checks
│       ├── run.py          drives the live app in two lanes (EDITH pinned, auto mode), printing each chat's link to watch
│       └── results/        one JSONL per run (committed; the home folder is written as ~)
├── analysis/
│   └── analyze.py          reads a run and its chats: exploration, edits, guard refusals, side effects, time
├── trajectories/
│   ├── export.py           turns runs into the message sequences the model saw, with their outcome
│   └── *.jsonl             local only (gitignored): they can quote the owner's vault
└── reports/                what each run showed, with the tables analyze.py wrote
```

## Run it

```bash
cd backend
.venv/bin/python ../training/evals/swe/run.py                       # all tasks, both lanes, deepseek-flash, isolated
.venv/bin/python ../training/evals/web/run.py                       # research, browser and job tasks, default EDITH
.venv/bin/python ../training/evals/swe/run.py --tasks calc-precedence --model deepseek-v4-pro
.venv/bin/python ../training/analysis/analyze.py ../training/evals/swe/results/latest.jsonl --md /tmp/report.md
.venv/bin/python ../training/trajectories/export.py ../training/evals/swe/results/latest.jsonl
python3 ../training/evals/swe/tasks.py /tmp/selfcheck                # every hidden test fails before, passes after
```

## Rules

- **A task ships only if it self-checks:** its hidden tests fail on the original code and pass on the reference fix.
- **Hidden tests stay hidden:** they are written into the workspace after the run, never before.
- **Evals run isolated:** `evals/harness.py` starts a second backend from copies of the owner's providers, modes,
  memories, lessons and vault; what EDITH writes during a run never reaches the owner's EDITH. `--live` (SWE runner,
  replay) uses the owner's EDITH on :4000 so it can be watched (each chat's link is printed), and then it leaks.
- **No private data in git:** results are committed with paths redacted; trajectories stay on this machine.
- `benchmark/` is the older EDITH-vs-DeepSeek-Harness comparison; new evals live here.
