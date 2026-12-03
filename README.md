<p align="center"><img src="docs/logo.svg" alt="CornMark logo" width="220" /></p>

# CornMark

PDF exam grading for instructors and TAs: connect a course roster from Canvas, import or scan-match exam submissions, build a rubric, grade, review, and export scores back to Canvas.

**Authoritative docs:** [PLAN.md](PLAN.md) (requirements, phases, gates) · [ARCHITECTURE.md](ARCHITECTURE.md) (boundaries, open decisions) · [DEVELOPMENT.md](DEVELOPMENT.md) (setup/commands) · [TESTING.md](TESTING.md) (verification) · [docs/PROGRESS.md](docs/PROGRESS.md) (what's implemented) · [docs/decisions/](docs/decisions/README.md) (ADRs).

## Prerequisites

- Python 3.13 + [uv](https://docs.astral.sh/uv/)
- Node 22 + pnpm 12 (via `corepack` or the pinned `packageManager`)
- Docker with Compose (for the full stack and the broker smoke test)

## Quick start — development mode

```bash
# Backend
cd backend && uv sync
cp ../.env.example ../.env   # fill in DJANGO_SECRET_KEY etc.
# .env is not loaded automatically — export it before running commands:
set -a; . ../.env; set +a
DJANGO_DEBUG=1 uv run python manage.py migrate
DJANGO_DEBUG=1 uv run python manage.py runserver   # http://localhost:8000

# Frontend (separate terminal)
cd frontend && pnpm install && pnpm dev             # http://localhost:5173, proxies /api
```

`set -a; . ../.env; set +a` exports every variable in `.env` for the current shell; `uv run` inherits them. The documented commands also work without exporting `.env`: settings fall back to a dev-only secret key when `DJANGO_DEBUG=1`, and `DATABASE_URL` defaults to `postgres://cornmark:cornmark@localhost:5432/cornmark`. Export `.env` whenever you change values such as `DJANGO_SECRET_KEY`, `DATABASE_URL`, or `DJANGO_ALLOWED_HOSTS`.

A PostgreSQL database is required (`DATABASE_URL`); a throwaway container works:

```bash
docker run -d --name cornmark-pg -e POSTGRES_USER=cornmark -e POSTGRES_PASSWORD=cornmark \
  -e POSTGRES_DB=cornmark -p 5432:5432 postgres:17-alpine
```

### Demo data

With demo mode enabled, seed the deterministic offline dataset (fixture accounts, fake-LMS courses/roster/submissions, private PDF fixtures, and released exam/code-project fixtures — no network access):

```bash
DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py seed_demo
# log in at /login as instructor@demo.cornmark.com, ta@demo.cornmark.com,
# or blake.student@demo.cornmark.com (learner)
# password: cornmark-demo  (override with --password)
DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo   # delete demo rows + reseed
```

Demo mode is off by default; the commands refuse to run without `CORNMARK_DEMO_MODE=1`, and demo mode must never be enabled where live LMS writes are possible.

## Quick start — full stack (production-style routing)

```bash
cp .env.example .env   # set DJANGO_SECRET_KEY, POSTGRES_PASSWORD, RABBITMQ_DEFAULT_PASS
docker compose up -d --build
# app: http://localhost:8000 — Django serves the built React app, /api/* and
# /static/* included; RabbitMQ management UI on http://localhost:15672
docker compose exec web python manage.py migrate
./scripts/celery-broker-smoke.sh   # real RabbitMQ -> Celery worker smoke task
```

See [DEVELOPMENT.md](DEVELOPMENT.md) for the full command register, test prerequisites, and operational notes.

### macOS notes (Apple Silicon)

Everything except student-code execution runs natively. For code projects, `runsc` (gVisor) cannot run on Docker Desktop for Mac, so set `RUNNER_ALLOW_RUNC=1` in `.env` (dev-only — see the warning in `.env.example`). To also run the sandbox image as `linux/amd64` under Rosetta — needed when a package only publishes `manylinux_x86_64` wheels, e.g. `z3-solver` — enable Rosetta in Docker Desktop settings, then set `SANDBOX_PLATFORM=linux/amd64` and `SANDBOX_TAG_SUFFIX=-amd64` in `.env` before `docker compose --profile sandbox build sandbox-image` — the tag's Python version comes from `CORNMARK_CODE_PROJECT_PYTHON_VERSION` and the runner picks up the suffix automatically. Full setup and caveats: [DEVELOPMENT.md — Code runner on macOS](DEVELOPMENT.md#code-runner-on-macos-apple-silicon).

### Runner sandbox images (code projects)

Student code runs in per-language sandbox images that `docker compose up` does not build. To build all of them on the Docker host:

```bash
set -a; . .env; set +a   # export .env so CORNMARK_CODE_PROJECT_*_VERSION applies
(cd backend && uv run python manage.py build_runner_sandbox_images)
```

The command resolves each language's image tag the same way the runner does — honoring `SANDBOX_PLATFORM`/`SANDBOX_TAG_SUFFIX`/`RUNNER_*_IMAGE_TEMPLATE` from `.env` — and builds from that language's `backend/sandbox.*.Dockerfile` (C and C++ share one image). Useful flags: `--language python` for a single language, `--dry-run` to preview the `docker build` commands, `--platform` to override the target arch. See [docs/operations.md §11](docs/operations.md) for the full operator checklist.

To verify the runner end to end against the built images, run the live suites (skipped unless `RUNNER_LIVE=1`; on macOS add `RUNNER_ALLOW_RUNC=1` and `RUNNER_PROXY_HOST=runner-proxy`):

```bash
(cd backend && set -a; . ../.env; set +a; \
  RUNNER_LIVE=1 RUNNER_PROXY_HOST=runner-proxy \
  uv run pytest tests/runner/test_live.py tests/runner/test_live_languages.py -v)
```

## Checks

```bash
(cd backend && uv run pytest -q && uv run ruff check . && uv run ruff format --check . \
  && DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .)
(cd frontend && pnpm typecheck && pnpm lint && pnpm test && pnpm build && pnpm test:e2e)
./scripts/check-api-drift.sh       # OpenAPI + generated TypeScript drift
```

CI (`.github/workflows/ci.yml`) runs all of the above plus a real-broker smoke job on every push/PR.
