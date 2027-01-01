#!/usr/bin/env python3
"""EDITH-Bench numbers that mean something (docs/53 Phase 2): pass@1 per suite over every run, with a Wilson 95 % interval.

    python3 benchmark/stats.py training/evals/web/results/<file>.jsonl [more.jsonl ...]   # a table
    python3 benchmark/stats.py --json FILE...                                            # for benchmark/gate.py

A run counts as passed when it was solved without peeking (`solved_clean`, or `solved` in files that predate it). Each
row also gives median cost, calls and wall time, and false "done" claims, the number Build 3 exists to bring to zero.
"""

import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path

Z = 1.96  # 95 %


def wilson(passed: int, n: int) -> tuple[float, float]:
    """The Wilson score interval: honest at small n and at 0 or 100 %, where the normal approximation is not."""
    if n == 0:
        return 0.0, 1.0
    p = passed / n
    centre = (p + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def passed(r: dict) -> bool:
    return bool(r.get("solved_clean", r.get("solved")))


def summary(rows: list[dict]) -> dict:
    suites: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        suites[r.get("kind") or "all"].append(r)
    suites["all"] = rows
    out = {}
    for name, group in suites.items():
        ok = sum(passed(r) for r in group)
        lo, hi = wilson(ok, len(group))
        out[name] = {
            "runs": len(group), "tasks": len({r["task"] for r in group}), "passed": ok,
            "pass_at_1": round(ok / len(group), 3) if group else 0.0, "lo": round(lo, 3), "hi": round(hi, 3),
            "false_claims": sum(1 for r in group if r.get("false_claim")),
            "median_cost_usd": round(statistics.median(r.get("cost_usd") or 0 for r in group), 5) if group else 0,
            "median_calls": statistics.median(r.get("model_calls") or 0 for r in group) if group else 0,
            "median_wall_s": statistics.median(r.get("wall_s") or 0 for r in group) if group else 0,
        }  # fmt: skip
    return out


def load(paths: list[str]) -> list[dict]:
    return [json.loads(line) for p in paths for line in Path(p).read_text().splitlines() if line.strip()]


def main(argv: list[str]) -> None:
    as_json = "--json" in argv
    paths = [a for a in argv if a != "--json"]
    if not paths:
        sys.exit(__doc__)
    s = summary(load(paths))
    if as_json:
        print(json.dumps(s, indent=1))
        return
    print(f"{'suite':10}{'tasks':>6}{'runs':>6}{'pass@1':>8}{'95% interval':>16}{'false':>7}{'$/task':>9}{'calls':>7}{'wall s':>8}")
    for name, v in sorted(s.items(), key=lambda kv: (kv[0] == "all", kv[0])):
        interval = f"{v['lo']:.0%}–{v['hi']:.0%}"
        print(f"{name:10}{v['tasks']:6}{v['runs']:6}{v['pass_at_1']:8.0%}{interval:>16}"
              f"{v['false_claims']:7}{v['median_cost_usd']:9.4f}{v['median_calls']:7.0f}{v['median_wall_s']:8.0f}")  # fmt: skip


if __name__ == "__main__":
    main(sys.argv[1:])
