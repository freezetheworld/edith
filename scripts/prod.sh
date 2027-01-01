#!/usr/bin/env bash
# Production-style run: built frontend + uvicorn without reload.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API_PORT="${API_PORT:-4000}"; WEB_PORT="${WEB_PORT:-3100}"
docker compose -f "$ROOT/docker-compose.yml" up -d --wait postgres
(cd "$ROOT/frontend" && npm run build)
set -m
pids=(); cleanup() { trap - INT TERM EXIT; for p in "${pids[@]}"; do kill -- -"$p" 2>/dev/null || true; done; wait 2>/dev/null || true; }
trap cleanup INT TERM EXIT
(cd "$ROOT/backend" && exec uv run uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" --timeout-graceful-shutdown 2) & pids+=($!)
(cd "$ROOT/frontend" && exec npx next start --port "$WEB_PORT") & pids+=($!)
wait -n
