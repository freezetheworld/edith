#!/usr/bin/env bash
# Install backend and frontend dependencies and create env files without overwriting.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
(cd "$ROOT/backend" && uv sync)
(cd "$ROOT/frontend" && npm install)
(cd "$ROOT/backend" && uv run playwright install chromium)  # the in-app browser
[ -f "$ROOT/backend/.env" ] || cp "$ROOT/backend/.env.example" "$ROOT/backend/.env"
[ -f "$ROOT/frontend/.env.local" ] || cp "$ROOT/frontend/.env.example" "$ROOT/frontend/.env.local"
echo "Setup done. Run: make dev"
