#!/usr/bin/env bash
# Phase 0 broker smoke check (ADR 0009): dispatch the harmless core.smoke
# task through the real RabbitMQ broker to the Celery worker and confirm
# the worker logged success. Requires the Compose stack to be running:
#   docker compose up -d --build
# Eager/unit execution does not satisfy this check.
set -euo pipefail

cd "$(dirname "$0")/.."

echo "Dispatching core.smoke via RabbitMQ..."
docker compose exec -T worker celery -A config call core.smoke

# celery call is asynchronous; give the worker a moment, then look for the
# success line in its logs.
sleep 3
if docker compose logs --tail 100 worker 2>&1 | grep -q "core\.smoke.*succeeded"; then
  echo "PASS: core.smoke traversed RabbitMQ and completed in the Celery worker."
else
  echo "FAIL: no 'core.smoke ... succeeded' line in worker logs." >&2
  docker compose logs --tail 50 worker >&2
  exit 1
fi
