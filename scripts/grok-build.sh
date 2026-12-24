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
