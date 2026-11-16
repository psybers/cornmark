# Gradely progress

Tracks implementation state per PLAN.md phases and GitHub issues. Commands below were actually run; see DEVELOPMENT.md for the full command register.

## Phase 0 — Repository and reproducible tooling (complete — gate passed, issue #7 closed via PR #70)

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

- **P00-GATE (#7)** — Fresh-checkout acceptance verification run 2026-11-16 on a clean `git clone` of `main` (`79ae041`) at `/tmp/gradely-gate`, following README.md/DEVELOPMENT.md exactly. **Two real defects found and fixed on this branch:** (1) exporting `.env.example` crashed settings import — blank `DJANGO_SESSION_COOKIE_AGE=` hit `int('')`; fixed with an `_env_int` helper treating blank as unset plus subprocess probe tests (`5f1f490`). (2) `manage.py migrate` warned that `accounts` had unreflected changes — `0001_initial` stored `ordering` as a list vs the model's tuple, so the autodetector perpetually flagged `AlterModelOptions`; committed the generated `0002_alter_user_options` (`76d284c`), `makemigrations --check` now clean. All gate commands below passed on the fixed tree.

### Gate evidence (fresh clone, 2026-11-16, macOS, Docker)

- `git clone` → `cd backend && uv sync` — locked deps installed clean.
- `cp .env.example .env`, filled `DJANGO_SECRET_KEY`/`POSTGRES_PASSWORD`/`RABBITMQ_DEFAULT_PASS` with generated dev-only values, `set -a; . ../.env; set +a` → `DJANGO_DEBUG=1 uv run python manage.py migrate` — all migrations applied, no warnings; `manage.py check` — 0 issues.
- `DJANGO_DEBUG=1 uv run python manage.py runserver` — `GET /api/v1/health/` → 200 `{"status":"ok"}` (`/` is 404 in dev mode by design; the SPA is served by Vite/Compose).
- `cd frontend && pnpm install --frozen-lockfile` — clean; `pnpm typecheck`, `pnpm lint`, `pnpm test` (7 passed), `pnpm build`, `pnpm exec playwright install chromium && pnpm test:e2e` (3 passed — shell landmarks, deep-link SPA render, skip-link focus; Playwright drives the Vite dev server, covering the dev-command requirement).
- `./scripts/check-api-drift.sh` — "API contract artifacts are up to date".
- `docker compose up -d --build` (fresh project volumes) → `docker compose exec web python manage.py migrate` + `check` clean → `GET /` 200 `text/html`, `GET /courses/42/exams` 200 `text/html` (SPA deep link), `GET /api/v1/nope/` 404 JSON error envelope, `GET /api/v1/health/` 200, hashed `/static/assets/*.js` 200 → `./scripts/celery-broker-smoke.sh` PASS (`core.smoke[129c092a-…]` traversed real RabbitMQ and completed in the worker) → `docker compose down`.
- Secrets/generated-data audit: `git ls-files` shows only `.env.example` among env/private/generated patterns; no `.env`, `private-files/`, `node_modules/`, `.venv`, `dist/`, or Playwright output is tracked.
- Backend suite on the gate branch: `uv run pytest -q` — 31 passed; `ruff check`/`ruff format --check` clean; strict `mypy` clean.

### Phase 0 — completion notes

- P00-GATE — passed; issue #7 closed after PR #70 merged. Phase 0 complete.
- P01-01 (#8) merged via PR #71; P01-02 (#9) via PR #72; P01-03 (#10) implemented on branch `p01-03-fake-lms`. Remaining Phase 1 work: guarded demo seed/reset commands (P01-04).
- CI workflow verified: PR #68 run 43778734518 — all 5 jobs green (backend 46s incl. pytest on postgres service, frontend 32s, contract drift 33s, broker-smoke 33s on real RabbitMQ service, e2e 37s/3 Playwright tests). Historical note: the first run failed because `setup-node`'s `cache: pnpm` ran before pnpm was installed; resolved by running `pnpm/action-setup` first (commit `1404f10`).
- CSRF bootstrap/login/logout/me endpoints landed in P01-01 (Phase 1 section below); the typed client sends `X-CSRFToken` on unsafe requests.
- `.env` files are not loaded automatically; export variables or use the documented command prefixes. Host-run dev still uses `manage.py runserver` + `pnpm dev`; the Compose stack is the production-style path (ADR 0013).
- Email login lookup is now normalized (strip + lowercase) in P01-01.
- `LoadingState`/`ErrorState` remain available for feature flows; the typed client is consumed by the login page and account menu.

## Phase 1 — Authentication, course authorization, and offline fixtures (complete — gate passed via #12)

### Completed

- **P01-01 (#8)** — Authentication and sessions (ADR 0003): `/api/v1/auth/` endpoints — `GET csrf/` bootstrap (cookie + token), `POST login/` (email normalized, Argon2id hashing, per-IP throttle `DJANGO_LOGIN_THROTTLE_RATE` default `10/min` → 429 `throttled`), `POST logout/` (session flush → revocation), `GET me/`. Explicit `SessionAuthentication.enforce_csrf` on the unauthenticated login endpoint (DRF exempts APIViews from CsrfViewMiddleware); `CSRF_FAILURE_VIEW` returns the JSON `csrf_failed` envelope for API paths. Current-user serializer emits opaque string IDs. Typed client caches the CSRF token, sends `X-CSRFToken` on unsafe requests, retries once on `csrf_failed`, and refetches after login (Django rotates the token on session-key cycle — verified live). React: `/login` page (accessible form, API error display) and `AccountMenu` in the shell (user display + logout, log-in link when unauthenticated). Session lifetime `DJANGO_SESSION_COOKIE_AGE` (8h default) and throttle rate recorded in `.env.example`/DEVELOPMENT.md; superadmin bootstrap and `changepassword` reset handoff documented.

- **P01-02 (#9)** — Course membership and authorization: new `apps/courses` app with `Course`/`CourseMember` (unique `(course, user)`, instructor/TA role on membership only — staff/superuser flags grant no bypass). Endpoints: `GET /api/v1/courses/` (member-scoped list with caller role, paginated), `GET /courses/{id}/` (404 for non-members — no existence leak), `GET|POST /courses/{id}/members/` (any member reads; instructor adds **existing** users by normalized email only — unknown email → 400 `field_errors.email`, duplicate → 409 `conflict` via new `ConflictError`), `PATCH|DELETE /courses/{id}/members/{member_id}/` (instructor only; role change/removal). Final-instructor removal/demotion → 409, serialized with `select_for_update` on the course row. TA mutations → 403 `permission_denied`; unrelated users/superadmin/staff-flag → 404 or empty list. Membership mutations go through `apps/courses/services.py` so future commands share the invariants; `CourseMemberAdmin` is read-only so Django admin cannot bypass the final-instructor guard. Shared `backend/conftest.py` clears caches between tests (login throttle is IP-keyed).

- **P01-03 (#10)** — Fake LMS seam and fixtures: new `apps/lms` app. `adapter.py` defines the typed `LMSAdapter` protocol bound to a `connection_id` at construction, with course/assignment-scoped calls (`list_submissions(course_id, assignment_id, …)`, `get_file(course_id, …)`, `update_grade(course_id, …)`) because provider external IDs are not globally unique; normalized frozen dataclasses carry provider/external IDs, attempt, timestamps, Decimal point values (no float drift), and typed errors (`LMSAuthError`/`LMSNotFoundError`/`LMSRateLimitError`/`LMSProviderError`). `fake.py` `FakeLMSAdapter` serves `fixtures.py` deterministically with no network; `update_grade` records payloads only. `pdf_fixtures.py` generates real multi-page PDF 1.4 bytes with correct xref tables (verified by rendering with Ghostscript — no PDF library selected; that open decision remains for Phase 3 processing). Fixture dataset covers: 3-page exam scan, graded zero, two-file submission, replacement attempt (v1 superseded by v2), pending and fully-missing submissions, 6 synthetic learners with SIS IDs (provider records only — no login identity), staff provider identities, deterministic `LOGIN_IDENTITIES` spec for the seed command, and `IMPORT_ERROR_FIXTURES` specs (unsupported type, encrypted, oversized) pending Phase 2 import schemas.

- **P01-04 (#11)** — Guarded demo seed/reset and persisted fixture data: `GRADELY_DEMO_MODE` setting (`settings.DEMO_MODE`, off by default; documented in `.env.example`). New `apps/lms` models materializing the PLAN.md §3 import subset — `LmsConnection` (owner/provider/base_url/status; token fields deferred to Phase 2), `Student`, `Enrollment`, `Assignment`, `Submission` (unique per assignment+enrollment, missing/submitted/excluded), `SubmissionVersion` (immutable attempts, canvas/uploaded-exam source), `SubmissionFile` (private `object_key` under `PRIVATE_FILE_ROOT`, SHA-256, size) — all point fields `DecimalField(max_digits=8, decimal_places=2)` per [ADR 0014](decisions/0014-decimal-point-capacity.md). `Course` gained nullable `lms_connection` + `external_course_id` with a partial unique constraint (courses.0002; lms.0001 dependency hand-adjusted to avoid a circular migration). `apps/lms/demo.py` + `seed_demo`/`reset_demo` commands: seed creates the two fixture login users (documented password `gradely-demo`, `--password` override), fake connection, both provider-mirrored courses with instructor/TA memberships, 6 roster students, 7 enrollments, 2 assignments, 7 logical submissions (incl. graded zero, two-file, replacement attempt, pending→missing, fully-missing), 7 versions, and 7 private PDFs; fully idempotent. Reset deletes only demo-owned rows (fake-connection graph + fixture users + `demo/` file tree), flushes all sessions, and reseeds — non-demo data preserved. Both commands raise `CommandError` unless `DEMO_MODE` is set, `DEBUG` is on, **and** the configured database host is local — a stray `GRADELY_DEMO_MODE=1` in production cannot unlock seed/reset (review follow-ups); demo accounts use normal session/CSRF/authorization (no bypass). Live-write refusal is structural: the only write path (`FakeLMSAdapter.update_grade`) records payloads and Phase 1 has no live LMS client; `DEMO_MODE` must never be enabled where live writes are possible (documented).

### Verified commands (run 2026-11-16, macOS)

- `cd backend && uv run pytest -q` — 43 passed (14 new auth tests: CSRF bootstrap, login success/normalization/401, CSRF rejection on login, logout revocation, expired session, throttle 429, Argon2id, inactive user).
- `uv run ruff check .` / `ruff format --check .` — clean; `DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .` — no issues (31 files).
- `manage.py spectacular --file ../contracts/openapi.json --format openapi-json --validate` — 0 errors; `pnpm api:types` regenerated `schema.d.ts` (drift check passes once artifacts are committed).
- `cd frontend && pnpm typecheck && pnpm lint && pnpm test` (12 passed: CSRF token fetch/header, csrf_failed retry, login page success/error) `&& pnpm build && pnpm test:e2e` (3 Playwright tests pass).
- Live smoke (`runserver` + curl, dev DB): `GET auth/csrf/` → token+cookie; login without token → 403 `csrf_failed` envelope; login with token (mixed-case email) → 200 user JSON; `GET auth/me/` → 200; logout with the **pre-login** token → 403 (Django rotates CSRF on login — confirmed); fresh token → logout 204; `me/` → 401 `unauthenticated`.

### Verified commands — P01-02 (run 2026-11-16, macOS)

- `cd backend && uv run pytest -q` — 63 passed (20 course tests: scoped list/detail, member reads, add/change/remove, TA/outsider/staff/superuser denial, CSRF on mutations, final-instructor guard, read-only admin).
- `uv run ruff check .` / `ruff format --check .` — clean; `DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .` — no issues (41 files).
- `manage.py spectacular --file ../contracts/openapi.json --format openapi-json --validate` — 0 errors; `schema.d.ts` regenerated; `./scripts/check-api-drift.sh` clean after commit.
- Live smoke (`runserver` + curl): instructor login → `GET courses/` → own course with `role`; `GET members/` → both members; TA login → `POST members/` → 403 `permission_denied` envelope. Smoke data removed afterward.

### Verified commands — P01-03 (run 2026-11-16, macOS)

- `cd backend && uv run pytest -q` — 76 passed (13 fake-adapter tests: protocol conformance, determinism, pagination, all submission scenarios, Decimal point values, course-scoped ambiguous IDs, PDF validity/page counts, learner/login separation, failure injection, grade-payload recording).
- `uv run ruff check .` / `ruff format --check .` — clean; strict `mypy` — no issues (50 files).
- `gs -o /dev/null -sDEVICE=nullpage` on a generated fixture PDF — all 3 pages rendered successfully.

### Verified commands — P01-04 (run 2026-11-16, macOS)

- `cd backend && uv run pytest -q` — 86 passed (10 demo tests: demo-mode refusal for both commands, production refusal with `DEMO_MODE=True, DEBUG=False`, remote-database refusal with `DEMO_MODE=True, DEBUG=True` + non-local `DATABASES` host, full fixture materialization incl. file bytes/SHA-256 under an isolated `PRIVATE_FILE_ROOT`, idempotent reseed, custom password, scoped reset preserving non-demo rows, session flush → 401, real CSRF login + course list for instructor and TA roles).
- `uv run ruff check .` / `ruff format --check .` — clean; `DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .` — no issues (58 files).
- `./scripts/check-api-drift.sh` — "API contract artifacts are up to date" (no API surface changed; Course serializer fields are explicit).
- `manage.py makemigrations --check --dry-run` — no changes; `manage.py migrate` applied `lms.0001_initial` + `courses.0002` cleanly on the dev database.
- Live smoke (dev DB + `runserver`): `seed_demo` without `GRADELY_DEMO_MODE` → `CommandError`; with flag → seed/seed/reset all report users 2, courses 2, memberships 4, students 6, enrollments 7, assignments 2, submissions 7, files 7; 7 PDFs under `backend/private-files/demo/`; curl CSRF → login `instructor@demo.gradely.test`/`gradely-demo` → 200; `GET /api/v1/courses/` → both demo courses with `role: instructor`; `seed_demo` with `DATABASE_URL` pointing at a non-local host (demo mode + debug on) → `CommandError` before any connection.

### Phase 1 gate evidence

- Instructor/TA login and logout across React and Django; expired/revoked sessions fail — P01-01 tests, live smoke, and the live-backend Playwright spec `frontend/e2e/demo-login.spec.ts` (see gate run below).
- Missing/invalid CSRF rejected on unsafe endpoints incl. login; session IDs never in API bodies — P01-01 tests (`sessionid` absence also asserted in the P01-04 API test).
- Only Django superadmin creates users; no signup/invitations — P01-01 admin/API tests.
- TA cannot change membership; unrelated user cannot read course data — P01-02 tests (403/404 paths).
- Documented reset reproduces fixture identities/data without network — `reset_demo` + DEVELOPMENT.md/README demo steps; verified above.

### Phase 1 gate run — P01-GATE (#12) (run 2026-11-16, macOS, branch `p01-gate` at merged main `3fbab1f`)

Full acceptance workflow re-run end to end; every command below was actually executed.

- `cd backend && uv sync --frozen && uv run pytest -q` — **86 passed** (includes auth/session/CSRF/throttle, course authorization, fake-adapter, and demo seed/reset suites).
- `uv run ruff check .` / `uv run ruff format --check .` — clean; `DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .` — no issues (58 files); `manage.py check` — 0 issues; `makemigrations --check --dry-run` — no changes.
- `cd frontend && pnpm install --frozen-lockfile && pnpm typecheck && pnpm lint && pnpm test` — **15 passed**; `pnpm build` clean; `pnpm test:e2e` — **3 Playwright tests passed** (Vite proxy 502 noise expected with no backend running).
- Browser evidence — React↔Django login/logout (new `frontend/e2e/demo-login.spec.ts`, gated on `GRADELY_E2E_LIVE=1` so CI's backend-less e2e job skips it): with `runserver` on :8000 serving the seeded demo DB and `pnpm dev` on :5173, `GRADELY_E2E_LIVE=1 pnpm exec playwright test e2e/demo-login.spec.ts` → **3 passed**: instructor and TA each log in through the real `/login` form (account menu shows their name), `GET /api/v1/auth/me/` through the Vite proxy returns 200 with their email, Log out navigates to `/login` and `me/` then returns **401** (server-side revocation, not just hidden UI); a wrong-password attempt stays on `/login` with a visible `role=alert` error. Without `GRADELY_E2E_LIVE` the spec reports 3 skipped.
- `./scripts/check-api-drift.sh` — "API contract artifacts are up to date".
- Demo workflow (dev DB, `manage.py migrate` clean — no pending migrations): `seed_demo` and `reset_demo` under `GRADELY_DEMO_MODE=1` both report users 2 / courses 2 / memberships 4 / students 6 / enrollments 7 / assignments 2 / submissions 7 / files 7; documented reset reproduces identical fixture identities without network access.
- Live API smoke (`runserver` + curl, cookie jars per client):
  - `POST auth/login/` without CSRF token → **403 `csrf_failed`** envelope.
  - Instructor login with mixed-case email + fresh token → 200 user JSON (no `sessionid` in body); `GET auth/me/` → 200; `GET courses/` → both demo courses with `role: instructor`.
  - TA login → courses list shows `role: ta` on both courses; `POST courses/{id}/members/` with valid CSRF → **403 `permission_denied`**.
  - `POST auth/logout/` → 204; subsequent `GET auth/me/` → **401 `unauthenticated`** (session revoked server-side).
  - Temporary non-member user (`gate-outsider@example.com`, created then deleted after the check): `GET courses/` → empty list; `GET courses/{id}/` → **404** (no existence leak).
  - `POST auth/register/` → **404** — no public signup/account-creation endpoint exists.
- Unrun checks: none for the Phase 1 gate scope. Live Canvas/OCR verification is out of Phase 1 scope (Phase 2+).
- Blockers: none. Next task: Phase 2 (P02-01, LMS connection/jobs/submission import) per PLAN.md §6.

### Not yet done / next

- Phase 1 complete and gate-verified. Next: Phase 2 (LMS connection, jobs, submission import) per PLAN.md §6 — builds on the `apps.lms` models/adapter seam and extends demo fixtures per TESTING.md.

## Phase 2 — LMS connections and submission import (in progress)

### Completed

- **P02-01 (#13)** — Normalized Canvas adapter and secure connection lifecycle: `CanvasAdapter` (`apps/lms/canvas.py`) implements the `LMSAdapter` protocol over the Canvas REST API via httpx — typed error mapping (401/403→`LMSAuthError`, 404→`LMSNotFoundError`, 429→`LMSRateLimitError`, other→`LMSProviderError`), Link-header/heuristic pagination, roster mapping from enrollments (deduped, role-mapped), submission/file mapping with a file-id→download-URL cache for `get_file`, and `update_grade` refused under `DEMO_MODE`. `validate_base_url` requires https + host in `GRADELY_LMS_ALLOWED_HOSTS` + resolution to public addresses only (loopback/private/link-local/reserved/unspecified rejected per PLAN.md, fail-closed on DNS errors), with requests IP-bound to the validated addresses (Host header + TLS SNI preserved) to close the DNS-rebinding window; every download URL and redirect hop is re-validated the same way and downloads carry no Authorization header. `apps/lms/crypto.py` Fernet-encrypts tokens into `LmsConnection.credentials_encrypted` (`GRADELY_LMS_TOKEN_KEY`, `key_version` column); `apps/lms/registry.py` builds adapters per connection; `apps/lms/services.py` owns create/update/delete/designate rules — synchronous `get_self()` verification maps to `status` active/revoked/error, duplicate (owner,provider,base_url) → 409, delete refused while courses are designated (`Course.lms_connection` now `PROTECT`), and `designate_course_connection` enforces instructor-of-course actor + instructor-owner connection + explicit `replace=True` for swaps. New endpoints `GET/POST /api/v1/lms/connections/`, `GET/PATCH/DELETE /api/v1/lms/connections/<id>/` (owner-scoped, token write-only). ADRs [0015](decisions/0015-upstream-point-precision.md) (reject >2-decimal provider points per item via `ensure_point_precision`) and [0016](decisions/0016-lms-credential-storage.md) (credential storage, host validation, lifecycle).

### Verified commands — P02-01 (run 2026-11-16, macOS)

- `cd backend && uv run pytest -q` — **153 passed** (67 new: crypto roundtrip/key failures, Canvas adapter via `httpx.MockTransport` — identity, error mapping, pagination, roster dedupe/roles, submission/file mapping, download without auth header, unapproved-URL and redirect refusal, approved redirect, grade payload, demo-mode write refusal, point-precision boundary, non-public destination rejection for IP literals/hostnames resolving private/mixed/unresolvable, IP-bound requests preserving Host header + TLS SNI; connection API — owner scoping/404s, fake+canvas create, encryption-at-rest assertions, revoked/active status transitions, demo refusal, delete 409, designation rules).
- `uv run ruff check .` / `ruff format --check .` — clean; `DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .` — no issues (67 files); `manage.py check` — 0 issues; `makemigrations --check --dry-run` — no changes.
- `./scripts/check-api-drift.sh` — regenerated `contracts/openapi.json` + `frontend/src/api/schema.d.ts` with the new `lms/connections` paths (passes once committed, per script design); re-run after commit reports artifacts up to date.
- `cd frontend && pnpm typecheck` — clean (generated `schema.d.ts` typechecks; no other frontend changes, so lint/vitest/build/e2e not re-run).
- Unrun checks: **live Canvas verification** — no authorized test-course credentials exist; all Canvas behavior is covered by mocked-transport tests only (recorded honestly per AGENTS.md). Celery/RabbitMQ job tests are P02-02 scope.
- Blockers: none. Next task: P02-02 (#14) jobs infrastructure per PLAN.md §6.

### Completed — P02-02 (#14) durable job tracking and RabbitMQ delivery (branch `p02-02-jobs`)

- **`apps/jobs`** — `Job`/`JobItem` models are authoritative for status, progress, attempts, cancellation, and sanitized outcomes; `dispatch_pending` is the persisted dispatch intent a sweeper recovers. Partial unique constraint on `dedup_key` for active jobs; `(job, key)` unique per item. ADR [0017](decisions/0017-job-dispatch-and-recovery.md) records dispatch recovery, acknowledgment/redelivery, routing/concurrency, and retry decisions.
- **Services** (`services.py`) — `create_job` validates the kind against `apps/jobs/registry.py`, dedups active jobs idempotently (returns existing, 200 vs 201 at the API), and publishes `jobs.run_job.delay(job_id)` via `transaction.on_commit` (ID-only payload); publish failure is logged and leaves `dispatch_pending` for recovery. `request_cancel` flips active jobs to `cancelled` (409 on terminal).
- **Worker** (`tasks.py`) — `run_job` (`acks_late`, `reject_on_worker_lost`) clears dispatch intent under `select_for_update`, transitions pending→running, then processes `JobItem`s in order: per-item row lock, terminal-status skip (duplicate/redelivery safe), attempt counting, sanitized per-item errors, progress updates, cancellation checked between units (remaining pending items → `skipped`). No transaction spans handler execution. `sweep_dispatch` republishes `pending` jobs with `dispatch_pending` older than a 60s grace; runs every 30s via `CELERY_BEAT_SCHEDULE`.
- **API** — course-scoped `GET/POST /api/v1/courses/<id>/jobs/` (list any member; create instructor-only), `GET .../jobs/<id>/` (detail incl. items), `POST .../jobs/<id>/cancel/` (instructor-only). Non-members get 404; serializers expose status/progress/errors only. OpenAPI + `schema.d.ts` regenerated.
- **Config/deploy** — `CELERY_TASK_ROUTES` sends `jobs.*` to the `sync` queue; `heavy` queue declared for Phase 3 PDF/OCR; persistent delivery mode; prefetch=1; durable queues via kombu `Queue` declarations; worker `-Q sync,celery`; new `beat` Compose service.
- **Pure infrastructure** — no concrete roster/submission/export kind ships here; `registry.register_job_kind` is the extension point and a DEBUG-only `jobs.selftest` no-op kind exercises the pipeline end to end.

### Verified commands — P02-02 (run 2026-11-16, macOS)

- `cd backend && uv run pytest -q` — **169 passed** (16 new job tests: idempotent create/dedup, terminal re-create, unknown kind, cancel/terminal conflict, item processing + progress, terminal/duplicate-delivery no-op, cancellation between items with skip semantics, per-item failure → job failed with sanitized error, cancel-before-start, sweep republish/stale-vs-fresh filtering, publish-failure leaves intent, rollback publishes nothing, API create/list/detail/cancel + authorization/404s).
- `uv run ruff check .` / `ruff format --check .` — clean; `DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .` — no issues (77 files); `manage.py check` — 0 issues; `makemigrations --check --dry-run` — no changes.
- `./scripts/check-api-drift.sh` — regenerated `contracts/openapi.json` + `frontend/src/api/schema.d.ts` (job paths/schemas); re-run after commit reports up to date.
- `cd frontend && pnpm typecheck` — clean (generated types only; no other frontend changes).
- **Real RabbitMQ/Celery verification** (throwaway `rabbitmq:3.13` container on localhost:5672 + local `celery -A config worker -Q sync,celery`, dev DB migrated): (a) `jobs.selftest` job created via service → `run_job.delay` → worker consumed → all 3 items `succeeded`, `dispatch_pending` cleared; (b) job aged past grace with `dispatch_pending=True` → `sweep_dispatch()` published → worker executed → `succeeded`. Confirms post-commit visibility and sweep recovery against a real broker.
- Unrun checks: **worker-loss mid-item redelivery and broker restart** exercised only via unit-level guards (terminal skip, `reject_on_worker_lost` config), not a live kill/restart cycle; **publisher confirms** are not enabled — dispatch recovery relies on `dispatch_pending`+sweeper instead (ADR 0017); no Celery retry/backoff decorators (per-item policy deferred to domain kinds). Live worker/broker restart evidence remains for the Phase 2 gate or a follow-up hardening task.
- Blockers: none. Next task: P02-03 (#15/#16 roster sync + course browsing) per PLAN.md §6.
