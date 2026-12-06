#!/usr/bin/env bash
# Dev launcher: Flask API (auto-reload) + static frontend server.
# Ctrl-C stops both.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
API_DIR="$ROOT/mypb-api"
FRONTEND_DIR="$ROOT/frontend"
FRONTEND_PORT="${FRONTEND_PORT:-8000}"

# --- backend venv ---
if [ ! -d "$API_DIR/.venv" ]; then
  echo "==> creating venv in mypb-api/.venv"
  python3 -m venv "$API_DIR/.venv"
fi
# (re)install when requirements.txt changed since the last install
if [ "$API_DIR/requirements.txt" -nt "$API_DIR/.venv/.requirements-installed" ]; then
  echo "==> installing mypb-api/requirements.txt"
  "$API_DIR/.venv/bin/pip" install -q -r "$API_DIR/requirements.txt"
  touch "$API_DIR/.venv/.requirements-installed"
fi

# --- PostgreSQL (docker compose service `db`) ---
# Dev-only default password, used unless POSTGRES_PASSWORD is set in the
# environment or in .env.
if [ -f "$ROOT/.env" ]; then
  set -a; . "$ROOT/.env"; set +a
fi
export POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-mypb-dev}"
export DATABASE_URL="${DATABASE_URL:-postgresql://mypb:$POSTGRES_PASSWORD@127.0.0.1:${POSTGRES_PORT:-5432}/mypb}"
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  echo "==> starting PostgreSQL (docker compose service db)"
  (cd "$ROOT" && docker compose up -d --wait db)
  (cd "$API_DIR" && .venv/bin/python -m jobs.migrate)
else
  echo "==> WARNING: Docker not running, PostgreSQL not started (jobs need it)" >&2
fi

PIDS=()
cleanup() {
  echo
  echo "==> stopping"
  for pid in "${PIDS[@]}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "==> api on http://127.0.0.1:5000 (debug/auto-reload)"
(cd "$API_DIR" && exec .venv/bin/python app.py) &
PIDS+=($!)

echo "==> frontend on http://127.0.0.1:$FRONTEND_PORT"
(cd "$FRONTEND_DIR" && exec python3 -m http.server "$FRONTEND_PORT") &
PIDS+=($!)

wait
