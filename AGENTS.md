# CornMark agent instructions

These repository instructions apply to Codex, Devin, GitHub Copilot, and other coding agents. Phase 0 foundation code exists (`backend/`, `frontend/`, `contracts/`, `docker-compose.yml`); do not assume later-phase modules, commands, or services exist — check `docs/PROGRESS.md` and the tree first.

## Start here

1. Read [PLAN.md](PLAN.md), the authoritative requirements, phases, milestones, and acceptance gates.
2. Read [ARCHITECTURE.md](ARCHITECTURE.md) for boundaries/open decisions, [DEVELOPMENT.md](DEVELOPMENT.md) for current setup/commands, and [TESTING.md](TESTING.md) for verification.
3. Inspect files and existing changes. Read `docs/PROGRESS.md` if present. It records implementation state; document existence does not mean a phase is complete.
4. Identify the earliest incomplete phase and work within its scope. Finish its gate before starting a dependent phase. Break large phases into reviewable tasks.

If documents conflict, PLAN.md governs product intent. Surface material contradictions; do not silently choose a weaker rule. Do not modify requirements merely to fit your implementation. User-approved decisions must be reflected in PLAN.md and affected supporting documents.

## Work protocol

- State the task, relevant gate, dependencies, and intended verification before making substantial changes.
- Inspect existing code/configuration before choosing paths or commands. DEVELOPMENT.md distinguishes planned mechanisms from executable commands. Never invent successful tool output.
- Use documented defaults for routine implementation choices. For an unresolved consequential decision, ask before implementing dependent behavior; continue independent authorized tasks. Record significant architecture choices as numbered ADRs following [docs/decisions/README.md](docs/decisions/README.md) and its template. Include context/problem, actual options considered, decision, rationale, consequences/tradeoffs, status, and affected gates. Do not invent historical evaluations or mark unresolved proposals accepted. Update the index and affected documentation; preserve old decisions with supersession links. An ADR cannot override PLAN.md or authorize its own scope change.
- Implement a coherent slice: migrations/domain services, API contract, generated client types, UI, and meaningful tests as applicable. Do not add future-phase features, unrelated refactors, or unapproved infrastructure.
- Keep mocks explicit. A UI placeholder, screenshot, or passing mock does not complete a persistence/integration acceptance gate.
- Preserve unrelated user changes. Do not reset work, delete unrelated data, expose secrets, or run production seed/reset operations. Commit only when requested or authorized; keep commits small and phase-scoped. When a request contains several distinct tasks, make a separate logical commit per task (or per coherent slice) rather than one combined commit.

## Worktree workflow

Always do repository work in a dedicated git worktree, never directly in the primary checkout. This keeps sessions isolated from each other and from uncommitted user changes.

- Start with `git fetch origin`, then `git worktree add /tmp/cornmark-<slug> -b <branch> origin/main`, choosing a short unique `<slug>` for the task. Do all work inside that worktree only — never edit files in the primary checkout or in any other worktree.
- Treat the primary checkout as shared and read-only. Never stash, reset, commit, or otherwise disturb changes you did not make there.
- A worktree does not share ignored local state. Copy `.env` (or set the documented env vars) and run `cd backend && uv sync` / `cd frontend && pnpm install` inside the worktree before running commands; never commit `.env` or other secrets.
- Worktrees share the same configured services (PostgreSQL, RabbitMQ, and the Docker Compose stack via `.env`). Tests use their own test database, but be careful with shared dev state: do not run `reset_demo`, destructive migrations, or stack-wide restarts.
- Always update tests and documentation as part of the change — `docs/PROGRESS.md`, and DEVELOPMENT.md/TESTING.md/PLAN.md or an ADR when behavior or decisions change. Do not leave docs stale.
- Land the work as follows:
  - Small changes: run the relevant checks, then commit and push directly.
  - Larger changes: run the relevant tests locally first to catch issues, push the branch, and open a PR; have a subagent review the PR (provide the PR number to it), fix any necessary changes it finds, wait for CI to complete, then merge the PR.
- After the work is merged or pushed, clean up: `git worktree remove /tmp/cornmark-<slug>` and delete the local task branch. Then, if the change affects the running app, rebuild/redeploy as needed — e.g. `CORNMARK_VERSION=$(./scripts/version.sh) docker compose up -d --build` (the version arg stamps the image per ADR 0134), `docker compose exec web python manage.py migrate`, and `cd frontend && pnpm build` when built frontend assets are served by the stack. Do not run destructive cleanup such as `docker compose down -v`.
- Always redeploy after pushing to `main` (user directive): pull `main` in the primary checkout, then `CORNMARK_VERSION=$(./scripts/version.sh) docker compose up -d --build` so the running stack matches `origin/main` and carries the correct version stamp.

