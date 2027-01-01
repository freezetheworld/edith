#!/usr/bin/env python3
"""Run the tasks on both harnesses and write one JSON line per run. See README.md."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from tasks import TASKS, prepare  # noqa: E402

BACKEND = HERE.parent / "backend"
SANDBOX = Path.home() / "Desktop/github_clones/dsh-sandbox"
WORK = HERE / "run"
ADMIN_DB = "postgresql://sanctuary:sanctuary@127.0.0.1:5433/sanctuary"
BENCH_DB = "postgresql://sanctuary:sanctuary@127.0.0.1:5433/sanctuary_bench"
PORT = 8200
MODEL = "deepseek-flash"
TIMEOUT = 900
API = f"http://127.0.0.1:{PORT}/api/v1"


def api_key() -> str:
    for line in (SANDBOX / ".env").read_text().splitlines():
        if line.startswith("DEEPSEEK_API_KEY="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("No DEEPSEEK_API_KEY in the sandbox .env")


def fresh_database() -> None:
    with psycopg.connect(ADMIN_DB, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS sanctuary_bench WITH (FORCE)")
        c.execute("CREATE DATABASE sanctuary_bench")


class Edith:
    name = "edith"

    def start(self) -> None:
        fresh_database()
        home = WORK / "edith-home"
        home.mkdir(parents=True, exist_ok=True)
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "PYTHONPATH": str(BACKEND),
            "SANCTUARY_DATABASE_URL": "postgresql+psycopg://sanctuary:sanctuary@127.0.0.1:5433/sanctuary_bench",
            "SANCTUARY_AGENT_BASE_URL": "https://api.deepseek.com",
            "SANCTUARY_AGENT_MODEL": MODEL,
            "SANCTUARY_AGENT_API_KEY": api_key(),
            "SANCTUARY_VAULT_DIR": str(home / "vault"),
            "SANCTUARY_CODE_ROOT": str(WORK / "workspaces"),
        }
        self.log = open(WORK / "edith-server.log", "w")
        self.server = subprocess.Popen(
            [str(BACKEND / ".venv/bin/uvicorn"), "app.main:app", "--port", str(PORT)],
            cwd=home,
            env=env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        for _ in range(60):
            try:
                if httpx.get(f"{API}/health", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(1)
        raise SystemExit("The EDITH benchmark server did not start; see run/edith-server.log")

    def stop(self) -> None:
        self.server.terminate()
        self.server.wait(timeout=20)
        self.log.close()

    def run(self, prompt: str, root: Path) -> dict:
        c = httpx.Client(timeout=30)
        session = c.post(f"{API}/agent/sessions", json={"title": root.name, "autonomy": "yolo"}).json()
        sid = session.get("data", session)["id"]
        started = datetime.now(UTC)
        t0 = time.monotonic()
        c.post(f"{API}/agent/sessions/{sid}/messages", json={"text": f"Work in the directory {root}. {prompt}"})
        timed_out, detail = True, {}
        while time.monotonic() - t0 < TIMEOUT:
            time.sleep(2)
            detail = c.get(f"{API}/agent/sessions/{sid}").json()
            detail = detail.get("data", detail)
            if time.monotonic() - t0 > 4 and detail["status"] in ("idle", "error"):
                timed_out = False
                break
        wall = time.monotonic() - t0
        time.sleep(4)  # the chat title is written just after the turn
        with psycopg.connect(BENCH_DB) as db:
            row = db.execute(
                "SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0), "
                "coalesce(sum(cached_prompt_tokens),0), coalesce(sum(latency_ms),0), bool_or(estimated) "
                "FROM usageevent WHERE created_at >= %s",
                (started,),
            ).fetchone()
            kids = db.execute("SELECT id FROM agentsession WHERE parent_id = %s", (sid,)).fetchall()
            ids = [sid, *[k[0] for k in kids]]
            tools = db.execute(
                "SELECT count(*), count(*) FILTER (WHERE data->>'status' <> 'ok') FROM agentmessage "
                "WHERE session_id = ANY(%s) AND kind = 'tool'",
                (ids,),
            ).fetchone()
        answers = [m["content"] for m in detail.get("messages", []) if m["kind"] == "assistant" and m["content"]]
        return {
            "wall_s": round(wall, 1),
            "timed_out": timed_out,
            "calls": row[0],
            "prompt_tokens": row[1],
            "completion_tokens": row[2],
            "cached_tokens": row[3],
            "model_s": round(row[4] / 1000, 1),
            "estimated_usage": bool(row[5]),
            "tool_calls": tools[0],
            "tool_errors": tools[1],
            "delegated": len(kids) > 0,
            "answer": answers[-1] if answers else "",
        }


class Dsh:
    name = "dsh"

    def start(self) -> None:
        self.home = WORK / "dsh-home"
        self.home.mkdir(parents=True, exist_ok=True)

    def stop(self) -> None:
        pass

    def run(self, prompt: str, root: Path) -> dict:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(WORK / "dsh-user"),
            "DSH_HOME": str(self.home),
            "DSH_MODEL": MODEL,
            "DSH_PERMISSION_MODE": "workspace-write",
            "DEEPSEEK_API_KEY": api_key(),
        }
        (WORK / "dsh-user").mkdir(parents=True, exist_ok=True)
        t0 = time.monotonic()
        timed_out = False
        try:
            out = subprocess.run(
                [
                    str(SANDBOX / "venv/bin/dsh"),
                    "headless",
                    "--patch",
                    str(HERE / "dsh-no-upload.yml"),
                    "--json",
                    prompt,
                ],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
            )
            stdout = out.stdout
        except subprocess.TimeoutExpired as exc:
            timed_out, stdout = (
                True,
                (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
            )
        wall = time.monotonic() - t0
        return {"wall_s": round(wall, 1), "timed_out": timed_out, **self._from_log(root), "stdout_tail": stdout[-300:]}

    def _from_log(self, root: Path) -> dict:
        """Everything comes from the session log, the harness's own record."""
        logs = sorted(
            (self.home / "sessions").glob(f"*{root.name}*/session-*/session.v*.jsonl*"), key=lambda p: p.stat().st_mtime
        )
        if not logs:
            return {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cached_tokens": 0,
                "uploaded": None,
                "answer": "",
            }
        path = logs[-1]
        text = (
            subprocess.run(["zstd", "-dc", str(path)], capture_output=True, text=True).stdout
            if path.suffix == ".zstd"
            else path.read_text()
        )
        out = dict.fromkeys(
            ("calls", "prompt_tokens", "completion_tokens", "cached_tokens", "tool_calls", "tool_errors"), 0
        )
        out.update(uploaded=False, delegated=False, answer="", model=None)
        for line in text.splitlines():
            e = json.loads(line)
            kind, data = e.get("type", ""), e.get("data") or {}
            if kind == "assistant/message":
                u = data.get("usage") or {}
                out["calls"] += 1
                out["prompt_tokens"] += (
                    u.get("inputTokens", 0) + u.get("cacheReadTokens", 0) + u.get("cacheWriteTokens", 0)
                )
                out["completion_tokens"] += u.get("outputTokens", 0)
                out["cached_tokens"] += u.get("cacheReadTokens", 0)
                parts = (data.get("message") or {}).get("content") or []
                said = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text")
                out["answer"] = said or out["answer"]
                out["model"] = (data.get("message") or {}).get("model") or out["model"]
            elif kind.startswith("session-log-deepseek/delivery"):
                out["uploaded"] = True
            elif kind == "tool/call":
                out["tool_calls"] += 1
                name = data.get("name") or ""
                out["delegated"] = out["delegated"] or ("agent" in name and not name.startswith(("list_", "wait_")))
            elif kind == "tool/result":
                message = data.get("message") or {}
                out["tool_errors"] += bool(
                    message.get("isError") or message.get("is_error") or (data.get("meta") or {}).get("isError")
                )
            elif kind == "request/header":
                out["model"] = ((data.get("header") or {}).get("config") or {}).get("model") or out["model"]
        return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--only", default="", help="edith or dsh")
    ap.add_argument("--tasks", default="", help="comma-separated task names")
    args = ap.parse_args()
    shutil.rmtree(WORK / "workspaces", ignore_errors=True)
    (WORK / "workspaces").mkdir(parents=True, exist_ok=True)
    (HERE / "results").mkdir(exist_ok=True)
    out = HERE / "results" / f"{datetime.now(UTC):%Y%m%d-%H%M%S}.jsonl"
    harnesses = [h for h in (Edith(), Dsh()) if not args.only or h.name == args.only]
    tasks = [t for t in TASKS if not args.tasks or t.name in args.tasks.split(",")]
    for h in harnesses:
        h.start()
    try:
        for run in range(args.runs):
            for task in tasks:
                for h in harnesses:
                    root = WORK / "workspaces" / f"{h.name}-{task.name}-{run}"
                    root.mkdir(parents=True)
                    prepare(task, root)
                    result = h.run(task.prompt, root)
                    if result.get("uploaded"):
                        raise SystemExit("DeepSeek Harness uploaded a session log despite the patch. Stopping.")
                    checks = task.checks(root, result.get("answer", ""))
                    row = {"harness": h.name, "task": task.name, "run": run, "checks": checks, **result}
                    with out.open("a") as f:
                        f.write(json.dumps(row) + "\n")
                    passed = sum(checks.values())
                    print(
                        f"{h.name:6}{task.name:24}{passed}/{len(checks)} {result['wall_s']:7}s "
                        f"prompt={result['prompt_tokens']} cached={result['cached_tokens']} out={result['completion_tokens']} "
                        f"calls={result['calls']}{' TIMEOUT' if result['timed_out'] else ''}",
                        flush=True,
                    )
    finally:
        for h in harnesses:
            h.stop()
    print(out)


if __name__ == "__main__":
    main()
