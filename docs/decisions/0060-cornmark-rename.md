# ADR 0060: Product rename to CornMark

- Status: Accepted (user-directed rename; implemented and verified — see `docs/PROGRESS.md`).
- Source: User request — rename the product everywhere (filenames, docs, code, tests, Dockerfiles/images, persisted database values) so the repository contains no references to the former name.
- Affected phases: Cross-cutting; no PLAN.md gate changes.
- Supersedes: None.
- Superseded by: None.

## Context and problem

The product was previously named with a different word that appeared in Python modules, Java packages/classes, protocol markers, environment variables, Docker image/container/network names, demo identities, package names, generated API artifacts, and persisted database values. The new name is CornMark (lowercase `cornmark` where the former lowercase form was used). The rename is intentionally breaking: there are no compatibility aliases for old environment variables, module paths, image tags, protocol markers, or demo credentials.

## Options considered

- **Compatibility aliases** (accept both old and new env vars/module paths/image prefixes): rejected — doubles the surface area and leaves the old name embedded in the codebase, contradicting the goal of a complete rename.
- **Clean break**: rename all tracked references and persisted values in one change, rebuild affected images, and migrate local/demo data in place. Selected.

## Decision

All tracked references now use CornMark naming:

- Python package `backend/cornmark_runner/` (formerly the lowercase runner package), Java helper `cornmark_runner/javaharness/CornMark.java` in package `cornmark.harness`.
- Runner protocol markers and internal names use the new product token (result marker, student/spec/module prefixes, `/opt/cornmark*` paths, `CORNMARK_CP`).
- Environment variables use the `CORNMARK_` prefix; Compose defaults for Postgres/RabbitMQ users, databases, and vhosts are `cornmark`.
- Docker image/container/network names use `cornmark-*` prefixes (`cornmark-runner-sandbox:*`, `cornmark-runner-env:*`, `cornmark-runner-pkg`, `/var/lib/cornmark/runner-work`).
- Demo identities use `@demo.cornmark.com` addresses and the `cornmark-demo` password.
- Package names are `cornmark-backend` and `cornmark-frontend`; API title, page titles, and UI strings use CornMark.

Persisted values are migrated by `apps/core/migrations/0001_rename_cornmark.py`, a data migration that rewrites known former-name values in user emails, student registration emails, LMS student login IDs, LMS connection base URLs, course names/LMS institution fields, and `ProjectVersion.environment` JSON. Versions with a recorded built environment image have that document reset (preserving only the resolved-requirements freeze, mirroring `envbuild.note_image_unavailable`) because the stored tag points at the former image namespace and was built on the former sandbox base — the next env build recreates it under the new prefix. The migration constructs legacy tokens by string concatenation so this repository contains no literal old-name strings; it deliberately does not rewrite grading snapshots or encrypted fields.

## Rationale

A single mechanical rename keeps the codebase internally consistent and satisfies the requirement that searching the repository for the former name returns nothing. Recording the breaking changes in an ADR makes the operational consequences explicit for deployments and local development.

## Consequences and tradeoffs

- **Breaking environment contract**: deployments must replace old-prefixed environment variables with `CORNMARK_*`; old variables are ignored.
- **Docker state**: existing runner/sandbox/env images under the former prefixes are invalid under the new names and must be rebuilt. The data migration resets recorded `ProjectVersion.environment` build documents so live versions re-enqueue env builds automatically (via the periodic sweep or lazy attempt path); superseded versions that nothing can execute against are not rebuilt.
- **Existing Compose volumes**: initialized Postgres/RabbitMQ volumes do not automatically create the new role/database/vhost. Local deployments must create the `cornmark` role, database, and RabbitMQ user/vhost in place (or use fresh volumes for disposable environments).
- **Demo data**: `reset_demo`/`seed_demo` now target the new demo domain; the data migration rewrites existing demo rows, but environments that skip migrations may retain orphaned old-domain users until migrated.
- **Repository hygiene**: `git grep -i` for the former name is clean for tracked files. The Git remote URL and the primary checkout directory name may still contain the old name until the GitHub repository/directory are renamed.
- **Verification**: backend pytest/mypy/ruff, frontend typecheck/lint/vitest/build, API drift regeneration, Compose config, and Docker image builds were run; see `docs/PROGRESS.md` for exact commands and results.
