# Gradely progress

Tracks implementation state per PLAN.md phases and GitHub issues. Commands below were actually run; see DEVELOPMENT.md for the full command register.

## Phase 0 — Repository and reproducible tooling (in progress)

### Completed

- **P00-01 (#1)** — Backend foundation: uv-managed Django 5.2/DRF project in `backend/`, committed `uv.lock`, Python 3.13, custom email-based user model (`apps.accounts.User`) migrated before any other app, initial migration `accounts.0001_initial`, pytest/pytest-django tests for user normalization/uniqueness/superuser/auth, admin restricted to superadmins, secure-cookie defaults outside debug, blank-env-flag handling, Ruff lint+format, strict mypy with django-stubs. ADR [0010](decisions/0010-backend-toolchain-versions.md) records versions/tooling. Numeric point-field capacity deliberately undecided — required before the first schema storing LMS/grading points (ARCHITECTURE.md open decisions).
- **P00-02 (#2)** — Frontend foundation: pnpm-managed Vite + React 19/TypeScript app in `frontend/` with committed `pnpm-lock.yaml`, React Router, Tailwind CSS 4, accessible app shell (skip link, labeled nav, landmarks), shared `LoadingState`/`EmptyState`/`ErrorState` components, `/api` dev proxy to `GRADELY_API_ORIGIN` (default `http://localhost:8000`), Vitest + React Testing Library tests, ESLint flat config, strict `tsc`. ADR [0011](decisions/0011-frontend-toolchain-versions.md) records versions; TypeScript pinned to 5.9.x because typescript-eslint lacks TS 7 support.

- **P00-03 (#3)** — API contract: `/api/v1/` mounted with public `health/` endpoint, authenticated `schema/` + Swagger UI; error envelope `{code, detail, field_errors?, request_id}` via `config.exceptions` (codes incl. `unauthenticated`/`csrf_failed`/`validation_error`/`throttled`, always JSON); `RequestIDMiddleware` (`X-Request-ID`); session auth returns 401 unauthenticated; decimal points serialize as strings; committed `contracts/openapi.json` (true JSON via `--format openapi-json`) with `ErrorEnvelope` component + standard error responses on every operation + generated `frontend/src/api/schema.d.ts` (openapi-typescript 7.13.0) + typed client `src/api/client.ts` (`getHealth`, `apiFetch`, `ApiError`, `ApiErrorBody` derived from generated schema); drift check `scripts/check-api-drift.sh`. ADR [0012](decisions/0012-api-contract-and-types.md).

- **P00-04 (#4)** — Compose + Celery smoke: `docker-compose.yml` (db postgres:17-alpine, rabbitmq:3.13-management, web, worker; volumes `pgdata`/`rabbitmq-data`/`private-files`), multi-stage `backend/Dockerfile` (Node/pnpm frontend build → locked `uv sync --frozen --no-dev` → gunicorn + WhiteNoise), Celery app `config/celery.py` (`celery -A config`), harmless `core.smoke` task, `DJANGO_PRIVATE_FILE_ROOT`/`DJANGO_FRONTEND_DIST`/`CELERY_*` settings, same-origin routing (Vite `base=/static/` on build, SPA catch-all excluding `/api/`+`/admin/`, JSON-envelope `handler404` for API misses), `.dockerignore`, `scripts/celery-broker-smoke.sh`. ADR [0013](decisions/0013-reference-deployment-and-routing.md).

- **P00-05 (#5)** — CI + quality commands: `.github/workflows/ci.yml` with jobs `backend` (ruff check/format, strict mypy, pytest against a postgres:17 service, `manage.py check`), `frontend` (tsc, ESLint, Vitest, build), `contract` (regenerates OpenAPI + TS types, fails on drift), `broker-smoke` (real RabbitMQ service; dispatches `core.smoke`, correlates the task id's success line with a 30s bound), `e2e` (Playwright chromium against the Vite dev server). Playwright entry points: `frontend/playwright.config.ts`, `frontend/e2e/smoke.spec.ts` (shell landmarks, deep link, skip link), `pnpm test:e2e`; Vitest excludes `e2e/`. Test prerequisites documented in DEVELOPMENT.md.

- **P00-06 (#6)** — Docs consolidation: created `README.md` (quick start for dev mode and Compose stack, checks, doc map); reconciled stale claims — AGENTS.md "pre-implementation" intro, DEVELOPMENT.md status/setup-sequence preamble, ARCHITECTURE.md "planned, not existing" layout note, TESTING.md status line (P00-05); `.env.example` now documents the Compose-derived `DB_*`/`AMQP_*` credential components and URL-encoding behavior; `.gitignore` already covers `.env`, `private-files/`, `dist/`, `node_modules/`, Playwright output.

### Verified commands (run 2026-11-15, macOS, uv 0.13.0, Docker)

- `cd backend && uv sync` — resolved and installed locked deps.
- `docker run -d --name gradely-pg -e POSTGRES_USER=gradely -e POSTGRES_PASSWORD=gradely -e POSTGRES_DB=gradely -p 5432:5432 postgres:17-alpine` — interim PostgreSQL for development (Compose service is P00-04).
- `cd backend && DJANGO_DEBUG=1 uv run python manage.py makemigrations && uv run python manage.py migrate && uv run python manage.py check` — migration created/applied, system check clean.
- `cd backend && uv run pytest -q` — 13 passed (user model incl. whitespace-email rejection, admin authorization, production cookie/TLS settings probes). Blank env values fall back to secure production defaults; explicit `0` still overrides.
- Django admin user management is superadmin-only: `UserAdmin` permission methods all require `request.user.is_superuser`, so staff holding user model permissions get 403 on list/add/change/delete. Covered by `apps/accounts/tests/test_admin.py`.
- Session/CSRF cookies are Secure by default when `DJANGO_DEBUG` is off; `DJANGO_SESSION_COOKIE_SECURE`/`DJANGO_CSRF_COOKIE_SECURE`/`DJANGO_SECURE_SSL_REDIRECT` override. Covered by `backend/tests/test_production_settings.py`.
- `cd backend && uv run ruff check . && uv run ruff format --check .` — clean.
- `cd backend && DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .` — no issues (env vars required: django-stubs plugin imports settings).
- `createsuperuser --noinput --email` verified against the dev database.
- `cd frontend && pnpm install` — lockfile install clean (pnpm 12.21.0).
- `./scripts/check-api-drift.sh` — regenerates `contracts/openapi.json` and `frontend/src/api/schema.d.ts`, reports up to date.
- `cd frontend && pnpm typecheck` (`tsc --noEmit`), `pnpm lint` (ESLint), `pnpm test` (Vitest: 7 passed), `pnpm build` (`tsc` + `vite build`) — all clean.
- `pnpm dev` smoke: `/` and a deep link return 200 with `index.html`; `/api/v1/health` proxies toward Django (502 while backend is not running — proxy path verified).
- `cd backend && uv run pytest -q` — 29 passed (adds SPA fallback, API-404 envelope, smoke task, URL-encoding probes).
- `cd frontend && pnpm typecheck && pnpm lint && pnpm test && pnpm build` — clean; build emits assets under `/static/`.
- Compose stack (P00-04, real run): `.env` from `.env.example` with dev-only secrets → `docker compose up -d --build` → `docker compose exec web python manage.py migrate` + `check` clean → `GET /api/v1/health/` 200, `GET /courses/42/exams` 200 `text/html`, `GET /api/v1/nope/` 404 JSON envelope, `/static/assets/*.js` 200 → `./scripts/celery-broker-smoke.sh` PASS (`core.smoke` succeeded via real RabbitMQ + worker). `docker compose down` after verification.
- Incidents fixed during verification: `.dockerignore` added after a host `.venv` leaked macOS-absolute shebangs into the Linux image; `CompressedManifestStaticFilesStorage` replaced with `CompressedStaticFilesStorage` so admin renders without collectstatic; Compose `$` interpolation in `.env` secrets documented; Compose now passes `DB_*`/`AMQP_*` credential components that settings percent-encodes into connection URLs (verified with passwords containing `/ ? # @ : & =` — migrate, health, and broker smoke all pass; `down -v` needed once because Postgres only applies `POSTGRES_PASSWORD` on volume init).
- P00-05 local runs: `cd frontend && pnpm exec playwright install chromium && pnpm test:e2e` — 3 passed (shell landmarks, deep-link SPA render, skip-link focus); `pnpm test`/`typecheck`/`lint`/`build` clean after excluding `e2e/` from Vitest.

### Not yet done / next

- P00-GATE — pending. P00-06 docs consolidation is implemented on branch `p00-06-docs` (PR pending review); it does not complete the gate.
- CI workflow verified: PR #68 run 43778734518 — all 5 jobs green (backend 46s incl. pytest on postgres service, frontend 32s, contract drift 33s, broker-smoke 33s on real RabbitMQ service, e2e 37s/3 Playwright tests). Historical note: the first run failed because `setup-node`'s `cache: pnpm` ran before pnpm was installed; resolved by running `pnpm/action-setup` first (commit `1404f10`).
- CSRF bootstrap/login endpoints are Phase 1 (P01-01); the typed client sends cookies but does not yet send `X-CSRFToken` on unsafe requests.
- `.env` files are not loaded automatically; export variables or use the documented command prefixes. Host-run dev still uses `manage.py runserver` + `pnpm dev`; the Compose stack is the production-style path (ADR 0013).
- Email login lookup is case-sensitive on the stored lowercase value; login normalization belongs to Phase 1 (P01-01).
- The typed client (`src/api/client.ts`) is not yet consumed by any UI; `LoadingState`/`ErrorState` remain unused until feature flows arrive.
