"""Replay a real task from EDITH's history on a copy of the repository, so the real code is never touched.

    cd backend && .venv/bin/python ../training/evals/replay.py --commit <sha> --prompt-file task.txt [--lane auto]

Makes a git worktree of Sanctuary at <commit> under ~/Desktop/edith-swe-bench/replay-<stamp> (frontend/node_modules is
linked from the real checkout so lint and typecheck work), opens a fresh chat on the isolated eval server (or, with --live,
on the owner's EDITH, its link printed to watch), sends the prompt with the copy's path in front, waits, and writes one JSON line of the same measurements the SWE runner keeps.
"""

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "swe"))
import run as swe  # noqa: E402  (api, show, counts, the database session)

REPO = HERE.parents[1]
LANES = {
    "auto": {"mode_id": 1, "auto_mode": True},
    "edith": {"mode_id": 1, "auto_mode": False},
    "coding": {"mode_id": 2, "auto_mode": False},
    "coding-off": {"mode_id": 2, "auto_mode": False, "reasoning": "off"},
    "coding-on": {"mode_id": 2, "auto_mode": False, "reasoning": "on"},
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", default="HEAD")
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--lane", default="auto", choices=sorted(LANES))
    ap.add_argument("--provider", type=int, default=1)
    ap.add_argument("--model", default="deepseek-flash")
    ap.add_argument("--timeout", type=int, default=30 * 60)
    ap.add_argument("--live", action="store_true", help="use the owner's EDITH on :4000 (prints the chat's link to watch; leaks)")
    args = ap.parse_args()
    harness = None if args.live else swe.isolate()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    copy = swe.WORK / f"replay-{stamp}-{args.lane}"
    copy.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "worktree", "add", "--detach", str(copy), args.commit], cwd=REPO, check=True, capture_output=True)
    modules = REPO / "frontend" / "node_modules"
    if modules.exists():
        (copy / "frontend" / "node_modules").symlink_to(modules)
    prompt = Path(args.prompt_file).read_text().strip()
    text = (
        f"Work in the directory {copy}: it is a copy of your own code (Sanctuary), so change only files under it. "
        f"{prompt}"
    )
    body = {"title": f"Replay · {args.lane}", "provider_id": args.provider, "model": args.model, "autonomy": "yolo", **LANES[args.lane]}
    chat = swe.api("POST", "/agent/sessions?remember_default=false", json=body)["id"]
    if args.live:
        swe.show(True, chat)
    started = datetime.now(UTC)
    t0 = time.monotonic()
    swe.api("POST", f"/agent/sessions/{chat}/messages", json={"text": text})
    status = "running"
    while time.monotonic() - t0 < args.timeout:
        time.sleep(4)
        status = swe.api("GET", f"/agent/sessions/{chat}")["status"]
        if time.monotonic() - t0 > 8 and status in ("idle", "error", "waiting"):
            break
    else:
        swe.api("POST", f"/agent/sessions/{chat}/stop")
    wall = round(time.monotonic() - t0, 1)
    time.sleep(2)
    detail = swe.api("GET", f"/agent/sessions/{chat}")
    calls = swe.api("GET", f"/agent/sessions/{chat}/activity?crew=true")["calls"]
    diff = subprocess.run(["git", "diff", "--shortstat"], cwd=copy, capture_output=True, text=True).stdout.strip()
    result = {
        "task": Path(args.prompt_file).stem, "lane": args.lane, "chat": chat, "started": started.isoformat(), "wall_s": wall,
        "end_status": status, "mode_after": (detail.get("mode") or {}).get("name"), "model_calls": len(calls),
        "prompt_tokens": sum(c["prompt_tokens"] for c in calls), "cached_tokens": sum(c["cached_prompt_tokens"] for c in calls),
        "completion_tokens": sum(c["completion_tokens"] for c in calls), "cost_usd": round(sum(c.get("cost_usd") or 0 for c in calls), 5),
        "diff": diff, "copy": str(copy), **swe.counts(chat),
        "level": 0, "passed": 0, "total": 0, "solved": None,
    }  # fmt: skip
    out = HERE / "swe" / "results" / f"replay-{stamp}-{args.lane}.jsonl"
    out.write_text(json.dumps(result).replace(str(Path.home()), "~") + "\n")
    print(json.dumps({k: result[k] for k in ("lane", "chat", "wall_s", "model_calls", "tool_calls", "tool_errors", "cost_usd", "mode_after", "diff")}))
    print(f"results {out}\ncopy    {copy}")
    if harness:
        harness.stop()


if __name__ == "__main__":
    main()
