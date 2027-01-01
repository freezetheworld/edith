#!/usr/bin/env python3
"""A fake Claude Code CLI for the engine tests. It records its argv and times next to itself and prints real-shaped
stream-json. With `--input-format stream-json` (a chat's live process, docs/50) it answers one turn per user message
on stdin, reports a running total cost like the real CLI, and honours the interrupt control request; a task that says
"slow" starts a child in its process group so a kill can be checked. Without it, it is a one-shot `-p <prompt>` run."""

import json
import os
import queue
import subprocess
import sys
import threading
import time

args = sys.argv[1:]
here = os.path.abspath(__file__)
log = os.path.splitext(here)[0] + ".argv"
child_file = os.path.splitext(here)[0] + ".child"


def record(event: str, **extra) -> None:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"event": event, "args": args, "t": time.time(), "pid": os.getpid(), **extra}) + "\n")


def value(flag: str) -> str:
    return args[args.index(flag) + 1] if flag in args else ""


def emit(data: dict) -> None:
    print(json.dumps(data), flush=True)


session = value("--session-id") or value("--resume") or "fake-session"


def answer(prompt: str, total: float, interrupted=lambda: False) -> tuple[str, bool]:
    emit({"type": "system", "subtype": "init", "model": "fake-claude", "session_id": session, "slash_commands": ["compact", "fake"]})
    delta = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": f"working on {prompt}"}}
    emit({"type": "stream_event", "event": delta})
    time.sleep(0.3)
    if "slow" in prompt:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        with open(child_file, "w", encoding="utf-8") as handle:
            handle.write(str(child.pid))
        deadline = time.time() + 120
        while time.time() < deadline:
            if interrupted():
                child.kill()
                return "", True
            time.sleep(0.05)
    return f"done: {prompt}", False


if "--input-format" not in args:  # one-shot
    prompt = value("-p")
    record("start")
    text, _ = answer(prompt, 0.02)
    emit({"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": 0.02, "duration_ms": 5, "session_id": session})
    record("end")
    sys.exit(0)

record("proc")
inbox: queue.Queue = queue.Queue()
stop_flag = threading.Event()


def read_stdin() -> None:
    for line in sys.stdin:
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if data.get("type") == "control_request" and (data.get("request") or {}).get("subtype") == "interrupt":
            stop_flag.set()
            emit({"type": "control_response", "response": {"subtype": "success", "request_id": data.get("request_id")}})
        else:
            inbox.put(data)
    inbox.put(None)


threading.Thread(target=read_stdin, daemon=True).start()
total = 0.0
while (message := inbox.get()) is not None:
    content = message["message"]["content"]
    prompt = content if isinstance(content, str) else next(b["text"] for b in content if b.get("type") == "text")
    images = 0 if isinstance(content, str) else sum(1 for b in content if b.get("type") == "image")
    stop_flag.clear()
    record("start", prompt=prompt, images=images)
    text, was_interrupted = answer(prompt, total, stop_flag.is_set)
    total += 0.02
    if was_interrupted:
        emit({"type": "result", "subtype": "error_during_execution", "is_error": True, "total_cost_usd": total, "session_id": session})
    else:
        emit({"type": "result", "subtype": "success", "is_error": False, "result": text, "total_cost_usd": total, "duration_ms": 5, "session_id": session})
    record("end", prompt=prompt)
