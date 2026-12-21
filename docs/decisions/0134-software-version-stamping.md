# ADR 0134: Software version stamping

- Status: Accepted.
- Source: User decision on 2026-12-20 — the software has no versioning; add git-tag-derived version stamping surfaced at runtime.
- Affected phases: Deployment/operations (Phase 10); no product feature, authorization, or data-integrity boundary is affected.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark had no software versioning: `backend/pyproject.toml` and `frontend/package.json` carry a static, never-bumped `0.1.0`, there were no git tags, and nothing surfaced a version at runtime. Bug reports, accessibility/compat support, and deployment verification ("is the running stack actually on the commit I think it is?") all need a reliable version stamp.

Constraints: the reference deployment builds one Docker image (backend + frontend) from the repository root with `.git` excluded by `.dockerignore`, so the image cannot derive a version from git at build time on its own. Local development runs Django/Vite directly from a source checkout. The application is a self-hosted app, not a published library, so package-registry versioning semantics do not apply.

## Options considered

- **Git tags as the source of truth, stamped into the image as a build arg, surfaced by the backend config endpoint** — chosen. The tag/`git describe` string is injected as `CORNMARK_VERSION` at image build time; Django exposes it on the existing public `GET /api/v1/config/` endpoint; the SPA footer renders it from there.
- **setuptools-scm / hatch-vcs deriving the Python package version** — rejected: the backend is not a published Python package, and the pyproject version is decorative; the extra tooling would version an artifact nobody consumes while still not reaching the runtime deployment.
- **Vite build-time `VITE_APP_VERSION` injected independently into the frontend** — rejected as the primary mechanism: two independent stamps can disagree. The SPA reads the version from the backend config endpoint, so the displayed version is always the running backend's stamp. (The Dockerfile builds both stages in one image from one arg, so even a build-time stamp could not drift — but the single-endpoint approach needs no second mechanism at all.)
- **Manual version files or bump commits** — rejected: they drift from the actual deployed commit and add process friction for no benefit in an app deployed straight from git.

## Decision

Git tags (`v0.x.y`, pre-1.0 while phases complete) are the authoritative software version. The version string is `git describe --tags --always --dirty` output with the commit hash dropped — on linear main the commits-since-tag count already pins the commit, so `v0.4.0-16` is as precise as `v0.4.0-16-g91075176` for deployment purposes (clarified 2026-12-21 per user decision; `scripts/version.sh` is the canonical formatter):

- Docker/Compose deployments stamp the image via the `CORNMARK_VERSION` build arg; the redeploy command is `CORNMARK_VERSION=$(./scripts/version.sh) docker compose up -d --build`.
- In a source checkout (development, tests) Django falls back to running `git describe` itself; `dev` is the last-resort default when neither is available.
- `GET /api/v1/config/` gains a `version` field; the SPA footer renders it as plain text. The version is diagnostic information only, never essential workflow content.
- `pyproject.toml`/`package.json` version fields remain decorative and are not the runtime source of truth.

API versioning (`/api/v1/`) is a separate, unchanged concern owned by the OpenAPI contract machinery (ADR 0012).

## Rationale

Git already records exactly what code is deployed; deriving the stamp from it cannot drift and needs no manual bump process. The config endpoint already exists as the public pre-auth deployment-flags channel, so extending it avoids a new endpoint and regenerates cleanly through the established contract artifacts. Displaying the backend-reported stamp means the footer cannot disagree with the serving API.

## Consequences and tradeoffs

- Operators must deploy with the documented `CORNMARK_VERSION=...` command for the stamp to be meaningful; a plain `docker compose up -d --build` still works but stamps `dev`. DEVELOPMENT.md carries the exact command.
- Tags must actually be created (`git tag v0.x.y`) for versions to be more than commit SHAs; until the first tag, `git describe --always` yields short SHAs, which are still unique and useful.
- The version string is non-sensitive public metadata (commit identity of open-source code); no authorization or privacy concern. It is not essential content, so the footer hiding it on config-fetch failure has no accessibility impact.
- Tests assert only that the field is a non-empty string, since the value varies by environment.