## Architecture guardrails

Use only the stack and boundaries established in PLAN.md: Django/DRF, PostgreSQL/Django migrations, React/TypeScript/Vite, the selected UI/PDF tools, and Celery workers with RabbitMQ and PostgreSQL-backed application job/progress/audit records. Python owns authoritative rules; React consumes the versioned API.

- Create the custom user model before initial migrations.
- Use DRF validation, scoped querysets/course permissions, service-layer invariants, and database constraints together.
- Use Django sessions/CSRF including login; no browser-stored bearer tokens or hand-rolled session cryptography.
- Update OpenAPI and generated TypeScript types with API changes; run the drift check. Do not manually repair generated files to hide a contract mismatch.
- Use Python Decimal/Django DecimalField and decimal strings in API/client edits. Inputs allow at most two decimal places; calculated rounding is half-up to two decimals.
- Bulk sync/download/PDF/OCR/export runs as Celery tasks through RabbitMQ; keep application job state authoritative in PostgreSQL. Publish after commit with recoverable dispatch intent, guard duplicate/concurrent execution, and check cancellation/permissions/eligibility within workers. Route heavy PDF/OCR separately; task messages contain record IDs, not secrets or documents. No request-spawned threads or database transactions held over external network calls.

## Accessibility requirements

- Treat accessibility as a release requirement for every new or changed user-facing workflow. WCAG 2.1 Level AA is the ADA Title II floor; WCAG 2.2 Level AA remains the stronger internal target for core workflows. PLAN.md §4 is authoritative; TESTING.md defines required evidence.
- Use native semantic elements and shared accessible primitives before custom widgets/ARIA. Custom interactions must implement accurate names, roles, states, relationships, and the complete expected keyboard model.
- Every pointer, drag-and-drop, spatial drawing/resizing, text-selection, hover, pan/zoom, and scroll-container interaction needs a keyboard-operable alternative; spatial editing also needs precise numeric/form controls where accuracy matters. Never create keyboard traps.
- Keep focus visible and predictable across routes, dialogs/popovers/transient editors, validation, deletion, pagination, and dynamic updates. Use persistent labels/instructions, programmatic errors, appropriate live regions/status text, and visible non-shortcut controls.
- Do not convey essential information only through color, hover, `title`, tooltips, truncation, icon glyphs, images, charts, PDFs, scans, crops, or spatial position. Provide meaningful text/data equivalents or an explicit supported accommodation path; best-effort OCR is not automatic compliance.
- Preserve contrast, permanent inline-link distinction, target-size minimums, timed-workflow accommodations, shortcut disable/remap/scope behavior, and usability at 200%/400% zoom and 320 CSS px. Include proportionate accessibility tests/manual evidence in the same change; an axe pass alone does not complete the requirement.

## Security and authorization requirements

- The Django superadmin administers login users. No public signup or account-creation invitations; instructors may add existing users to courses and, under ADR 0130, may manually add course staff from the roster page with passwordless account creation plus queued reset delivery when needed. Staff flags do not imply ordinary course access. Learner roster records — including manually added student rows — are not login users, and learner-backed accounts cannot be promoted into course staff through course staff membership paths. **Authorized M5 exception (ADR 0038, amended by ADR 0045 and ADR 0128):** students may self-register for code projects; one account per email is reusable across courses, and access is granted per course through instructor/TA-decided student join requests — normally requiring explicit approval linked to a course roster enrollment, never inferred from claimed email/name/student ID, except the ADR 0045 auto-approve rule (exactly-one active provider-backed roster `login_id`/SIS-ID match within the invited course, on claimed email or claimed student ID per ADR 0110). Joining is by course invite code; pending queues are course-scoped.
- Authorize every course list/detail/mutation, job action, PDF/crop request, CSV download, and export server-side. TAs cannot edit structural setup or later template revisions/versions, perform post-grading identity corrections, manage staff membership or invites, use generic job-management endpoints, approve review for export, or write course staff-action policies; TA grade release, LMS export, extension management, and learner-roster writes are policy-gated per ADR 0136. They may create/delete unused exam configurations and edit assignment-level regrade windows per ADR 0132 and upload/delete scan batches and match packets per ADR 0129 and approve/reject/revoke student join requests per ADR 0128. Review and gradebook-import CSV downloads are member-readable, and answer-grouping run start/cancel/retry is shared by instructors and TAs per ADR 0127. Preserve the final instructor.
- Keep PDFs/crops private and tokens encrypted/server-side. Enforce host/redirect restrictions, file validation/limits, safe paths, processing resource bounds, CSRF, secure sessions, and throttling as required by PLAN.md.
- Do not log/commit secrets, credential-bearing URLs, student PDFs, identity OCR, student names/IDs, or comments. Use synthetic data; demo mode never writes to live Canvas.
- Never include real student names, student/SIS IDs, or other direct student identifiers anywhere in the repo — code, tests, fixtures, docs, `docs/PROGRESS.md`, comments, commit messages, or PR text. When documenting an example or evaluation, use obviously fake names/IDs (e.g. `Alex Doe`, `00000001`) instead.
- Treat names/comments/provider text as untrusted. Keep course data out of unauthorized errors and generated examples.

