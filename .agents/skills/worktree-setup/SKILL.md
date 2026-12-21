---
name: worktree-setup
description: Create an isolated CornMark git worktree and install dependencies per the repo worktree workflow
argument-hint: "<slug>"
allowed-tools:
  - read
  - exec
---

Set up a dedicated worktree for CornMark work. Never edit the primary checkout directly — treat it as shared and read-only (no stash, reset, or commits there).

1. `git fetch origin`
2. `git worktree add /tmp/cornmark-<slug> -b <branch> origin/main` — pick a short unique `<slug>` for the task; name the branch per recent history conventions.
3. Copy `.env` from the primary checkout into the worktree (`cp <primary>/.env /tmp/cornmark-<slug>/.env`). Never commit `.env` or other secrets. If the primary checkout has no `.env`, copy `.env.example` and set the documented required values.
4. `cd /tmp/cornmark-<slug>/backend && uv sync`
5. `cd /tmp/cornmark-<slug>/frontend && pnpm install`
6. Do all subsequent work inside the worktree only.

Caveats:

- Worktrees share the configured services (PostgreSQL, RabbitMQ, Docker Compose stack via `.env`) and dev database state. Do not run `reset_demo`, destructive migrations, or stack-wide restarts unless the task calls for it.
- Landing the work (AGENTS.md): small changes — run relevant checks, commit and push directly; larger changes — test locally, push the branch, open a PR, have a subagent review it, fix findings, wait for CI, then merge.
- After the work is merged or pushed to `main`, always redeploy per the user directive: pull `main` in the primary checkout, then `CORNMARK_VERSION=$(git describe --tags --always --dirty) docker compose up -d --build` (ADR 0134 version stamp) (plus `docker compose exec web python manage.py migrate` and `cd frontend && pnpm build` when applicable). Never run destructive cleanup such as `docker compose down -v`.
- Cleanup when done: `git worktree remove /tmp/cornmark-<slug>` and delete the local task branch.
