---
name: verify
description: Run CornMark's verification checks (backend lint/types/tests, frontend checks, API drift) matching CI
argument-hint: "[backend|frontend|all] [paths]"
allowed-tools:
  - read
  - grep
  - glob
  - exec
---

Run the checks relevant to the current change, then the full suite before landing. Commands mirror `.github/workflows/ci.yml`; authoritative docs are DEVELOPMENT.md (command register) and TESTING.md.

## Prerequisites

- Work inside the task worktree, never the primary checkout. If `backend/.venv` or `frontend/node_modules` are missing, run `cd backend && uv sync` and `cd frontend && pnpm install` first.
- Copy `.env` into the worktree if missing — worktrees do not share ignored local state.
- Backend tests need PostgreSQL and RabbitMQ. Locally use the Compose stack (`docker compose up -d db rabbitmq` from repo root with `.env` configured) or the documented host-run Postgres container in DEVELOPMENT.md. Broker-dependent tests skip without a reachable broker — check DEVELOPMENT.md "test prerequisites" before claiming broker coverage; eager Celery execution does not prove broker behavior.

## Backend static (mirrors `backend-static` CI job)

```bash
cd backend
DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run ruff check .
DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run ruff format --check .
DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run mypy .
DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev uv run python manage.py check
```

Use `ruff format --check` for verification — plain `ruff format` rewrites files.

## Backend tests

```bash
cd backend
DATABASE_URL=postgres://cornmark:cornmark@localhost:5432/cornmark \
CELERY_BROKER_URL=amqp://guest:guest@localhost:5672// \
DJANGO_DEBUG=1 DJANGO_SECRET_KEY=dev \
uv run pytest -q -n auto --dist loadfile <paths>
```

CI splits pytest into four matrix legs — run the leg(s) your change touches, plus focused paths first:

- `apps/lms/tests`
- `apps/grading/tests apps/assignments/tests apps/grouping/tests`
- `apps/exams/tests apps/core/tests`
- `apps/jobs/tests apps/accounts/tests apps/courses/tests tests`

Tests must stay worker-isolated under pytest-xdist (`-n auto --dist loadfile`): no serial ordering, shared mutable files/ports/queues, or global process state (TESTING.md). New tests touching shared infrastructure (real broker, fixed ports, shared temp paths) must preserve that isolation.

## Frontend (mirrors `frontend` CI job)

```bash
cd frontend
pnpm typecheck   # tsc --noEmit
pnpm lint        # ESLint flat config
pnpm test        # Vitest + React Testing Library
pnpm build
```

## API contract drift

If the change touches API serializers/views/URLs:

```bash
./scripts/check-api-drift.sh
```

To regenerate after an intentional contract change, use the commands in DEVELOPMENT.md's command register (`manage.py spectacular --file ../contracts/openapi.json` then `pnpm api:types`). Never hand-edit `contracts/openapi.json` or `frontend/src/api/schema.d.ts` to hide drift.

## Reporting

Record exact commands and outcomes in `docs/PROGRESS.md` per AGENTS.md. Distinguish passed / failed / not-run-with-reason — unrun checks are unverified, not passed. Do not weaken tests or constraints to make a check pass.
