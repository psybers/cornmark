---
name: pr-review
description: Review a CornMark PR or branch diff against repo rules before merge (runs as a subagent)
argument-hint: "[PR number or branch name]"
subagent: true
---

Review the pull request or branch diff for CornMark before it is merged. This is a read-only review — do not modify files, commit, or push.

## Identify the change

- If the argument is a PR number, use `gh pr view <n> --json title,body,files` and `gh pr diff <n>`.
- If the argument is a branch name, diff it against `origin/main`.
- If no argument is given, review the current branch: `git log origin/main..HEAD` and `git diff origin/main...HEAD` (use `...` three-dot for the merge-base diff).
- Read the PR/commit messages and any linked PLAN.md phase or ADR for intended scope.

## Review against repo rules

Read `AGENTS.md` first — it is the authoritative agent rules file — then check the diff against:

- **Scope**: stays within the stated task/phase; no future-phase features, unrelated refactors, or unapproved infrastructure/dependencies.
- **Privacy**: no real student names, student/SIS IDs, or direct identifiers anywhere (code, tests, fixtures, docs, comments, commit messages); synthetic data only (e.g. `Alex Doe`, `00000001`). No secrets or credential-bearing URLs.
- **Contract**: API changes regenerate `contracts/openapi.json` and `frontend/src/api/schema.d.ts` together; generated files are not hand-patched to hide drift.
- **Data integrity**: Decimal fields/decimal-string API representations; immutable versions and append-only history preserved; atomic result+audit saves with revision checks; no grade reassignment through generic edits.
- **Authorization**: server-side course scoping on every endpoint; TA/instructor permission boundaries respected; learner roster records are not login users.
- **Jobs**: Celery work publishes after commit with recoverable dispatch intent; task messages carry record IDs, not secrets/documents; worker-side permission/eligibility checks.
- **Migrations**: safe, non-destructive, consistent with models; custom user model precedes initial migrations (historical).
- **Tests**: meaningful coverage of rejection paths and independently calculated expectations; no mocks standing in for required integration/broker evidence; tests worker-isolated under pytest-xdist.
- **Docs**: `docs/PROGRESS.md` updated with verification results; DEVELOPMENT.md/TESTING.md/PLAN.md or a numbered ADR updated when behavior or decisions changed; ADRs follow `docs/decisions/README.md` and don't contradict PLAN.md.

## Output

Report findings ordered by severity (blocker / should-fix / nit), each with `file:line` references and a short explanation. End with a verdict: **approve**, **approve with nits**, or **changes requested**. If the diff is clean, say so explicitly rather than inventing findings.
