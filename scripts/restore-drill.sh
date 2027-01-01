#!/usr/bin/env bash
# Restore drill (docs/53 Phase 1): take a fresh backup from the running EDITH, restore it into a scratch database and a
# scratch vault, compare the counts, and print PASS or FAIL with the time it took. Nothing live is touched.
#   scripts/restore-drill.sh [backup.zip]     (default: download one from http://127.0.0.1:4000)
set -euo pipefail
cd "$(dirname "$0")/.."
start=$(date +%s)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

if [ $# -ge 1 ]; then
  zip="$1"
else
  token="${SANCTUARY_API_TOKEN:-$(sed -n 's/^SANCTUARY_API_TOKEN=//p' backend/.env 2>/dev/null || true)}"
  zip="$work/backup.zip"
  curl -sf -o "$zip" ${token:+-H "Authorization: Bearer $token"} http://127.0.0.1:4000/api/v1/vault/export \
    || { echo "FAIL: could not download a backup (is EDITH running?)"; exit 1; }
fi

live="${SANCTUARY_DATABASE_URL:-$(sed -n 's/^SANCTUARY_DATABASE_URL=//p' backend/.env 2>/dev/null || true)}"
live="${live:-postgresql+psycopg://sanctuary:sanctuary@127.0.0.1:5433/sanctuary}"
server="${live%/*}"
scratch="restore_drill_$$"
psql_url="${server/+psycopg/}"

cd backend
uv run python - "$psql_url" "$scratch" create <<'PY'
import sys, psycopg
with psycopg.connect(sys.argv[1] + "/postgres", autocommit=True) as c:
    c.execute(f'DROP DATABASE IF EXISTS "{sys.argv[2]}"' if sys.argv[3] == "drop" else f'CREATE DATABASE "{sys.argv[2]}"')
PY
cleanup() { uv run python - "$psql_url" "$scratch" drop <<'PY'
import sys, psycopg
with psycopg.connect(sys.argv[1] + "/postgres", autocommit=True) as c:
    c.execute(f'DROP DATABASE IF EXISTS "{sys.argv[2]}" WITH (FORCE)')
PY
rm -rf "$work"; }
trap cleanup EXIT

got=$(SANCTUARY_DATABASE_URL="$server/$scratch" uv run python -m app.foundation.restore "$zip" --vault "$work/vault")
want=$(python3 - "$zip" <<'PY'
import json, sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
chats = json.loads(z.read("conversations.json"))
print(json.dumps({"memories": len(json.loads(z.read("memories.json"))), "chats": len(chats),
                  "messages": sum(len(c["messages"]) for c in chats),
                  "vault_files": sum(1 for n in z.namelist() if n.startswith("vault/") and not n.endswith("/"))}))
PY
)
took=$(( $(date +%s) - start ))
if [ "$(python3 -c "import json,sys;print(json.loads(sys.argv[1])==json.loads(sys.argv[2]))" "$got" "$want")" = True ]; then
  echo "PASS in ${took}s: $got"
else
  echo "FAIL in ${took}s: restored $got, backup holds $want"; exit 1
fi