## Data-integrity requirements

Use PLAN.md §3 for complete rules; these are high-risk reminders:

- Preserve source page provenance, blank pages, immutable versions, and append-only history. Split complete packets by template page count; reject incomplete batches.
- OCR only suggests identity. Instructors or TAs verify all matches, can override, and resolve unmatched packets. Unconfirmed packets are not gradable.
- Confirmed packets can be graded while other candidates await verification; unconfirmed candidates are ignored for grading and do not block review approval/export. Only batches still queued/processing or failed mid-split block those steps.
- Scores follow the packet after an audited instructor identity correction. Block unresolved student collisions; preserve history and invalidate review/export. Do not reassign through generic record editing.
- Only leaf questions score. Enforce publication totals and lock setup after grading begins. Every persisted result is graded on save; graded zero, missing, and excluded are distinct.
- Save results and audit entries atomically with revision checks; stale same-question edits return conflicts. Preserve local edits for explicit resolution; never silently overwrite.
- Export only approved current totals on explicit action by staff permitted under the course grade-export policy to the selected existing Canvas assignment. Recheck eligibility before writes; record partial/uncertain outcomes. Do not silently zero missing work or retry potentially accepted writes without reconciliation.

## Verification and code quality

- Follow TESTING.md and the current PLAN.md gate. Run focused checks, then required gate checks. Use PostgreSQL independent-connection transaction tests for races; SQLite/mocked races are insufficient. Use real RabbitMQ/Celery tests for broker delivery, publication failures, duplicate processing, and worker recovery; eager execution alone is insufficient.
- Test rejection paths for permissions, invalid data, stale revisions, partial failures, and recovery, as applicable. Use independently calculated score expectations.
- Maintain typing, lint/format checks, readable service boundaries, migrations, API artifacts, accessible keyboard interactions, and tests appropriate to the change. Do not bypass failing checks or loosen domain constraints to satisfy a test.
- Record unrun checks with reasons. No test credential/tool access means unverified, not passed. Mock Canvas/OCR evidence does not establish live compatibility or recognition accuracy.
- Do not mark a phase complete until its gate passes. Phase 3's post-grading correction dependency is flagged in ARCHITECTURE.md; do not claim later grading/export integration is complete early.

## Handoff and documentation

Update `docs/PROGRESS.md` once created with task/phase status, exact commands and outcomes, blockers, decisions, demo steps, and the next task. Maintain relevant architecture/development/testing guidance when behavior or tooling changes. For architecture changes, include the applicable ADR link and record implementation/verification status separately from the ADR’s decision status. Keep requirements in PLAN.md rather than duplicating them throughout the repository.

End a work report with implemented behavior, changed files, verification results, limitations/open decisions, and the next actionable task. Distinguish code complete, verified, and blocked. Do not publish, deploy, or perform live LMS actions merely because the corresponding implementation exists; follow the user's authorization and explicit export controls.

## Operational notes learned from sessions

- CI frontend vitest occasionally fails with a single random keyboard/timing-sensitive test (observed in `QuizQuestionGradePage`, `ExamTemplatePage`, `CodeProjectAttemptPage` — different file each time, passes locally and on rerun). Treat a scattered single-test frontend failure as likely flake: verify locally, then `gh run rerun <id> --failed`.
- GitHub does NOT run `pull_request` workflows when the PR has merge conflicts (the merge ref can't be created) — events are silently dropped and `gh pr checks` shows nothing. Resolve the conflict first (usually `docs/PROGRESS.md`, since every PR appends entries there).
- Docker stack hardcodes `DJANGO_DEBUG=0`, so `seed_demo` refuses inside containers — run it from the host with env exported, then copy `backend/private-files/` into the Docker volume (`/data/private-files`) or PDFs/crops 404.
- Browser preview proxies need their per-session origin in `DJANGO_CSRF_TRUSTED_ORIGINS`.
