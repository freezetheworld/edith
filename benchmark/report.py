#!/usr/bin/env python3
"""Summarise a results file: every run is counted, nothing is dropped. Cost uses list prices and assumes no cache discount."""

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

INPUT_PER_M, OUTPUT_PER_M = (
    0.14,
    0.28,
)  # DeepSeek V4 Flash list prices seen 2026-11-05, an approximation for deepseek-flash; no cache discount


def median(rows: list[dict], key: str) -> float:
    return statistics.median(r.get(key) or 0 for r in rows)


def cost(r: dict) -> float:
    return (r["prompt_tokens"] * INPUT_PER_M + r["completion_tokens"] * OUTPUT_PER_M) / 1_000_000


def main() -> None:
    rows = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["task"], r["harness"])].append(r)
    print(f"{len(rows)} runs\n")
    head = f"{'task':24}{'harness':8}{'runs':>5}{'checks':>9}{'wall s':>8}{'calls':>7}{'prompt':>10}{'cached':>9}{'out':>8}{'tools':>7}{'errs':>6}"
    print(head)
    for (task, harness), g in sorted(groups.items()):
        passed = sum(sum(r["checks"].values()) for r in g)
        total = sum(len(r["checks"]) for r in g)
        print(
            f"{task:24}{harness:8}{len(g):5}{f'{passed}/{total}':>9}{median(g, 'wall_s'):8.0f}{median(g, 'calls'):7.0f}"
            f"{median(g, 'prompt_tokens'):10.0f}{median(g, 'cached_tokens'):9.0f}{median(g, 'completion_tokens'):8.0f}"
            f"{median(g, 'tool_calls'):7.0f}{median(g, 'tool_errors'):6.0f}"
        )
    print()
    for harness in sorted({r["harness"] for r in rows}):
        g = [r for r in rows if r["harness"] == harness]
        passed = sum(sum(r["checks"].values()) for r in g)
        total = sum(len(r["checks"]) for r in g)
        perfect = sum(all(r["checks"].values()) for r in g)
        print(
            f"{harness:6} checks {passed}/{total}, fully passed runs {perfect}/{len(g)}, timeouts {sum(r['timed_out'] for r in g)}, "
            f"prompt {sum(r['prompt_tokens'] for r in g):,}, cached {sum(r['cached_tokens'] for r in g):,}, "
            f"out {sum(r['completion_tokens'] for r in g):,}, wall {sum(r['wall_s'] for r in g):,.0f} s, "
            f"at most ${sum(cost(r) for r in g):.3f}, delegated {sum(bool(r.get('delegated')) for r in g)} runs"
        )
    failed = [
        (r["harness"], r["task"], r["run"], [k for k, v in r["checks"].items() if not v])
        for r in rows
        if not all(r["checks"].values())
    ]
    if failed:
        print("\nFailed checks:")
        for row in failed:
            print(" ", *row)


if __name__ == "__main__":
    main()
