#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
python3 "$ROOT/scripts/bundle-entry.py"
cd "$ROOT/frontend"
if [ -f package-lock.json ]; then
  npm ci
else
  npm install
fi
npm run build
mkdir -p "$ROOT/public"
# Hosts that serve public/ can pick up the built SPA assets.
cp -R "$ROOT/frontend/dist/." "$ROOT/public/"

# A publish can carry a one-time SQLite snapshot. Import it into Postgres
# during the build, then leave the file out of the running app.
SNAPSHOT=""
CLEANUP=""
if [ -f "$ROOT/import-data/malstar.zip" ]; then
  CLEANUP="$(mktemp -d)"
  unzip -q "$ROOT/import-data/malstar.zip" -d "$CLEANUP"
  SNAPSHOT="$CLEANUP/malstar.db"
elif [ -f "$ROOT/import-data/malstar.sqlite" ]; then
  SNAPSHOT="$ROOT/import-data/malstar.sqlite"
elif [ -f "$ROOT/import-data/malstar.db" ]; then
  SNAPSHOT="$ROOT/import-data/malstar.db"
fi
if [ -n "$SNAPSHOT" ]; then
  if [ -z "${DATABASE_URL:-}" ]; then
    echo "A SQLite snapshot is present, but DATABASE_URL is not set." >&2
    exit 1
  fi
  PYTHON=python3
  if [ -x "$ROOT/backend/.venv/bin/python" ]; then
    PYTHON="$ROOT/backend/.venv/bin/python"
  fi
  "$PYTHON" "$ROOT/scripts/import_sqlite.py" "$SNAPSHOT"
fi
if [ -n "$CLEANUP" ]; then
  rm -rf "$CLEANUP"
fi
