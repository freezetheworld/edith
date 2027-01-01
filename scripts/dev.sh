#!/usr/bin/env bash
# Run backend (:4000) and frontend (:3100) together; Ctrl-C stops both.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
API_PORT="${API_PORT:-4000}"
WEB_PORT="${WEB_PORT:-3100}"
export API_PORT WEB_PORT  # devserver.py reads API_PORT from the environment

[ -d "$ROOT/backend/.venv" ] && [ -d "$ROOT/frontend/node_modules" ] || "$ROOT/scripts/setup.sh"

docker compose -f "$ROOT/docker-compose.yml" up -d --wait postgres go2rtc  # database :5433, camera media :1984
set -m  # each job gets its own process group so cleanup reaches every child
pids=()
cleanup() { trap - INT TERM EXIT; for p in "${pids[@]}"; do kill -- -"$p" 2>/dev/null || true; done; wait 2>/dev/null || true; }
trap cleanup INT TERM EXIT

(cd "$ROOT/backend" && exec uv run python devserver.py) &
pids+=($!)
(cd "$ROOT/frontend" && exec npx next dev --port "$WEB_PORT") &
pids+=($!)

echo "Sanctuary: http://localhost:$WEB_PORT  (API docs: http://localhost:$API_PORT/docs)"
wait -n
