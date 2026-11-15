# Gradely progress

Tracks implementation state per PLAN.md phases and GitHub issues. Commands below were actually run; see DEVELOPMENT.md for the full command register.

## Phase 0 — Repository and reproducible tooling (in progress)

### Completed

- **P00-01 (#1)** — Backend foundation: uv-managed Django 5.2/DRF project in `backend/`, committed `uv.lock`, Python 3.13, custom email-based user model (`apps.accounts.User`) migrated before any other app, initial migration `accounts.0001_initial`, pytest/pytest-django tests for user normalization/uniqueness/superuser/auth, admin restricted to superadmins, secure-cookie defaults outside debug, blank-env-flag handling, Ruff lint+format, strict mypy with django-stubs. ADR [0010](decisions/0010-backend-toolchain-versions.md) records versions/tooling. Numeric point-field capacity deliberately undecided — required before the first schema storing LMS/grading points (ARCHITECTURE.md open decisions).
- **P00-02 (#2)** — Frontend foundation: pnpm-managed Vite + React 19/TypeScript app in `frontend/` with committed `pnpm-lock.yaml`, React Router, Tailwind CSS 4, accessible app shell (skip link, labeled nav, landmarks), shared `LoadingState`/`EmptyState`/`ErrorState` components, `/api` dev proxy to `GRADELY_API_ORIGIN` (default `http://localhost:8000`), Vitest + React Testing Library tests, ESLint flat config, strict `tsc`. ADR [0011](decisions/0011-frontend-toolchain-versions.md) records versions; TypeScript pinned to 5.9.x because typescript-eslint lacks TS 7 support.

### Verified commands (run 2026-11-15, macOS, uv 0.13.0)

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
- `cd frontend && pnpm typecheck` (`tsc --noEmit`), `pnpm lint` (ESLint), `pnpm test` (Vitest: 5 passed), `pnpm build` (`tsc` + `vite build`) — all clean.
- `pnpm dev` smoke: `/` and a deep link return 200 with `index.html`; `/api/v1/health` proxies toward Django (502 while backend is not running — proxy path verified).

### Not yet done / next

- P00-03 API contract/health endpoint and typed client — next.
- P00-04 Compose+Celery smoke, P00-05 CI, P00-06 docs consolidation, P00-GATE — pending.
- `.env` files are not loaded automatically; export variables or use the documented command prefixes. Docker Compose services do not exist yet; production same-origin routing/SPA fallback is P00-04.
- Email login lookup is case-sensitive on the stored lowercase value; login normalization belongs to Phase 1 (P01-01).
- Frontend has no API client or feature routes yet; `LoadingState`/`ErrorState` are unused until real data flows arrive.
