#!/usr/bin/env bash
# docs/53 Phase 9: everything EDITH is, in open formats (vault Markdown, memories.json, conversations.json), as one zip.
#   scripts/export.sh [out-dir]       (default ./backups; EDITH must be running)
set -euo pipefail
cd "$(dirname "$0")/.."
out="${1:-backups}"
token="${SANCTUARY_API_TOKEN:-$(sed -n 's/^SANCTUARY_API_TOKEN=//p' backend/.env 2>/dev/null || true)}"
mkdir -p "$out"
curl -sf -OJ --output-dir "$out" ${token:+-H "Authorization: Bearer $token"} http://127.0.0.1:4000/api/v1/vault/export
ls -1t "$out" | head -1
