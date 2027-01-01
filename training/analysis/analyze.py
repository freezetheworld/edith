"""Read an eval run and every chat in it, and say what EDITH actually did, not only whether the tests passed.

    cd backend && .venv/bin/python ../training/analysis/analyze.py ../training/evals/swe/results/<run>.jsonl [--md out.md]

Per run it measures cost and speed, and from the chat log: how she explored, how she edited (code tools or the shell),
how many steps the guards refused, how long she kept working after her last edit (polishing), and what she wrote to
memory or the vault (side effects that leak into later runs). It prints a summary and can write a markdown report.
"""

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlmodel import Session, col, select  # noqa: E402

from app.foundation.db import engine  # noqa: E402
from app.foundation.models import AgentMessage  # noqa: E402

EXPLORE = {"code_list", "code_search", "code_read", "vault_list", "vault_read", "session_search"}
EDIT = {"code_patch", "code_write"}
RUN = {"code_run", "shell_run", "py_run"}
SIDE = {"remember", "vault_write", "forget"}
CEREMONY = {"plan_set", "goal_complete", "goal_blocked", "use"}
import re  # noqa: E402

# A shell command that changes a file: in-place edits, redirects into a source file, heredocs written to disk, commits.
SHELL_EDIT = re.compile(r"sed -i|perl -pi|\btee\b|git commit|cat\s*>|(?<![2&\d])>>?\s*['\"]?[\w./-]+\.(?:py|txt|md|json|toml|cfg)\b")


def timeline(chat: int, until: float | None = None) -> list[dict]:
    """The chat's steps, up to `until` (the end of the run): what the owner did in the chat later is not the run."""
    with Session(engine) as s:
        rows = s.exec(select(AgentMessage).where(col(AgentMessage.session_id) == chat).order_by(AgentMessage.id)).all()
    if until is not None:
        rows = [m for m in rows if m.created_at.timestamp() <= until]
    out = []
    for m in rows:
        d = m.data or {}
        out.append({"kind": m.kind, "name": d.get("name", ""), "status": d.get("status", ""), "args": d.get("args") or {}, "text": m.content or "", "at": m.created_at.timestamp(), "ms": d.get("ms", 0)})
    return out


def profile(run: dict) -> dict:
    from datetime import datetime

    end_of_run = datetime.fromisoformat(run["started"]).timestamp() + run["wall_s"] + 5 if run.get("started") else None
    steps = timeline(run["chat"], end_of_run)
    tools = [s for s in steps if s["kind"] == "tool"]
    names = [t["name"] for t in tools]
    refused = [t for t in tools if t["status"] not in ("ok", "") and ("Use code_" in t["text"] or "outside the workspace" in t["text"] or "Refused" in t["text"])]
    failed = [t for t in tools if t["status"] not in ("ok", "")]
    shell_edits = [t for t in tools if t["name"] in RUN and SHELL_EDIT.search(str(t["args"].get("command") or t["args"].get("code") or ""))]
    edits = [i for i, t in enumerate(tools) if t["name"] in EDIT or t in shell_edits]
    first_edit = edits[0] if edits else None
    last_edit = edits[-1] if edits else None
    t0 = steps[0]["at"] if steps else 0
    end = steps[-1]["at"] if steps else 0
    return {
        **run,
        "steps": len(tools),
        "explore_before_first_edit": first_edit if first_edit is not None else len(tools),
        "edits": len(edits),
        "edits_by_shell": len(shell_edits),
        "runs": sum(1 for n in names if n in RUN),
        "ceremony": sum(1 for n in names if n in CEREMONY),
        "side_effects": [t["name"] + ": " + (t["args"].get("text") or t["args"].get("path") or "")[:90] for t in tools if t["name"] in SIDE],
        "refused": len(refused),
        "refused_examples": sorted({t["text"][:70] for t in refused})[:4],
        "failed": len(failed),
        "steps_after_last_edit": (len(tools) - 1 - last_edit) if last_edit is not None else 0,
        "seconds_after_last_edit": round(end - tools[last_edit]["at"], 1) if last_edit is not None else 0,
        "seconds_to_first_edit": round(tools[first_edit]["at"] - t0, 1) if first_edit is not None else None,
        "tool_seconds": round(sum(t["ms"] for t in tools) / 1000, 1),
        "tool_mix": dict(Counter(names).most_common()),
    }


