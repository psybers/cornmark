# Gradely development

## Purpose and current state

This is the contributor setup and change-workflow guide. [PLAN.md](PLAN.md) controls scope and phase gates; [ARCHITECTURE.md](ARCHITECTURE.md) explains design; [TESTING.md](TESTING.md) defines verification; [AGENTS.md](AGENTS.md) gives coding-agent instructions.

The backend (`backend/`, Django/DRF), frontend (`frontend/`, Vite/React), API contract artifacts, Docker Compose reference stack (ADR 0013), and CI (`.github/workflows/ci.yml`) exist and are verified locally and in CI through the Phase 0 gate (issue #7). Phase 1 is complete: authentication/session endpoints and the React login/account UI (issue #8), course membership/authorization with instructor/TA restrictions (issue #9), the deterministic fake LMS adapter and synthetic PDF fixtures (issue #10), and guarded demo seed/reset commands (issue #11) are implemented and verified. This document records actual commands; earlier planning notes are superseded by `docs/PROGRESS.md` verification records.

## Toolchain and setup requirements

Use the plan's tools: Python with uv, Node with pnpm for frontend work, PostgreSQL, Celery with RabbitMQ, and Docker Compose. Select compatible runtime/dependency versions in Phase 0, record them, and commit Python/frontend lockfiles. The production application is Django plus Celery workers, RabbitMQ, and built frontend assets, not a Node application server.

The reproducible setup sequence established during Phase 0:

1. Install the recorded runtimes/package managers and Docker Compose.
2. Install backend/frontend dependencies from committed lockfiles.
3. Copy documented environment examples into ignored local configuration and create development secrets. Never copy production credentials or student records into local development.
4. Start PostgreSQL and RabbitMQ and configure private file storage/broker persistence. Record actual Compose service names, volumes, and permissions.
5. Create the custom user model before initial migrations, run Django migrations, and document the first-superadmin bootstrap.
6. Start Django and Vite with same-origin API proxying. Document the Celery application/worker invocation and queue routing once implemented; verify a real broker/worker smoke task.
7. Run current smoke checks and document expected URLs/results. Add demo seed/reset instructions in Phase 1.

Backend and frontend commands are documented in the register below; the Compose reference stack landed with P00-04 (ADR 0013).

### Command register to fill during implementation

| Operation | Plan-selected mechanism | Documented invocation |
|---|---|---|
| Backend install | uv-managed Django project in `backend/` (Python 3.13, committed `uv.lock`) | `cd backend && uv sync` |
| Backend run | Django dev server | `cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver` |
| Frontend install | pnpm-managed Vite project in `frontend/` | `cd frontend && pnpm install` |
| Frontend dev/build | Vite dev server proxies `/api` to `GRADELY_API_ORIGIN` (default `http://localhost:8000`) | `cd frontend && pnpm dev` / `pnpm build` |
| Frontend checks | ESLint flat config, `tsc --noEmit`, Vitest + React Testing Library | `cd frontend && pnpm lint && pnpm typecheck && pnpm test` |
| Database/broker services | Docker Compose: `db` (postgres:17-alpine), `rabbitmq` (3.13-management), `web`, `worker`; volumes `pgdata`, `rabbitmq-data`, `private-files` | Copy `.env.example` → `.env`, set `DJANGO_SECRET_KEY`/`POSTGRES_PASSWORD`/`RABBITMQ_DEFAULT_PASS`, then `docker compose up -d --build`. Host-run dev DB alternative: `docker run -d --name gradely-pg -e POSTGRES_USER=gradely -e POSTGRES_PASSWORD=gradely -e POSTGRES_DB=gradely -p 5432:5432 postgres:17-alpine` |
| Migrations | `uv run python manage.py makemigrations` / `migrate` (from `backend/`, with `DJANGO_DEBUG=1`); in Compose: `docker compose exec web python manage.py migrate` | Phase 0 |
| First superadmin | `DJANGO_SUPERUSER_PASSWORD=... uv run python manage.py createsuperuser --noinput --email <email>` | Phase 0–1 |
| Auth endpoints | `GET /api/v1/auth/csrf/` (bootstrap token+cookie), `POST /api/v1/auth/login/`, `POST /api/v1/auth/logout/`, `GET /api/v1/auth/me/` | Phase 1 |
| Lint/format/typechecks | Ruff, mypy/django-stubs, ESLint, TypeScript, selected formatter | Backend: `cd backend && uv run ruff check . && uv run ruff format .` and `DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .` |
| Backend/frontend tests | pytest/pytest-django, Vitest/React Testing Library | Backend: `cd backend && uv run pytest` |
| Browser tests | Playwright (`frontend/playwright.config.ts`, `frontend/e2e/`, `pnpm test:e2e`) | Phase 0 shell smoke; expand with features. Requires `cd frontend && pnpm exec playwright install chromium` once |
| CI | GitHub Actions `.github/workflows/ci.yml` | Jobs: backend (ruff/mypy/pytest on PostgreSQL service + `manage.py check`), frontend (tsc/ESLint/Vitest/build), API drift, Celery/RabbitMQ broker smoke on a real service, Playwright e2e |
| API artifacts | drf-spectacular → `contracts/openapi.json` (JSON); openapi-typescript → `frontend/src/api/schema.d.ts`; error envelope `ErrorEnvelope` component + standard error responses on all operations; drift check `scripts/check-api-drift.sh` | Regenerate: `cd backend && DJANGO_DEBUG=1 uv run python manage.py spectacular --file ../contracts/openapi.json --format openapi-json --validate` then `cd frontend && pnpm api:types` |
| Job workers | Celery app `config` (`config/celery.py`); worker commands `celery -A config worker -Q sync,celery` (routine jobs) and `celery -A config worker -Q heavy --concurrency=1` (CPU-bound PDF/OCR kinds such as `exams.ocr_match`, ADR 0023); beat `celery -A config beat` (dispatch sweeper, ADR 0017); broker via `CELERY_BROKER_URL`; `CELERY_TASK_ALWAYS_EAGER=1` for tests only | Real broker smoke: `./scripts/celery-broker-smoke.sh` (requires Compose stack); job dispatch/recovery verified per docs/PROGRESS.md |
| Demo seed/reset | Guarded idempotent Django management commands | `DJANGO_DEBUG=1 GRADELY_DEMO_MODE=1 uv run python manage.py seed_demo` / `reset_demo` (from `backend/`); `--password` overrides the documented demo password |
| Production checks/deployment | Django checks + frontend build + Docker Compose | Establish in Phase 0; verify fully in Phase 10 |

Read configured project files and CI before running a command. Do not invent a package script or report success for a command that has not been created.

### Test prerequisites (P00-05)

- **pytest/pytest-django**: requires a reachable PostgreSQL via `DATABASE_URL` (default `postgres://gradely:gradely@localhost:5432/gradely`). The interim `gradely-pg` container or the Compose `db` service satisfies this; tests create/destroy a test database, so the role needs `CREATEDB`.
- **Broker smoke** (`scripts/celery-broker-smoke.sh`, CI `broker-smoke` job): requires a real RabbitMQ broker — the Compose `rabbitmq` service or `docker run -p 5672:5672 rabbitmq:3.13`. Eager mode (`CELERY_TASK_ALWAYS_EAGER=1`, set for pytest) does not exercise the broker.
- **Broker integration tests** (`apps/jobs/tests/test_broker_integration.py`, P02-07): require a reachable broker at `CELERY_BROKER_URL` (the suite skips otherwise) and spawn a real `celery -A config worker --pool=solo -Q sync,celery` subprocess against the pytest test database. `GRADELY_BROKER_CONTAINER=<name>` additionally enables the broker stop/start recovery test. Provider failures are driven through `FakeLMSAdapter`'s `GRADELY_FAKE_LMS_FAULTS` JSON file (`delay_seconds`, `log`, `errors`, `once`), re-read per call so the worker process can be faulted externally.
- **Playwright**: `cd frontend && pnpm exec playwright install chromium` once per machine; `pnpm test:e2e` auto-starts the Vite dev server.
- CI runs all of the above on every push/PR; see `.github/workflows/ci.yml`.

### Docker Compose reference stack (P00-04, ADR 0013)

`docker-compose.yml` runs the full stack: `web` (gunicorn + WhiteNoise serving Django and the built React app same-origin on `127.0.0.1:8000`), `worker` (Celery, queues `sync,celery`), `heavy-worker` (Celery, queue `heavy` at concurrency 1 — CPU-bound PDF/OCR kinds such as `exams.ocr_match`), `beat` (Celery beat — republishes jobs whose dispatch intent was never acknowledged, ADR 0017), `db` (PostgreSQL, internal only), and `rabbitmq` (broker internal only; management UI on `127.0.0.1:15672`). Volumes `pgdata`, `rabbitmq-data`, and `private-files` persist data. Required `.env` values: `DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD`, `RABBITMQ_DEFAULT_PASS` (see `.env.example`).

- Production-style routing is exercised by the same image: `GET /` and deep links serve `index.html`, `/api/*` errors return the JSON envelope, and `/static/*` assets are served by WhiteNoise. The Compose stack disables secure cookies/SSL redirect because it is plain HTTP on localhost; those env overrides must be removed behind real TLS (Phase 10).
- Useful commands: `docker compose up -d --build`, `docker compose exec web python manage.py migrate`, `docker compose exec worker celery -A config call core.smoke`, `docker compose logs -f heavy-worker` (OCR/PDF jobs), `./scripts/celery-broker-smoke.sh`, `docker compose down` (`-v` also removes volumes — destructive).
- Host-side caveat: Docker Compose interpolates `$` in `.env` values; avoid `$` in secrets or escape as `$$`. DB/broker passwords may contain URI-reserved characters — Compose passes them as `DB_*`/`AMQP_*` components and Django settings percent-encodes them into `DATABASE_URL`/`CELERY_BROKER_URL`; explicit `*_URL` values still take precedence.

## Configuration and secrets

`.env.example` documents actual variable names, required/optional status, and safe defaults (see the file for the full list). `.env` is not loaded automatically by host-run commands: export it with `set -a; . .env; set +a` before `manage.py`/`uv run`/`pnpm` commands, or rely on the documented defaults (`DJANGO_DEBUG=1` supplies a dev-only secret key; `DATABASE_URL` defaults to the local dev database). Docker Compose loads `.env` itself for interpolation. The plan additionally requires later-phase configuration for worker routing/concurrency/time limits and demo mode; LMS token encryption (`GRADELY_LMS_TOKEN_KEY`), approved LMS hosts (`GRADELY_LMS_ALLOWED_HOSTS`), and imported-PDF byte/page limits (`GRADELY_LMS_MAX_FILE_BYTES` default 50 MiB, `GRADELY_LMS_MAX_FILE_PAGES` default 200 — ADR 0018) are configured for Phase 2 (see below). Session lifetime (`DJANGO_SESSION_COOKIE_AGE`, default 8 hours) and login throttling (`DJANGO_LOGIN_THROTTLE_RATE`, default `10/min` per IP, applied to authenticated requests too) are already configured.

Keep local environment files ignored. Do not put secrets into frontend-prefixed/public variables, generated schema examples, test output, CI artifacts, or logs. Session identifiers, LMS tokens, credential-bearing URLs, identity OCR, PDFs, and comments must not leak through diagnostic output. Document encryption-key rotation and credential reconnect procedures before release.

## Development data and account access

Only the Django superadmin creates login accounts through protected admin (`/admin/` requires a staff login; the accounts admin additionally requires `is_superuser`, so ordinary model permissions cannot grant account administration). Initial credentials must use the documented handoff/reset procedure; do not commit default production passwords. Instructors manage course membership among existing users. Do not add signup or account-creating invitations. Canvas student records remain independent of login users.

### Authentication, sessions, and credential handoff (P01-01, ADR 0003)

- **Bootstrap**: create the first superadmin with `DJANGO_SUPERUSER_PASSWORD='…' uv run python manage.py createsuperuser --noinput --email <email>` (or omit the env var and type the password interactively). Hand the credentials to the operator over a secure channel; they are never committed or logged.
- **Credential reset/handoff**: `uv run python manage.py changepassword <email>` resets a password; there is no self-service reset or email flow in Phase 1. Document who performed the reset and when in the operational log.
- **Session policy**: Django database-backed sessions; `SESSION_COOKIE_AGE` defaults to 8 hours (`DJANGO_SESSION_COOKIE_AGE`, seconds). Logout flushes the session server-side; expired sessions fail authentication. Session IDs are opaque cookies — never exposed in API bodies or logs.
- **Login throttling**: `DJANGO_LOGIN_THROTTLE_RATE` (default `10/min` per IP) returns HTTP 429 `throttled`.
- **CSRF**: `GET /api/v1/auth/csrf/` returns `{csrf_token}` and sets the cookie; the typed client caches it and sends `X-CSRFToken` on unsafe requests. Django rotates the token when the session key cycles at login, so the client refetches after `login()`; it also retries once on `csrf_failed`. API CSRF failures return the JSON error envelope via `CSRF_FAILURE_VIEW` (`config.views.csrf_failure`).

Use synthetic fixtures and fake Canvas for routine development. Demo mode must retain normal session/course checks, be off by default, and prohibit live LMS writes. Seed/reset commands must refuse production databases. Add fixtures only as the corresponding schema/features become available; later-phase fixture descriptions are not permission to implement later features early.

### Demo seed/reset (P01-04)

- `seed_demo` materializes `apps.lms.fixtures` into PostgreSQL: fixture login users (`instructor@demo.gradely.test`, `ta@demo.gradely.test`; default password `gradely-demo`, override with `--password`), a `provider="fake"` `LmsConnection`, provider-mirrored `Course` rows with `CourseMember` roles, roster `Student`/`Enrollment` rows, `Assignment`s, logical `Submission`s with immutable attempt `SubmissionVersion`s, the fixture PDFs written under `DJANGO_PRIVATE_FILE_ROOT/demo/` with SHA-256 checksums, and Phase 3 exam-mode data (`apps/exams/demo_seed.py`): an uploaded-exam `ExamTemplate`/`TemplateRevision` with identity regions on the Biology 101 "Exam 1 - Written" assignment, two READY `ScanBatch`es, and four candidate `ExamPacket`s with deterministic OCR-suggestion fixtures (suggested/ambiguous/unresolved/pending, engine labeled `demo-seed`) for the Verify Matches walkthrough (model-level seed — no workers or real OCR required; fixtures apply only to untouched candidate packets). It is idempotent — rerunning updates in place without duplicating rows.
- `reset_demo` deletes only demo-owned data (everything reachable from `provider="fake"` connections, the fixture login users, and the `demo/` private-file tree), flushes all Django sessions, and reseeds. Non-demo users/courses are preserved.
- Both commands refuse to run unless `GRADELY_DEMO_MODE=1` (`settings.DEMO_MODE`) **and** `DJANGO_DEBUG=1` **and** the configured default database host is local (`localhost`/`127.0.0.1`/`::1`) — demo mode plus debug alone cannot unlock seed/reset against a production or remote database, so production databases are never demo-reset. Demo mode is off by default and must never be enabled where live LMS writes are possible. Demo accounts use the normal session/CSRF/authorization paths — no bypass.
- Provider-side roster learners never become login users; only the two fixture staff identities do.

### LMS connections (P02-01, ADR 0016)

- `LmsConnection` rows are owner-scoped: `GET/POST /api/v1/lms/connections/` and `GET/PATCH/DELETE /api/v1/lms/connections/<id>/` manage only the caller's connections (other users get 404). Tokens are write-only request fields — never returned by the API — and stored Fernet-encrypted (`apps/lms/crypto.py`) using `GRADELY_LMS_TOKEN_KEY`.
- **Token key rotation**: `GRADELY_LMS_TOKEN_KEY` accepts a comma-separated list — the first key encrypts, all listed keys decrypt. To rotate: generate a new key, set the variable to `<new>,<old>`, deploy, run `uv run python manage.py reencrypt_lms_tokens` (rewrites every decryptable `credentials_encrypted` under the newest key and increments `key_version`; each rewrite is conditional on the stored ciphertext being unchanged, so a concurrent credential update is preserved rather than overwritten; undecryptable rows are reported and left unchanged), then set the variable to `<new>` alone once the command reports zero failures.
- `provider="canvas"` requires `GRADELY_LMS_ALLOWED_HOSTS` to include the connection's https host, and the host (plus every file-download/redirect destination) must resolve only to public addresses — loopback, private, link-local, multicast, reserved, and unspecified targets are refused, and unresolvable hosts fail closed. Requests are IP-bound to the validated addresses (Host header and TLS SNI preserved), so DNS cannot rebind between validation and connect. Creating/updating a connection verifies the token synchronously via `get_self()`: `status` becomes `active`, `revoked` (auth failure — reconnect via `PATCH {"token": ...}`), or `error`. Demo mode refuses canvas connections and live grade writes entirely.
- `provider="fake"` needs no token or key and always verifies offline.
- Course sync connections are designated via `apps.lms.services.designate_course_connection` (used by later sync tasks): instructor-of-course only, the connection owner must instruct that course, swapping connections requires explicit `replace=True`, and deleting a connection is refused (409) while courses are designated to it.
- Provider point values with more than two decimals are rejected, not rounded (ADR 0015; `ensure_point_precision` in `apps/lms/adapter.py`).

### LMS metadata sync (P02-03)

- `POST /api/v1/lms/connections/<id>/sync/` (owner-only) starts a `lms.connection_metadata` job that discovers the provider's visible courses. For each course the handler verifies the requester's provider enrollment role via the roster (`teacher`→instructor, `ta`→TA, unverified→skipped) **before** touching anything: only a verified instructor creates the course (becoming its designated `lms_connection` — importing requires an instructor connection) or mutates its name/`last_sync_*` fields; verified TAs get membership only on already-imported courses and never change designation or course metadata; unverified owners get nothing at all. Per-course `lms.course_metadata` jobs fan out only for verified instructors (deduped — repeats return the active job). Courses deduplicate at institution level by `(lms_provider, lms_institution=normalized base_url, external_course_id)`, so multiple instructors' connections share one course. `GET .../jobs/` lists connection-scoped job progress.
- `POST /api/v1/courses/<id>/jobs/` with `kind="lms.course_metadata"` syncs a linked course's assignments into the `Assignment` cache; `kind="lms.roster_sync"` syncs the roster independently into `Student`/`Enrollment` cache (P02-04); `kind="lms.submission_import"` imports Canvas submission attempts per assignment into `Submission`/`SubmissionVersion`/`SubmissionFile` records (P02-05); `kind="lms.file_import"` downloads and caches pending submission PDFs into private storage (P02-06). `GET /api/v1/courses/<id>/assignments/` and `GET /api/v1/courses/<id>/roster/` read the caches (any member). Courses expose `has_lms`, `last_sync_at`, `last_sync_error` for stale/error UI state. Handlers live in `apps/lms/sync.py` and use the P02-02 durable job pipeline (pagination, bounded rate-limit backoff, per-record error capture, cancellation between pages, auth-revocation marking). Cached course metadata older than `GRADELY_LMS_SYNC_STALE_SECONDS` (default 86400 = 24h) is flagged `sync_stale` by the API and shown as a stale badge in the course grid. Roster sync fetches all pages before writing, so partial failures preserve prior data; reconciliation (absent enrollments → inactive) runs only after a full successful sync. Identity-field or enrollment-state changes set `Enrollment.needs_review`; learner records never create login users.
- **Submission import (P02-05)** creates one `JobItem` per course `Assignment` (kind-registered item-key resolver in `apps/jobs/registry.py`; `create_job` expands items atomically with the `Job` row and defaults to a single `main` item for kinds without a resolver). The handler fetches all provider submission pages before writing, then upserts per `(assignment, enrollment)`: immutable `SubmissionVersion` attempts keyed by provider submission ID (mutable provider metadata like score refreshes on re-import; files/history never rewritten), ordered `SubmissionFile` records with provider file IDs, filename/content-type/size, and status — `pending` for PDF attachments awaiting the P02-06 byte cache, `unsupported` for non-PDF. `object_key`/`sha256` stay null until P02-06 downloads and validates bytes. Missing reconciliation creates `missing` submissions for active enrollments only after a complete fetch; a newer attempt alongside preserved history sets `Submission.pending_replacement` (the P06 acknowledgment flow owns clearing it); per-submission failures set sanitized `Submission.import_error` without touching prior valid data; instructor `excluded` state is never reopened by import.
- **Exam templates (P03-02, ADR 0020)**: `Assignment.ingestion_mode` (`canvas_submissions`/`uploaded_scans`) links uploaded-scan configuration to an existing cached assignment. `ExamTemplate` + immutable `TemplateRevision` (`apps/exams`) pin the private blank-PDF object key/sha256, page count, per-page MediaBox dimensions, normalized name/ID regions, bounded rotation settings, and `processing_version`; any change creates the next revision (PUT requires the current revision id — stale edits get 409). Roster sync must have completed (`Course.last_roster_sync_at`) before upload. API (instructor-only): `GET/POST /api/v1/courses/<id>/assignments/<id>/exam-template/`, `PUT .../revisions/<rid>/` (JSON or multipart with JSON-encoded `regions`/`settings` + optional `file`), `GET .../pages/<page>/render/` (PNG), `POST .../preview-crops/` (scan PDF → base64 crop PNGs). Rendering/cropping uses pypdfium2 + Pillow inside a resource-limited subprocess (`apps/exams/render_sandbox`, same dual rlimit+RSS-poll enforcement as `apps/lms/pdf_sandbox`; `GRADELY_EXAM_RENDER_MAX_MEMORY_BYTES`/`GRADELY_EXAM_RENDER_TIMEOUT_SECONDS`), a 4 MP render cap, and a ±10° rotation bound.
- **Private PDF file import + downloads (P02-06, ADR 0018)**: `lms.file_import` runs one `JobItem` per assignment that has `PENDING` files (submission import auto-creates a deduped job when pending files exist; instructors can also trigger it via the jobs endpoint). Each item lists the assignment's submissions once — Canvas resolves file download URLs during `list_submissions`, so `get_file` requires that listing on the same adapter — then downloads each pending file — the adapter's `get_file` accepts `max_bytes` and enforces it *while streaming* (Canvas aborts mid-body / fails fast on `Content-Length`; `LMSFileTooLargeError` → `FAILED`), so oversized files are never fully buffered — validates the actual bytes — byte/signature checks in-process, then all pypdf parsing in a resource-limited subprocess (`apps/lms/pdf_sandbox`: parent polls child RSS against `GRADELY_LMS_PDF_MAX_MEMORY_BYTES` default 1 GiB and kills past it, `GRADELY_LMS_PDF_TIMEOUT_SECONDS` default 60 s wall-clock, child `RLIMIT_CPU` + best-effort `RLIMIT_AS`/`RLIMIT_DATA`; declared-`/Count` pre-check before the page-tree walk, encryption, corruption, non-empty page tree) — and atomically stores them under `PRIVATE_FILE_ROOT/imports/<course>/<assignment>/<file>.pdf` via `apps/storage` (`LocalPrivateFileStore`: validated relative keys, temp+rename). Success records `object_key`, `sha256`, actual `size_bytes`, `page_count`, and `IMPORTED`; provider-not-found and validation failures mark `FAILED` with sanitized `SubmissionFile.import_error`; transient provider errors leave files `PENDING` with the last error for retry. `IMPORTED` artifacts are immutable — re-imports/re-runs never rewrite keys, checksums, or bytes. `GET /api/v1/courses/<id>/submission-files/<file_id>/` streams cached PDFs to any course member (instructor or TA) with `application/pdf`, `inline` disposition, `Cache-Control: private, no-store`, and `nosniff`; non-members, cross-course IDs, non-imported statuses, missing objects, and unsafe object keys all 404. Serving never touches the LMS, so PDFs survive source-URL expiry.

Live Canvas read and passback tests are separate, explicit, optional smoke tests against an authorized test course/assignment — run them manually when credentials exist; the automated suite uses only the fake provider, and mock/fake evidence does not establish live Canvas compatibility. Do not use real student submissions as convenient development fixtures.

## Implementing a change

1. Identify the earliest incomplete phase and its acceptance gate in PLAN.md. Inspect repository state and `docs/PROGRESS.md` if present.
2. Define a reviewable task within that phase, including impacted authorization, domain invariants, API/schema, and tests.
3. Implement domain/services and migrations where needed, validated API behavior, schema/generated types, and the React interaction as a coherent slice.
4. Run focused checks and then the current gate checks using TESTING.md. Diagnose failures; do not weaken constraints or tests to pass a gate.
5. Review the diff for unrelated edits, secrets, generated artifacts, migration safety, and documentation drift.
6. Record exact verification, limitations, demo steps, and the next task. Commit only when requested/authorized, with small phase-scoped commits.

Do not silently introduce new infrastructure or dependencies outside the plan. Record consequential implementation choices as numbered ADRs using the [ADR index and template](docs/decisions/README.md). Include context/problem, actual options considered, decision, rationale, and consequences/tradeoffs. Propose unresolved choices before implementation; accepted ADRs must conform to PLAN.md. Update the index and affected docs/tests in the same change, and supersede past decisions by linked replacement records rather than erasing history. Ask about unresolved behavior before implementing the dependent behavior; continue independent work where possible.

## Database and API changes

Use Django migrations and PostgreSQL integration tests. Preserve data/history; do not rewrite shared migration history or use destructive resets to avoid migration issues. Document data migration and recovery implications. Apply constraints and authorization on the server, not just in forms/admin widgets.

Use Decimal point storage and string API representations. Preserve immutable submission/configuration versions and audit entries. Do not move grades between students through generic admin edits; use the confirmed packet-correction workflow.

Generate the OpenAPI schema and TypeScript types when API contracts change, review the artifacts, and run the drift check. Document pagination, decimal serialization, validation errors, revisions, and auth/CSRF errors. Do not manually patch generated types to conceal disagreement.

## Operational preparation

Docker Compose must preserve PostgreSQL, RabbitMQ broker data, and private file volumes across ordinary restarts. The reverse proxy serves built frontend assets and forwards API/private files to Django; configure fallback so API errors remain API errors. Confirm allowed hosts, TLS/proxy trust, secure cookies, CSRF origins, and disabled debug mode for production.

Bulk work executes in Celery via RabbitMQ, with authoritative PostgreSQL job records (`apps/jobs`, ADR 0017). Publish after commit via `transaction.on_commit`, keep `dispatch_pending` as the recoverable intent, and let the `jobs.sweep_dispatch` beat task (30s) republish stale pending dispatches (60s grace). Job tasks are ID-only, `acks_late` + `reject_on_worker_lost`; routine kinds publish to the `sync` queue and CPU-bound PDF/OCR kinds (e.g. `exams.ocr_match`, ADR 0023) to the `heavy` queue via `jobs.run_job_heavy` — consumed by the dedicated `heavy-worker` service so inference cannot starve routine work. Worker prefetch is 1. Course-scoped status/cancel endpoints live under `/api/v1/courses/<id>/jobs/`. Keep broker credentials private and broker access restricted; use record IDs in messages. Do not hold a database transaction open during Canvas network requests. Upload/PDF/OCR limits apply at the proxy, application, and processing boundaries. Proxy, web-server, PDF/OCR implementations, and resource limits remain open in ARCHITECTURE.md.

Before production, document and verify coordinated database/file backup and restore, migration/rollback strategy, token-key rotation, job recovery, data retention/deletion, and storage cleanup. Assign operational owners and recovery targets. Protect templates, original batches, derived files, crops, and audit metadata together. Do not claim a database-only backup restores complete submissions.

## Documentation maintenance

| Document | Owns |
|---|---|
| PLAN.md | Product requirements, confirmed policies, phases, gates, milestones |
| ARCHITECTURE.md | Boundaries, flows, integrity strategy, open architecture questions |
| TESTING.md | Test layers, critical behavior coverage, verification evidence requirements |
| DEVELOPMENT.md | Setup, executable command register, change workflow, operational preparation |
| AGENTS.md | Concise agent instructions and completion/reporting rules |
| README.md (Phase 0) | Quick entry point and verified path from checkout to demo |
| docs/PROGRESS.md (Phase 0) | Actual phase/task state, commands/results, blockers, demo steps, next work |
| [docs/decisions/](docs/decisions/README.md) | Numbered ADRs, statuses, rationale/tradeoffs, supersession history, and index |

Update affected documents in the same change as behavior, API, schema, or command changes. Link to the owning document instead of copying large requirements/checklists. Keep this guide's command register accurate as tooling appears. Flag any conflict with PLAN.md instead of treating supporting prose as a scope override.
