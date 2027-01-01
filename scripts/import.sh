#!/usr/bin/env bash
# docs/53 Phase 9: bring an export back into a fresh install (an empty database; it refuses one in use).
#   scripts/import.sh backup.zip [--vault DIR]
set -euo pipefail
[ $# -ge 1 ] || { echo "usage: scripts/import.sh backup.zip [--vault DIR]"; exit 1; }
zip="$(realpath "$1")"; shift
cd "$(dirname "$0")/../backend"
uv run python -m app.foundation.restore "$zip" "$@"
