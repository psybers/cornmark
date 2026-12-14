#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: ./regenerate-screenshots.sh [pnpm screenshots arguments...]

Regenerate CornMark's bundled help/landing-page screenshots against canonical
demo data. The script:
  1. loads .env, if present
  2. verifies the configured database is local
  3. runs migrations and reset_demo (this deletes demo-owned data and flushes sessions)
  4. starts a private demo backend on 127.0.0.1:10880
  5. runs frontend/scripts/capture-screenshots.mjs through pnpm screenshots
  6. stops the backend when finished

Examples:
  ./regenerate-screenshots.sh
  ./regenerate-screenshots.sh --filter verify

--list is passed through without resetting demo data or starting the backend.

Environment overrides:
  CORNMARK_SCREENSHOT_BACKEND_PORT   default 10880
  CORNMARK_SCREENSHOT_FRONTEND_PORT  default 15173
EOF
}

if [[ ${1:-} == "-h" || ${1:-} == "--help" ]]; then
  usage
  exit 0
fi

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd "$ROOT_DIR"

for arg in "$@"; do
  if [[ $arg == "--list" ]]; then
    (cd frontend && pnpm screenshots -- "$@")
    exit
  fi
done

if [[ -f .env ]]; then
  set -a
  . ./.env
  set +a
fi

BACKEND_PORT=${CORNMARK_SCREENSHOT_BACKEND_PORT:-10880}
FRONTEND_PORT=${CORNMARK_SCREENSHOT_FRONTEND_PORT:-15173}
BACKEND_ORIGIN="http://127.0.0.1:${BACKEND_PORT}"
SCREENSHOT_BASE_URL="http://localhost:${FRONTEND_PORT}"

for port_name in BACKEND_PORT FRONTEND_PORT; do
  port=${!port_name}
  if ! [[ $port =~ ^[0-9]+$ ]] || ((port < 1 || port > 65535)); then
    echo "error: ${port_name} must be a TCP port number, got '${port}'" >&2
    exit 2
  fi
done

port_in_use() {
  local port=$1
  (exec 3<>"/dev/tcp/127.0.0.1/${port}") 2>/dev/null
}

if port_in_use "$BACKEND_PORT"; then
  echo "error: backend port ${BACKEND_PORT} is already in use" >&2
  exit 1
fi
if port_in_use "$FRONTEND_PORT"; then
  echo "error: frontend screenshot port ${FRONTEND_PORT} is already in use" >&2
  exit 1
fi

export DJANGO_DEBUG=1
export CORNMARK_DEMO_MODE=1

echo "==> Checking demo database target"
(
  cd backend
  uv run python - <<'PY'
import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.conf import settings
from apps.lms.management.commands._demo_base import _LOCAL_DB_HOSTS

host = settings.DATABASES["default"].get("HOST") or ""
if host not in _LOCAL_DB_HOSTS:
    raise SystemExit(f"refusing to migrate/reset non-local database host {host!r}")
PY
)

echo "==> Applying migrations"
(cd backend && uv run python manage.py migrate --noinput)

echo "==> Resetting demo data"
(cd backend && uv run python manage.py reset_demo)

backend_log=$(mktemp "${TMPDIR:-/tmp}/cornmark-screenshot-backend.XXXXXX")
backend_pid=""
cleanup() {
  if [[ -n $backend_pid ]] && kill -0 "$backend_pid" 2>/dev/null; then
    kill "$backend_pid" 2>/dev/null || true
    wait "$backend_pid" 2>/dev/null || true
  fi
  rm -f "$backend_log"
}
trap cleanup EXIT

echo "==> Starting demo backend at ${BACKEND_ORIGIN}"
(
  cd backend
  exec uv run python manage.py runserver "127.0.0.1:${BACKEND_PORT}" --noreload
) >"$backend_log" 2>&1 &
backend_pid=$!

backend_ready=0
for ((attempt = 0; attempt < 120; attempt++)); do
  if curl -fsS -o /dev/null "${BACKEND_ORIGIN}/api/v1/auth/csrf/" 2>/dev/null; then
    backend_ready=1
    break
  fi
  if ! kill -0 "$backend_pid" 2>/dev/null; then
    echo "error: demo backend exited before becoming ready; log follows" >&2
    cat "$backend_log" >&2
    exit 1
  fi
  sleep 0.5
done

if ((backend_ready == 0)); then
  echo "error: timed out waiting for demo backend; log follows" >&2
  cat "$backend_log" >&2
  exit 1
fi

echo "==> Capturing screenshots through ${SCREENSHOT_BASE_URL}"
(
  cd frontend
  CORNMARK_API_ORIGIN="$BACKEND_ORIGIN" \
  CORNMARK_SCREENSHOT_BASE_URL="$SCREENSHOT_BASE_URL" \
  pnpm screenshots -- "$@"
)

echo "==> Screenshot regeneration complete"
