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

- Treat the primary checkout as shared and read-only. Never stash, reset, commit, or otherwise disturb changes you did not make there.
- Worktrees share the configured services (PostgreSQL, RabbitMQ, Docker Compose stack via `.env`) and dev database state. Do not run `reset_demo`, destructive migrations, or stack-wide restarts unless the task calls for it.
- Always update tests and documentation as part of the change — `docs/PROGRESS.md`, and DEVELOPMENT.md/TESTING.md/PLAN.md or an ADR when behavior or decisions change. Do not leave docs stale.
- After the work is merged or pushed to `main`, always make sure the local main is up to date.
- Cleanup when done: `git worktree remove /tmp/cornmark-<slug>` and delete the local and merged remote task branch.
