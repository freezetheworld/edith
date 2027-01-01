#!/usr/bin/env python3
"""A fake `claude` for the accounts test: `auth login` prints a link and accepts the code GOOD#CODE, `auth status`
reports whether this CLAUDE_CONFIG_DIR (or HOME/.claude) logged in, `auth logout` forgets it. A `-p` turn ends on the
5-hour limit when that folder holds a `limited` file, and answers otherwise."""

import json
import os
import sys
from pathlib import Path

folder = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path(os.environ["HOME"]) / ".claude")
mark = folder / "fake-login"
cmd = sys.argv[1:3]
if cmd == ["auth", "login"]:
    print(
        "Opening browser to sign in…\nIf the browser didn't open, visit:\nhttps://claude.ai/oauth/authorize?state=abc"
    )
    print("Paste code here if prompted > ", end="", flush=True)
    code = sys.stdin.readline().strip()
    if code != "GOOD#CODE":
        print("That doesn't look like the full code. Copy all of it, including the # in the middle.")
        sys.exit(1)
    folder.mkdir(parents=True, exist_ok=True)
    mark.write_text(code)
    print("Login successful.")
elif cmd == ["auth", "status"]:
    on = mark.exists()
    print(json.dumps({"loggedIn": on, "authMethod": "claude.ai" if on else "none", "email": "a@b.c" if on else None}))
elif cmd == ["auth", "logout"]:
    mark.unlink(missing_ok=True)
elif "-p" in sys.argv:
    limited = (folder / "limited").exists()
    text = "You've hit your 5-hour limit · resets 6:40am (UTC)" if limited else f"answered from {folder.name}"
    print(json.dumps({"type": "result", "subtype": "success", "is_error": limited, "result": text, "session_id": "s"}))
