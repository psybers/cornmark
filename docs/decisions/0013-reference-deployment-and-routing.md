# ADR 0013: Reference deployment topology and same-origin serving

- Status: Accepted; Compose stack and broker smoke verified locally, not yet through the Phase 0 gate.
- Source: [PLAN.md](../../PLAN.md) Phase 0 and sections 2/8; issue [#4 (P00-04)](https://github.com/psybers/cornmark/issues/4); [ADR 0008](0008-deployment.md), [ADR 0009](0009-celery-rabbitmq.md).
- Affected phases: 0; 2 (worker routing/reliability builds on this entry point); 10 (production hardening).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 0 needs development/reference wiring for Django, PostgreSQL, RabbitMQ, Celery, built assets, and private volumes, plus a verifiable real-broker smoke path and same-origin production routing that serves React deep links without intercepting API errors. ADR 0008 left the reverse-proxy/web-server implementation open; ADR 0009 required a real RabbitMQ/Celery smoke task in Phase 0.

## Options considered

- **Dedicated reverse proxy (nginx/Caddy) serving static assets + proxying `/api` and `/admin`.** Standard production shape, but adds a service and config to verify in Phase 0; ADR 0008 already defers full deployment hardening to Phase 10.
- **Django serves the built React app directly** via WhiteNoise (`/static/`) plus a SPA catch-all view, with a JSON-envelope `handler404` for `/api/` misses. Fewer moving parts, fully testable in pytest, and satisfies the Phase 0 gate's "production routing serves React deep links and preserves API 404 responses" requirement. A reverse proxy can still be added in Phase 10 without changing the contract.
- Celery result backend: none selected (per ADR 0009); smoke verification uses worker logs rather than result retrieval.

## Decision

- `docker-compose.yml` at the repo root defines `db` (postgres:17-alpine), `rabbitmq` (rabbitmq:3.13-management, broker port internal-only, management UI on localhost:15672), `web` (gunicorn + WhiteNoise), and `worker` (`celery -A config worker`), with persistent volumes `pgdata`, `rabbitmq-data`, and `private-files`. The broker and database are not published to the host by default.
- `backend/Dockerfile` (repo-root build context) is multi-stage: Node/pnpm builds `frontend/` → `dist`; Python 3.13 + locked `uv sync --frozen --no-dev` installs backend deps; the image carries `/app/frontend-dist` and runs `collectstatic` + gunicorn. The worker reuses the same image with a Celery command.
- Celery app lives in `config/celery.py` (`celery -A config`); broker URL, JSON-only serializers, UTC timezone, and `CELERY_TASK_ALWAYS_EAGER` (tests only) come from `CELERY_*` Django settings. Queue routing/reliability settings remain Phase 2 decisions per ARCHITECTURE.md.
- Same-origin routing: Vite builds emit assets under `/static/` (`base` is `/` in dev, `/static/` on build); `STATICFILES_DIRS` includes `DJANGO_FRONTEND_DIST` (default `frontend/dist`, `/app/frontend-dist` in the image) when present; a catch-all URL pattern excluding `/api/` and `/admin/` serves `index.html`; `handler404` returns the `{code, detail, request_id}` JSON envelope for `/api/` misses and Django's default page otherwise.
- `DJANGO_PRIVATE_FILE_ROOT` (default `backend/private-files/`, gitignored, mounted at `/data/private-files` in Compose) is the private storage root; files are never in the static pipeline.
- The harmless `core.smoke` task (`apps/core/tasks.py`) is the Phase 0 broker smoke payload; `scripts/celery-broker-smoke.sh` dispatches it and verifies the worker logged success.

## Rationale

Django-served static assets keep Phase 0 verifiable without adding an unverified proxy layer, while preserving the same-origin contract and leaving Phase 10 free to put a real reverse proxy in front. Compose pins service images and uses `.env`-provided secrets with `:?` required-variable guards so credentials are never committed. `.dockerignore` excludes `.env`, `.venv`, `node_modules`, and `dist` so host artifacts cannot leak into images (a host `.venv` once produced macOS-absolute shebangs in the Linux image).

## Consequences and tradeoffs

- The reference Compose stack disables secure cookies/SSL redirect via explicit env overrides because it serves plain HTTP on localhost; production TLS remains Phase 10 and the secure defaults still apply when those overrides are absent.
- Docker Compose interpolates `$` in `.env` values; secrets containing `$` must be escaped (`$$`) or regenerated — documented in `.env.example`. Compose passes DB/broker credentials as raw `DB_*`/`AMQP_*` components and Django settings percent-encodes them into `DATABASE_URL`/`CELERY_BROKER_URL`, so passwords may contain URI-reserved characters; explicit `*_URL` variables take precedence outside Compose.
- WhiteNoise uses `CompressedStaticFilesStorage` (not manifest storage) so the admin renders without a prior `collectstatic`; Vite already content-hashes frontend assets.
- The catch-all means any future non-SPA, non-API prefix must be excluded in `config/urls.py`; this is documented at the pattern.
- RabbitMQ credentials are Compose env vars; broker persistence is a named volume. Publisher confirms, redelivery, retries, and worker-loss recovery remain Phase 2 work (ADR 0009).
- Celery beat, a result backend, and external monitoring remain unselected.

## Verification

Local run (2026-11-15, Docker Compose): `docker compose up -d --build` → `migrate`/`check` clean; `GET /api/v1/health/` → 200; `GET /courses/42/exams` → 200 `text/html`; `GET /api/v1/nope/` → 404 JSON envelope; `/static/assets/*.js` → 200; `scripts/celery-broker-smoke.sh` → PASS (`core.smoke` succeeded in worker logs). Automated coverage in `backend/tests/test_spa_routing.py`.
