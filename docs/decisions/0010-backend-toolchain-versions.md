# ADR 0010: Backend runtime and dependency versions

- Status: Accepted; versions verified locally, not yet through the Phase 0 gate.
- Source: [PLAN.md](../../PLAN.md) section 2 stack table and section 6 Phase 0; issue [#1 (P00-01)](https://github.com/psybers/cornmark/issues/1).
- Affected phases: 0 onward; revisited when later-phase dependencies are added.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 0 requires compatible, recorded versions for the confirmed Python stack so the lockfile reproduces the environment. ARCHITECTURE.md lists runtime/dependency versions as an open decision due in Phase 0.

## Options considered

- Track the latest release of each package unpinned.
- Pin an LTS line where one exists and compatible minimum versions elsewhere, letting `uv.lock` record exact resolutions.

Only the second approach was evaluated in practice; no benchmark comparison was performed.

## Decision

Python 3.13 (`.python-version` in `backend/`), managed by uv 0.13 with a committed `backend/uv.lock`. Backend packages resolve to: Django 5.2.19 (LTS line, `>=5.2,<6.0`), Django REST Framework 3.18.3, drf-spectacular 0.30.0, Celery 5.7.0, psycopg 3.3.9 (`[binary]`), argon2-cffi 25.1.0, dj-database-url 3.1.2. Dev tooling: pytest 9.2.0, pytest-django 4.14.0, pytest-env 1.1.x, django-stubs 6.1.2, djangorestframework-stubs 3.18.2, mypy 2.4.1, Ruff 0.17.5 (lint + format). Ruff excludes generated `migrations/` directories; mypy runs strict with the django-stubs plugin and requires `DJANGO_DEBUG`/`DJANGO_SECRET_KEY` env vars because the plugin imports settings.

## Rationale

Django 5.2 is the current long-term-support line and supports Python 3.13. Minimum-version constraints plus a committed lockfile keep upgrades deliberate while allowing patch resolution. Ruff covers lint and formatting so no separate formatter dependency is needed.

## Consequences and tradeoffs

- `backend/uv.lock` must be committed and updated via `uv lock`/`uv sync`; `uv` is a required tool.
- mypy requires environment variables at plugin init; the documented command sets dev-only values.
- Celery is declared now but its application entry point, broker settings, and worker routing are Phase 0 P00-04 / Phase 2 work; no broker behavior is implied by the dependency alone.
- Numeric point-field capacity remains undecided by design: it must be resolved before the first schema that stores LMS or grading points (per ARCHITECTURE.md open decisions), and upstream Canvas scores more precise than two decimals must not be silently rounded.
- Other open runtime choices (Python PDF library, TypeScript generator, formatter for frontend, reverse proxy/web server) remain open for their first affected issues. (The TypeScript generator was subsequently selected as openapi-typescript by ADR 0012.)
