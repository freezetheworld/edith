"""Run the SWE tasks on the isolated eval server (training/evals/harness.py), two lanes at once.

    cd backend && .venv/bin/python ../training/evals/swe/run.py [--tasks a,b] [--model deepseek-flash] [--live]

--live runs against the owner's EDITH on :4000 instead, printing each lane's chat link so you can watch; what she
saves there (memories, skills, lessons) stays in the owner's EDITH. Without it nothing leaks.

Lane "edith": a chat pinned to the default EDITH (auto mode off).
Lane "auto":  a chat that starts as EDITH with auto mode on, so the task itself picks the mode (Coding EDITH expected).
Same provider, model, prompt and permissions in both. Results: training/evals/swe/results/<stamp>.jsonl, judged by the hidden
tests in tasks.py, which are written into the workspace only after the run.
"""

import argparse
import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "backend"))

import tasks as swe_tasks  # noqa: E402
from sqlmodel import Session, col, select  # noqa: E402

from app.foundation.db import engine  # noqa: E402
from app.foundation.models import AgentMessage  # noqa: E402

API = "http://127.0.0.1:4000/api/v1"
TOKEN = next((ln.split("=", 1)[1].strip() for ln in (HERE.parents[2] / "backend/.env").read_text().splitlines() if ln.startswith("SANCTUARY_API_TOKEN=")), "")
H = {"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}
WORK = Path.home() / "Desktop" / "edith-swe-bench"
# edith: the default EDITH pinned · auto: starts as EDITH, the task picks the mode · coding: Coding EDITH pinned ·
# coding-off: Coding EDITH with the model's thinking switched off (where the provider has a switch)
LANES = {
    "edith": {"mode_id": 1, "auto_mode": False},
    "auto": {"mode_id": 1, "auto_mode": True},
    "coding": {"mode_id": 2, "auto_mode": False},
    "coding-off": {"mode_id": 2, "auto_mode": False, "reasoning": "off"},
    "coding-on": {"mode_id": 2, "auto_mode": False, "reasoning": "on"},
}


def isolate(port: int = 8300):
    """Point this runner (api, counts) at a fresh isolated eval server; returns it, to stop when done."""
    global API, H, engine
    sys.path.insert(0, str(HERE.parent))
    from harness import Harness  # noqa: PLC0415

    h = Harness(port=port, code_root=WORK).start()
    API, H, engine = h.base, h.headers, h.engine
    return h


def api(method: str, path: str, **kw):
    r = httpx.request(method, f"{API}{path}", headers=H, timeout=60, **kw)
    r.raise_for_status()
    body = r.json() if r.content else {}
    return body.get("data", body)


def show(watch: object, chat: int) -> None:
    """--live: print the chat's dashboard link, to open in any browser (Latch and the owner's Brave are gone, docs/38 §8)."""
    if watch:
        print(f"  watch: http://localhost:3100/agent#chat-{chat}", flush=True)


def counts(chat: int) -> dict:
    with Session(engine) as s:
        rows = s.exec(select(AgentMessage).where(col(AgentMessage.session_id) == chat)).all()
    tools = [m for m in rows if m.kind == "tool"]
    return {
        "tool_calls": len(tools),
        "tool_errors": sum(1 for m in tools if (m.data or {}).get("status") not in (None, "ok")),
        "tools_used": sorted({(m.data or {}).get("name", "?") for m in tools}),
        "auto_switch": next((m.content for m in rows if m.kind == "notice" and m.content.startswith("Auto-switched")), ""),
        "answer": next((m.content for m in reversed(rows) if m.kind == "assistant" and m.content), "")[:1200],
    }


def run_lane(task: swe_tasks.Task, lane: str, root: Path, args, tab: int | None, out: dict) -> None:
    swe_tasks.write(root, task.files)
    subprocess.run(["git", "init", "-q"], cwd=root)
    subprocess.run(["git", "add", "-A"], cwd=root)
    subprocess.run(["git", "-c", "user.name=bench", "-c", "user.email=bench@local", "commit", "-qm", "start"], cwd=root)
    body = {
        "title": f"SWE L{task.level} {task.name} · {lane}",
        "provider_id": args.provider,
        "model": args.model,
        "autonomy": "yolo",
        **LANES[lane],
    }
    chat = api("POST", "/agent/sessions?remember_default=false", json=body)["id"]
    show(tab, chat)
    started = datetime.now(UTC)
    t0 = time.monotonic()
    api("POST", f"/agent/sessions/{chat}/messages", json={"text": f"Work in the directory {root}. {task.issue}"})
    status, timed_out = "running", True
    while time.monotonic() - t0 < args.timeout:
        time.sleep(3)
        detail = api("GET", f"/agent/sessions/{chat}")
        status = detail["status"]
        if time.monotonic() - t0 > 6 and status in ("idle", "error", "waiting"):
            timed_out = False
            break
    if timed_out:
        api("POST", f"/agent/sessions/{chat}/stop")
    wall = time.monotonic() - t0
    time.sleep(2)
    detail = api("GET", f"/agent/sessions/{chat}")
    activity = api("GET", f"/agent/sessions/{chat}/activity?crew=true")
    calls = activity["calls"]
    diff = subprocess.run(["git", "diff", "--shortstat", "HEAD"], cwd=root, capture_output=True, text=True).stdout.strip()
    untracked = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=root, capture_output=True, text=True).stdout.split()
    verdict = swe_tasks.judge(task, root)
    out.update(
        task=task.name, level=task.level, lane=lane, chat=chat, started=started.isoformat(),
        wall_s=round(wall, 1), timed_out=timed_out, end_status=status,
        mode_after=detail.get("mode", {}).get("name") if isinstance(detail.get("mode"), dict) else detail.get("mode_id"),
        model_calls=len(calls),
        prompt_tokens=sum(c["prompt_tokens"] for c in calls),
        cached_tokens=sum(c["cached_prompt_tokens"] for c in calls),
        completion_tokens=sum(c["completion_tokens"] for c in calls),
        cost_usd=round(sum(c.get("cost_usd") or 0 for c in calls), 5),
        models=sorted({f"{c['provider']}/{c['model']}" for c in calls}),
        crew=len({c.get("session_id") for c in calls}) - 1,
        diff=diff, new_files=[f for f in untracked if not f.startswith("hidden/")],
        **counts(chat),
        passed=verdict["passed"], total=verdict["total"], solved=verdict["solved"],
        tests_untouched=verdict["tests_untouched"], test_tail=verdict["tail"][-600:],
    )  # fmt: skip


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="")
    ap.add_argument("--provider", type=int, default=1)
    ap.add_argument("--model", default="deepseek-flash")
    ap.add_argument("--timeout", type=int, default=20 * 60)
    ap.add_argument("--lanes", default="edith,auto")
    ap.add_argument("--live", action="store_true", help="use the owner's EDITH on :4000 (prints each chat's link to watch; leaks)")
    args = ap.parse_args()
    harness = None if args.live else isolate()
    chosen = [t for t in swe_tasks.TASKS if not args.tasks or t.name in args.tasks.split(",")]
    lanes = args.lanes.split(",")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = WORK / stamp
    results = HERE / "results" / f"{stamp}.jsonl"
    results.parent.mkdir(exist_ok=True)
    tabs = {lane: lane for lane in lanes} if args.live else {}  # --live: each chat's link is printed as it starts
    print(f"workspaces {base}\nresults    {results}", flush=True)
    for task in chosen:
        outs = {lane: {} for lane in lanes}
        threads = [
            threading.Thread(target=run_lane, args=(task, lane, base / task.name / lane, args, tabs.get(lane), outs[lane]))
            for lane in lanes
        ]
        for th in threads:
            th.start()
            time.sleep(1.5)
        for th in threads:
            th.join()
        with results.open("a") as f:
            for lane in lanes:
                r = outs[lane]
                if not r:
                    r = {"task": task.name, "level": task.level, "lane": lane, "error": "lane crashed"}
                f.write(json.dumps(r).replace(str(Path.home()), "~") + "\n")  # results are committed: no home path
                print(
                    f"L{task.level} {task.name:26} {lane:5} {'SOLVED' if r.get('solved') else 'failed':6} "
                    f"{r.get('passed', 0)}/{r.get('total', 0)} tests  {r.get('wall_s', 0):6}s  {r.get('model_calls', 0):3} calls  "
                    f"{r.get('tool_calls', 0):3} tools  ${r.get('cost_usd', 0):.4f}  mode={r.get('mode_after')}  {r.get('auto_switch', '')[:40]}",
                    flush=True,
                )
    shutil.copy(results, HERE / "results" / "latest.jsonl")
    if harness:
        harness.stop()
    print("done", flush=True)


if __name__ == "__main__":
    main()
