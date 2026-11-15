#!/usr/bin/env bash
# Regenerate the OpenAPI schema and TypeScript types, then fail if the
# committed artifacts differ from what the backend/frontend produce.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

(
  cd backend
  DJANGO_DEBUG=1 uv run python manage.py spectacular \
    --file ../contracts/openapi.json --format openapi-json --validate
)

(
  cd frontend
  pnpm api:types
)

if ! git diff --exit-code -- contracts/openapi.json frontend/src/api/schema.d.ts; then
  echo "API contract drift detected: contracts/openapi.json or" >&2
  echo "frontend/src/api/schema.d.ts is stale. Review and commit the" >&2
  echo "regenerated artifacts." >&2
  exit 1
fi

echo "API contract artifacts are up to date."