def summarize(rows: list[dict]) -> dict:
    lanes = defaultdict(list)
    for r in rows:
        lanes[r["lane"]].append(r)
    out = {}
    for lane, rs in lanes.items():
        out[lane] = {
            "runs": len(rs),
            "solved": sum(r["solved"] for r in rs),
            "tests": f"{sum(r['passed'] for r in rs)}/{sum(r['total'] for r in rs)}",
            "minutes": round(sum(r["wall_s"] for r in rs) / 60, 1),
            "median_s": statistics.median(r["wall_s"] for r in rs),
            "cost_usd": round(sum(r["cost_usd"] for r in rs), 4),
            "model_calls": sum(r["model_calls"] for r in rs),
            "steps": sum(r["steps"] for r in rs),
            "cache_hit": round(sum(r["cached_tokens"] for r in rs) / max(1, sum(r["prompt_tokens"] for r in rs)), 3),
            "edits_by_shell": sum(r["edits_by_shell"] for r in rs),
            "refused": sum(r["refused"] for r in rs),
            "ceremony": sum(r["ceremony"] for r in rs),
            "side_effects": sum(len(r["side_effects"]) for r in rs),
            "seconds_after_last_edit": round(sum(r["seconds_after_last_edit"] for r in rs), 1),
            "auto_switched": sum(bool(r.get("auto_switch")) for r in rs),
            "tool_mix": dict(sum((Counter(r["tool_mix"]) for r in rs), Counter()).most_common(12)),
        }
    return out


def markdown(rows: list[dict], summary: dict, source: str) -> str:
    lines = [f"# Eval analysis: {Path(source).name}", "", "## Per lane", "", "| | " + " | ".join(summary) + " |", "|---|" + "---|" * len(summary)]
    keys = ["solved", "tests", "minutes", "median_s", "cost_usd", "model_calls", "steps", "cache_hit", "edits_by_shell", "refused", "ceremony", "side_effects", "seconds_after_last_edit", "auto_switched"]
    for k in keys:
        lines.append(f"| {k} | " + " | ".join(str(summary[lane][k]) for lane in summary) + " |")
    lines += ["", "## Per run", "", "| Level | Task | Lane | Solved | Time | Cost | Steps | Explore → first edit | Edits (shell) | After last edit | Refused | Side effects |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r["level"], r["task"], r["lane"])):
        lines.append(
            f"| {r['level']} | {r['task']} | {r['lane']} | {'✓' if r['solved'] else '✗'} {r['passed']}/{r['total']} | {r['wall_s']}s | ${r['cost_usd']:.4f} | {r['steps']} | "
            f"{r['explore_before_first_edit']} steps, {r['seconds_to_first_edit']}s | {r['edits']} ({r['edits_by_shell']}) | {r['steps_after_last_edit']} steps, {r['seconds_after_last_edit']}s | "
            f"{r['refused']} | {len(r['side_effects'])} |"
        )
    effects = [(r["task"], r["lane"], e) for r in rows for e in r["side_effects"]]
    if effects:
        lines += ["", "## Written to memory or the vault during the run", ""] + [f"- {t} · {lane}: {e}" for t, lane, e in effects]
    refusals = sorted({x for r in rows for x in r["refused_examples"]})
    if refusals:
        lines += ["", "## Guard refusals seen", ""] + [f"- {x}" for x in refusals]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("results")
    ap.add_argument("--md")
    ap.add_argument("--json")
    args = ap.parse_args()
    runs = [json.loads(line) for line in Path(args.results).read_text().splitlines() if line.strip()]
    rows = [profile(r) for r in runs if r.get("chat")]
    summary = summarize(rows)
    print(json.dumps(summary, indent=1))
    if args.md:
        Path(args.md).write_text(markdown(rows, summary, args.results))
    if args.json:
        Path(args.json).write_text(json.dumps({"summary": summary, "runs": rows}, indent=1))


if __name__ == "__main__":
    main()
