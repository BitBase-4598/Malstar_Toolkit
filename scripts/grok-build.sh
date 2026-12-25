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
if [ -f "$ROOT/import-data/malstar.db" ]; then
  if [ -z "${DATABASE_URL:-}" ]; then
    echo "import-data/malstar.db is present, but DATABASE_URL is not set." >&2
    exit 1
  fi
  python3 "$ROOT/scripts/import_sqlite.py" "$ROOT/import-data/malstar.db"
fi
