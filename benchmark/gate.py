#!/usr/bin/env python3
"""The regression gate (docs/53 Phase 2): hold a deploy when a suite got worse by more than noise.

    python3 benchmark/gate.py BASELINE.jsonl NEW.jsonl      # exit 1 and the reason when a suite dropped

A suite has dropped when the new run's interval lies wholly below the baseline's (new upper bound < old lower bound),
or when it makes false "done" claims the baseline did not. Overlapping intervals are noise and pass. Override a held
deploy by saying so in the commit, not by editing the numbers.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from stats import load, summary  # noqa: E402


def verdict(old: dict, new: dict) -> list[str]:
    held = []
    for suite, n in new.items():
        o = old.get(suite)
        if not o:
            continue
        if n["hi"] < o["lo"]:
            held.append(f"{suite}: pass@1 {o['pass_at_1']:.0%} → {n['pass_at_1']:.0%} (interval {n['lo']:.0%}–{n['hi']:.0%} is "
                        f"below the baseline's {o['lo']:.0%}–{o['hi']:.0%})")  # fmt: skip
        if n["false_claims"] > o["false_claims"]:
            held.append(f"{suite}: false done claims {o['false_claims']} → {n['false_claims']}")
    return held


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.exit(__doc__)
    held = verdict(summary(load([argv[0]])), summary(load([argv[1]])))
    for line in held:
        print("HELD", line)
    print("PASS: no suite dropped beyond its interval" if not held else f"{len(held)} regression(s): deploy held")
    return 1 if held else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
