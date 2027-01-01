#!/usr/bin/env python3
"""The feature census (docs/53 Phase 3): data, not feel, for deciding what is core.

    cd backend && uv run python ../scripts/census.py [--calls]

Per feature folder: lines of Python, tools it registers, plugins, its tier (FEATURE.toml), tests that touch it, and
with --calls how many times its tools were called in the last 30 days (from this install's database).
"""

import re
import sys
import tomllib
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
FEATURES = BACKEND / "app" / "features"
TOOL = re.compile(r"@tool\(\s*\n?\s*[\"']([a-z0-9_]+)[\"']")


def calls_by_tool() -> Counter:
    sys.path.insert(0, str(BACKEND))
    from datetime import UTC, datetime, timedelta

    from sqlmodel import Session, select

    from app.foundation.db import engine
    from app.foundation.models import AgentMessage

    since = datetime.now(UTC) - timedelta(days=30)
    with Session(engine) as s:
        rows = s.exec(select(AgentMessage.data).where(AgentMessage.kind == "tool", AgentMessage.created_at >= since)).all()
    return Counter((d or {}).get("name", "?") for d in rows)


def main() -> None:
    calls = calls_by_tool() if "--calls" in sys.argv else None
    tests = "\n".join(p.read_text(errors="ignore") for p in (BACKEND / "tests").rglob("*.py"))
    rows = []
    for folder in sorted(p for p in FEATURES.iterdir() if p.is_dir() and not p.name.startswith("__")):
        py = [p for p in folder.rglob("*.py") if "__pycache__" not in p.parts]
        lines = sum(len(p.read_text(errors="ignore").splitlines()) for p in py)
        tools = sorted({m for p in py for m in TOOL.findall(p.read_text(errors="ignore"))})
        specs = [s for f in folder.rglob("FEATURE.toml") for s in tomllib.loads(f.read_text()).get("plugins", [])]
        tiers = {s.get("tier", "core") for s in specs} or {"-"}
        touched = len(re.findall(rf"app\.features\.{folder.name}\b", tests))
        used = sum(calls[t] for t in tools) if calls is not None else None
        rows.append((folder.name, lines, len(tools), len(specs), "/".join(sorted(tiers)), touched, used))
    head = f"{'feature':14}{'lines':>7}{'tools':>7}{'plugins':>9}{'tier':>11}{'test refs':>11}" + (f"{'calls 30d':>11}" if calls is not None else "")
    print(head)
    for name, lines, tools, plugins, tier, touched, used in sorted(rows, key=lambda r: -r[1]):
        print(f"{name:14}{lines:7}{tools:7}{plugins:9}{tier:>11}{touched:11}" + (f"{used:11}" if used is not None else ""))
    core = sum(r[1] for r in rows if r[4] == "core")
    print(f"\n{len(rows)} features, {sum(r[1] for r in rows):,} lines; core tier {sum(r[4] == 'core' for r in rows)} features, {core:,} lines")


if __name__ == "__main__":
    main()
