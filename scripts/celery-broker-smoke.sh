#!/usr/bin/env bash
# Phase 0 broker smoke check (ADR 0009): dispatch the harmless core.smoke
# task through the real RabbitMQ broker to the Celery worker and confirm
# THAT task id logged success. Requires the Compose stack to be running:
#   docker compose up -d --build
# Eager/unit execution does not satisfy this check.
set -euo pipefail

cd "$(dirname "$0")/.."

CALL_OUTPUT="$(docker compose exec -T worker celery -A config call core.smoke)"
TASK_ID="$(printf '%s\n' "$CALL_OUTPUT" | grep -oE '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}' | tail -n 1)"
if [[ -z "$TASK_ID" ]]; then
  echo "FAIL: could not parse dispatched task id." >&2
  printf '%s\n' "$CALL_OUTPUT" >&2
  exit 1
fi
echo "Dispatched core.smoke as task $TASK_ID; waiting for worker success..."

# Poll worker logs for THIS task id's success line, bounded by a timeout.
DEADLINE=$((SECONDS + 30))
while (( SECONDS < DEADLINE )); do
  if docker compose logs --tail 200 worker 2>&1 \
      | grep -q "core\.smoke\[$TASK_ID\].*succeeded"; then
    echo "PASS: core.smoke[$TASK_ID] traversed RabbitMQ and completed in the Celery worker."
    exit 0
  fi
  sleep 1
done

echo "FAIL: no 'core.smoke[$TASK_ID] ... succeeded' line within 30s." >&2
docker compose logs --tail 50 worker >&2
exit 1
