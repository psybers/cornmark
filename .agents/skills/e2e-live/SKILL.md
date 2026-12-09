---
name: e2e-live
description: Run CornMark's live Playwright specs against the seeded demo stack (reset_demo, single worker, real backend + Celery)
allowed-tools:
  - read
  - exec
---

Run the `CORNMARK_E2E_LIVE=1` Playwright specs. These specs mutate shared demo state and are not idempotent — follow this sequence exactly or they fail intermittently.

## Prerequisites

- `cd frontend && pnpm exec playwright install chromium` (once per machine).
- Backend running on `:8000` (`manage.py runserver`) with a demo-seeded database and a real Celery worker consuming the queues the specs exercise; or the Compose stack (`docker compose up -d --build`).
- `.env` must set `CORNMARK_LMS_TOKEN_KEY` — invite codes are Fernet-encrypted at rest; without it course-join-invite endpoints return 503.
- Demo commands require `CORNMARK_DEMO_MODE=1` and `DJANGO_DEBUG=1` and only run against a local database (DEVELOPMENT.md demo section).

## Sequence — per spec file

Live specs cannot run in parallel and share demo state:

1. Reset demo state before each spec file:

   ```bash
   cd backend
   DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
   ```

   (`--password` overrides the documented demo password; `seed_demo` creates the same fixtures if the DB is empty.)

2. Run the spec single-workered:

   ```bash
   cd frontend
   CORNMARK_E2E_LIVE=1 pnpm test:e2e --workers=1 <spec-file>
   ```

   `--workers=1` is mandatory: parallel logins exceed the `10/min` login throttle, and later specs depend on unpublished/empty outline state that earlier specs consume.

3. Repeat `reset_demo` before the next spec file.

CI runs these as a three-leg Playwright matrix — each leg runs its spec subset sequentially with `reset_demo` against a seeded backend and real worker. Mirror that grouping for a full live-suite run rather than one parallel invocation.

## Offline specs

`cd frontend && pnpm test:e2e` without `CORNMARK_E2E_LIVE=1` auto-starts the Vite dev server and needs no backend or demo data.

## If specs fail

Check, in order: was `reset_demo` run immediately before this spec; was `--workers=1` used; is a Celery worker actually consuming (`docker compose logs -f worker` / `heavy-worker` for OCR/PDF kinds); is `CORNMARK_LMS_TOKEN_KEY` set for invite specs. Record unrun live specs as unverified, not passed.
