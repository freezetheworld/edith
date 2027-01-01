"""Turn eval runs into trajectories: what the model saw and did, step by step, with how the run turned out.

    cd backend && .venv/bin/python ../training/trajectories/export.py ../training/evals/swe/results/<run>.jsonl

Each run becomes one JSON line in training/trajectories/<run>.jsonl:
    {"task", "level", "lane", "solved", "passed", "total", "cost_usd", "model", "messages": [...]}
`messages` is the chat folded exactly as the core folds it for the model (app/core/messages.py), without the system
prompt (that is rebuilt per step from the vault and modes, and would leak the owner's charter). Events written after the
run ended (the owner talking in the chat later) are cut off, and the home folder is written as ~.

Trajectories can quote the owner's vault (a vault_read result), so they stay on this machine: *.jsonl here is gitignored.

What these are for: the best runs become worked examples and playbooks; pairs of a good and a bad run of the same task
are preference data; the steps where a guard refused something show which habits to train out.
"""

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.adapters.store_sql import SqlStore  # noqa: E402
from app.core.messages import build_messages  # noqa: E402

HOME = str(Path.home())


def redact(text: str) -> str:
    return text.replace(HOME, "~")


def export(results: Path, out: Path) -> int:
    store = SqlStore()
    runs = [json.loads(line) for line in results.read_text().splitlines() if line.strip()]
    written = 0
    with out.open("w") as f:
        for r in runs:
            if not r.get("chat"):
                continue
            end = datetime.fromisoformat(r["started"]).timestamp() + r["wall_s"] + 5
            events = [e for e in store.read(r["chat"]) if e.ts <= end]
            f.write(
                redact(json.dumps(
                    {
                        "task": r["task"], "level": r["level"], "lane": r["lane"], "mode": r.get("mode_after"),
                        "solved": r["solved"], "passed": r["passed"], "total": r["total"],
                        "cost_usd": r["cost_usd"], "wall_s": r["wall_s"], "model": (r.get("models") or [""])[0],
                        "messages": build_messages(events),
                    }  # fmt: skip
                ))
                + "\n"
            )
            written += 1
    return written


if __name__ == "__main__":
    src = Path(sys.argv[1]).resolve()
    dest = ROOT / "training" / "trajectories" / f"{src.stem}.jsonl"
    print(f"{export(src, dest)} trajectories → {dest}")
