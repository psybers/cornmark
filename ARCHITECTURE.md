# CornMark architecture

## Purpose and authority

This document explains system boundaries, data flows, integrity controls, and unresolved design choices. [PLAN.md](PLAN.md) is authoritative for functionality, phases, milestones, and acceptance gates. Phases 0–19 are implemented and verified through their acceptance gates — see [docs/PROGRESS.md](docs/PROGRESS.md) for recorded evidence; live Canvas read/passback verification remains an open release blocker. M7 direct-upload PDF assignments (Phases 20–24) is confirmed post-release scope in PLAN.md; it is planned, not implemented — the M5/M7-specific boundary notes below describe the confirmed direction, not current code. [DEVELOPMENT.md](DEVELOPMENT.md) covers setup/change procedures; [TESTING.md](TESTING.md) covers verification; [AGENTS.md](AGENTS.md) defines agent working instructions.

## System shape

One repository contains a Django/DRF backend and React/TypeScript/Vite frontend. PostgreSQL is the application database and authoritative store for application jobs/progress/audit. RabbitMQ delivers task messages to Celery workers. The confirmed deployment is a user-managed server using Docker Compose with persistent private file storage.

```mermaid
flowchart LR
    B[Browser: React] --> P[Same-origin reverse proxy]
    P --> S[Built frontend assets]
    P --> D[Django / DRF]
    D --> DB[(PostgreSQL)]
    D --> F[(Private PDF and crop volume)]
    D --> R[RabbitMQ]
    R --> W[Celery workers]
    W --> DB
    W --> F
    W --> L[Canvas API]
    W --> O[Local PDF / OCR processing]
    D --> L
```

Django may perform connection validation; bulk sync, downloads, exam processing, and exports run as persisted jobs. Node is a development/build dependency, not a production application server. RabbitMQ is the selected broker. No external OCR service or separate Celery result backend is selected; application job records supply progress/results.

## Ownership and boundaries

All modules below are implemented; check `docs/PROGRESS.md` for verification status per phase.

| Module | Responsibility |
|---|---|
| `backend/config/` | Django settings, URLs, web entry points |
| `backend/apps/accounts/` | Custom user, superadmin account administration, instructor-initiated passwordless staff-account creation (ADR 0130), sessions |
| `backend/apps/courses/` | Course membership and shared authorization policies |
| `backend/apps/lms/` | Typed provider adapter, Canvas implementation, fake implementation, encrypted connection lifecycle |
| `backend/apps/storage/` | Private storage interface and local-volume implementation |
| `backend/apps/jobs/` | Application job persistence, Celery tasks/routing, recoverable dispatch, retries/progress/cancellation |
| `backend/apps/assignments/` | Configuration revisions, submissions/attempts, publication, eligibility |
| `backend/apps/exams/` | Templates, batches, pages, candidates, OCR, identity review |
| `backend/apps/grading/` | Decimal scoring, transactional saves/audit, review and export services |
| `frontend/src/` | React routes/components, centralized API client, generated types |
| `frontend/e2e/` | Browser workflows with real API/database and fake LMS |

DRF serializers validate transport input. Permission policies and scoped querysets enforce access. Services enforce business rules and transaction boundaries. Database constraints enforce uniqueness and relationships. React renders server results and retains editable input; it does not own authoritative score math, permissions, or Canvas credentials.

### M5 code-projects boundary (Phases 14–15 implemented; Phase 16 in progress)

PLAN.md Phases 14–18 add a course-scoped Python code-project workflow, independent of PDF exam grading, authorizing exactly two exceptions to standing rules: student self-registration and non-PDF (code) submissions. Under [ADR 0038](docs/decisions/0038-student-identity-and-learner-access.md) as amended by [ADR 0045](docs/decisions/0045-course-join-invites-and-auto-approval.md) and [ADR 0128](docs/decisions/0128-ta-student-join-request-decisions.md), students self-register without email verification; one account per email holds per-course join requests that each course's instructors or TAs approve/reject/revoke independently, linking the login to a course roster enrollment — never inferred from claimed email or name, except the ADR 0045 auto-approve rule (exactly-one active provider-backed roster `login_id`/SIS-ID match within the invited course). Joining is by course invite code and pending queues are course-scoped. Approved learners get a distinct, narrowly scoped access policy and no staff privileges; exam authorization is unchanged, though learners may read minimal exam-mapped assignment summaries (name, due date, points, release state) on their coursework list once they have active matched exam work, with feedback controlled by course-wide exam grade release per the ADR 0038 amendment and [ADR 0125](docs/decisions/0125-matched-work-learner-exam-visibility.md).

### Planned M7 boundary (Phases 20–24, not yet implemented)

PLAN.md Phases 20–24 add direct-upload PDF assignments per [ADR 0073](docs/decisions/0073-direct-upload-pdf-assignments.md) and [ADR 0074](docs/decisions/0074-question-page-selection.md). A new `apps/pdfassignments/` app will hold a `PdfAssignment` profile on `lms.Assignment` (`ingestion_mode="student_uploads"`), group models mirroring the ADR 0064 rules, and per-attempt `QuestionPageSelection` records. `Submission` gains a nullable `enrollment` plus `submission_group` FK (exactly one subject) so a group submits once for many enrollments; `SubmissionVersion` gains a `student_upload` source. Outline/rubric configuration, the grading engine, review, and Canvas export are reused unchanged in behavior — PDF assignments are a new ingestion mode of the existing grading domain, not a parallel system. Learner access reuses the M5 student accounts/join approvals; grade visibility for learners is deferred.

Code execution (P16-01, per [ADR 0039](docs/decisions/0039-code-runner-isolation.md), Accepted): student code runs **only** inside gVisor (`runsc`) containers launched by a dedicated `cornmark_runner` service (`backend/cornmark_runner/`, stdlib HTTP server in `server.py`, orchestration in `service.py`) reached over a narrow JSON contract — `GET /healthz` and `POST /v1/runs` — by application workers through `apps/runner/client.py` on the dedicated `runner` Celery queue. It fails closed: no `runsc` runtime or missing sandbox image → refusal, never a runc fallback. Execution containers get `--network none`, an unprivileged user, read-only rootfs, tmpfs scratch, and CPU/memory/PID/output bounds; the wall-clock limit kills the whole container including descendants. Package installs run in a separate gVisor stage on an `internal: true` Docker network whose sole egress is the runner's allowlisting proxy restricted to `RUNNER_PACKAGE_ALLOWED_HOSTS` (default the public PyPI index hosts); requirement lines that could bypass the index are rejected, and resolved versions are frozen via `pip freeze`. Expected outputs and matcher expressions are evaluated in the runner control plane and stripped from the sanitized spec before it enters the sandbox (the harness deletes the spec before student code runs); literals cross the boundary only as a strict tagged-JSON encoding (`cornmark_runner/literals.py`), never pickle. Programming language is abstracted per [ADR 0051](docs/decisions/0051-language-abstraction-for-code-projects.md): `CodeProject.language` selects a `ProjectLanguage` adapter in `apps/projects/languages.py` (authoring/intake) and a `LanguageRuntime` in `cornmark_runner/languages/` (contract validation, images, install scripts, in-sandbox harness entry point); `python` is the only registered language today. The app side (`apps/runner/`) currently provides the contract client and snapshot→payload translation; submission intake, `CodeAttempt`/`TestRun` persistence, eligibility enforcement, and job wiring land in the remaining Phase 16 issues (#144).

## Browser/API contract

- One origin serves React at `/`, JSON at `/api/v1/`, and authenticated private-file endpoints. Vite proxies backend paths in development. Production SPA fallback must preserve API/file errors.
- Browser path vocabulary follows product terminology: exam workflow pages live under `/exams`, direct-upload assignment pages under `/assignments`, and unmapped coursework setup under `/coursework`; shared exam/PDF grading pages resolve their owner from those browser prefixes. `/api/v1/.../assignments` remains the backend contract namespace for the underlying coursework object.
- Use Django database-backed sessions, HttpOnly session cookies, DRF session authentication, and explicit Django CSRF protection, including unauthenticated login. No browser-stored bearer tokens.
- Password recovery is enumeration-safe: signed-out reset requests have uniform responses, persist ID-referenced dispatch intent for known/unknown addresses alike without storing unknown emails, and deliver asynchronously through Celery keeping SMTP/account-delivery timing out of the response path. Bearer reset links require an explicit validated app origin outside debug mode, expire quickly, are retried after locally observed SMTP failure with bounded backoff, and are coalesced/cooldown-limited per account. Signed tokens confirm resets; changing the credential invalidates existing sessions.
- Use snake_case JSON, opaque string IDs, UTC ISO-8601 timestamps, decimal strings, integer revisions, and documented pagination/filter ordering.
- Errors follow `{code, detail, field_errors?, request_id}`. Grading writes carry `expected_revision`; stale edits return HTTP 409 with the current authorized result/revision.
- Generate an OpenAPI schema using drf-spectacular and TypeScript types from that schema with openapi-typescript (ADR 0012). Commit both artifacts and detect drift in CI.
- Preserve unsaved local edits on session expiry, failed requests, and revision conflicts. Only server acknowledgment warrants the saved indicator.
- Accessibility is part of the browser contract: WCAG 2.1 Level AA is the ADA Title II floor and WCAG 2.2 Level AA remains the internal core-workflow target. React/shared components own semantic, keyboard, focus, status-announcement, contrast, target-size, and reflow behavior; backend/API work must expose the text alternatives, structured state, timing/accommodation data, and document metadata those interfaces need. PLAN.md §4 is the normative requirement set and TESTING.md defines evidence.

## Authorization and trust boundaries

The Django superadmin administers login users, and course instructors may create passwordless login users only as part of manually adding course staff under ADR 0130; no password is chosen in that flow and a reset email is queued. Instructors otherwise manage course membership among existing users; Canvas learners are separate records and never automatically become users. Manually added student roster rows are learner records, not login users. Instructor/TA status belongs to a course membership, not a global account role. Django staff/superuser flags must not implicitly grant ordinary course API access or bypass domain invariants through administrative editing.

**Authorized M5 exception (Phase 14, implemented per ADR 0038, amended by ADR 0045 and ADR 0128):** students may self-register for code projects without email verification; one account per email is reusable across courses via per-course join requests decided by each course's instructors or TAs, which link the login to a course roster enrollment — never inferred from claimed email or name, except the ADR 0045 auto-approve single-match rule. Joining is invite-code only and pending queues are course-scoped. Approved learner accounts receive a distinct access policy with scoped querysets and no staff privileges; exam authorization is unchanged, though learners may read minimal exam-mapped assignment summaries on their coursework list once they have active matched exam work, with feedback controlled by course-wide exam grade release per the ADR 0038 amendment and [ADR 0125](docs/decisions/0125-matched-work-learner-exam-visibility.md). See [ADR 0038](docs/decisions/0038-student-identity-and-learner-access.md) and [ADR 0045](docs/decisions/0045-course-join-invites-and-auto-approval.md), with TA decision authority in [ADR 0128](docs/decisions/0128-ta-student-join-request-decisions.md).

Instructors configure course/assignment structure and later exam-template revisions/versions, grade, approve review, and may perform every staff action. Instructors and TAs share initial exam creation, guarded unused-exam deletion, assignment-level regrade-window settings, and scan ingestion/matching, including permitted scan-batch deletion, per ADRs 0129 and 0132. TAs grade and view authorized results, including review and gradebook-import CSV downloads, share answer-grouping analysis lifecycle control (start/cancel/retry) per ADR 0127, and may approve/reject/revoke student join requests per ADR 0128. Four course policies control TA authority for grade release, LMS grade-export mutations, extension management, and learner-roster writes (ADR 0136); independently of those policies, TAs cannot edit setup structure or later template chains, perform post-grading identity corrections, manage staff members or invites, use the generic job-management endpoints, approve review for export, or write the policy settings. Every list, detail, mutation, file/crop request, and job action must enforce course access server-side. Protect the final course instructor from removal.

Treat uploaded PDFs, OCR text, names, comments, and LMS data as untrusted. Validate signatures, limits, page coordinates, and paths; keep files outside public assets. Apply processing CPU/memory/time limits and private cache/content headers. Identity crops receive the same access/retention controls as full submissions.

Keep encrypted Canvas tokens and encryption keys server-side. Validate approved LMS hosts and download/redirect destinations, block prohibited network destinations, and never forward credentials to arbitrary hosts. Logs must omit secrets, credential-bearing URLs, document contents, identity OCR text, and student comments. Operational procedures belong in DEVELOPMENT.md.

## Data flows and integrity boundaries

### LMS import

An instructor connects Canvas; a designated connection serves each course. Normalize external identity within its provider/institution/course context. Course-level roster sync works independently of assignment submissions and preserves available Canvas/SIS identifiers, including leading zeros. Provider sync owns connection-scoped roster rows. Instructor-entered manual student rows (ADR 0130) are connectionless CornMark-native roster records marked as manual; sync reconciliation and roster-match auto-approval never treat them as provider evidence, though staff may explicitly link them during join approval.

Persist sync/download progress and errors. Repeated jobs must not duplicate courses, students, attempts, or files. Partial pagination failures cannot delete absent records. Retain previous submissions/history on resubmission, revoked credentials, and roster changes. PDFs remain usable after source URLs expire.

### Uploaded exams

1. Select an existing Canvas assignment and sync its course roster.
2. Upload/version the blank PDF template; mark name/ID rectangles using normalized coordinates and preview alignment on scans. Per-leaf-question regions may also be marked on the same revision; they only frame the grading workspace's default view and are excluded from identity crops/OCR.
3. Upload PDF batches. Split consecutive packets using exactly the pinned template page count, preserving blank pages. Page-count-incompatible uploads are held for explicit batch correction; staff may reorder or explicitly ignore source pages, but only effective layouts forming complete fixed-size packets may split. Never create incomplete packets or combine trailing pages across batches.
4. Preserve source PDFs and ordered source-page provenance. Duplicate uploads and student collisions must not silently create replacements.
5. Process private identity crops with a local OCR adapter. A unique institutional-ID match is stronger evidence than a name suggestion; ambiguous/conflicting evidence stays unresolved. OCR failure retains the manual path.
6. Verify Matches shows every candidate across batches, including confirmed and unmatched packets. Instructor/TA confirmation/override links the packet to a course enrollment and creates a submission version transactionally. Bulk confirmation checks the exact candidate set and current revisions.

Unconfirmed packets cannot be graded/exported and are ignored for grading — they produce no submission and do not block review approval or export. Confirmed packets may be graded while other packets await matching; only scan batches still queued/processing or failed mid-split block assignment-wide review approval and export until their matches resolve (ADR 0077). New batches reopen verification and invalidate review/export eligibility.

A post-grading identity correction requires instructor impact review, explicit confirmation, audit, and conflict checks. Scores and history follow the corrected packet; another student's active work cannot be overwritten. Invalidate review/export snapshots atomically. How to repair an already completed remote export remains open below.

### Configuration and grading

Only leaf questions are graded; parent totals derive from descendants. Publishing requires valid leaf configuration and totals equal to the Canvas maximum. Published configuration is immutable; unpublishing is allowed only before grading exists. Serialize configuration changes against the first save. Once grading has begun, score-neutral rubric amendments remain allowed in place — adding entries and editing titles/descriptions/sibling order (ADR 0067); points, reparenting, deletion, scoring settings, and outline structure stay locked.

Use Python `Decimal` and Django `DecimalField`. Grading inputs permit up to two decimal places; reject more precise inputs. Calculated values requiring rounding use `ROUND_HALF_UP` to two decimal places. JSON points remain strings. The plan defines additive, deductive, manual, adjustment, and bounds behavior; do not duplicate scoring logic in the client.

One current result exists per submission version/question. There is no draft state: every persisted result is `graded` on save, and `graded_at` records the first save. A transactional conditional revision update writes inputs, authoritative score, and append-only history together. Handle concurrent creation under the unique constraint. Different questions save independently; same-question stale writes conflict rather than overwrite. Multi-grader coordination uses advisory five-minute soft claims per user/version/question, renewed by an open grading workspace. Matrix next-ungraded prefers unfinished work claimed by the requester (including jointly claimed work), while workspace next-ungraded preserves cyclic forward order and can reach the requester’s unfinished claims on wrap; both steer away from cells claimed only by others. Matrix question columns expose active claimant display names as a staff-only snapshot so graders can coordinate manually while applicable ungraded answers remain; claims never lock direct navigation or result writes and are released once every applicable answer for a question is graded (ADR 0144, visibility amended by ADR 0145, completion release amended by ADR 0147).

Keep immutable submission versions and their files: attempt number, provider submission/file identities, source type, object keys, checksums, and attachment order are never rewritten once recorded, and resubmissions create new versions rather than mutating existing ones. The exception is provider-mirrored metadata on a version — score, excused, and submitted_at — which the LMS itself mutates after submission (for example, when work is graded), so submission sync may refresh those fields on the same attempt; a provider submission ID that changes attempt number is rejected as a per-record conflict instead. Mirrored-metadata changes are not separately audited: the provider remains authoritative and resync reconciles them, while CornMark-authored grading decisions use the append-only result/audit records described above. Replacement attempts require acknowledgment and fresh grading; retain old work. Progress uses eligible active versions and published leaves, with missing, excluded, failed, and graded states separate.

### Review and export

Review uses fully graded eligible active submissions for total-score statistics and displays its denominator/omissions. Per-question statistics independently use a question's complete eligible applicable population once every applicable answer is graded; partial question distributions are withheld while graded/applicable denominators remain visible. Statistics, CSV, and Canvas payloads share authoritative totals. Missing work does not silently become zero. CSV output must escape spreadsheet formulas.

Review approval and export previews bind to current results/identity eligibility. Only staff permitted by the course grade-export policy explicitly trigger export of totals to the selected existing Canvas assignment; review approval remains instructor-only (ADR 0136). Persist approved snapshots and per-student outcomes; retry failed items without repeating successful items. Recheck authorization, revisions, assignment-wide match completion, and provider-backed roster identity before each remote write. CornMark-native/manual roster people are locally gradable but not LMS people: their export items terminate as `NOT_SENT` without a provider call and their generated local keys are omitted from gradebook-import CSV output. Do not export comments by default.

Local transactions cannot make remote writes atomic. Report uncertain provider outcomes and reconcile before retrying. A correction/new batch blocks remaining writes but cannot undo a write already accepted by Canvas.

## Job and storage lifecycle

Celery with RabbitMQ owns delivery/execution; PostgreSQL Job/JobItem records own progress, attempts, cancellation, outcomes, and audit. Publish after commit and persist dispatch intent with the job so publication failures/crashes can be recovered. A post-commit hook alone is insufficient for reliable dispatch; the recovery mechanism is decided in [ADR 0017](docs/decisions/0017-job-dispatch-and-recovery.md) and amended by [ADR 0148](docs/decisions/0148-job-trigger-broker-acknowledgement.md): job triggers are acknowledged on consumer receipt, while a Celery beat sweeper republishes jobs whose `dispatch_pending` intent outlives a grace period plus stalled/interrupted running jobs.

Treat delivery/execution as potentially duplicated. Use idempotent bounded work units and database guards against concurrent duplicate effects. Configure/test acknowledgments, redelivery, publisher confirmation, durable queues/messages, retries/backoff, worker-loss recovery, and graceful shutdown. Do not claim exactly-once processing or blindly retry uncertain Canvas writes.

Separate expensive PDF/OCR job routing from routine job work with bounded worker concurrency and resource/time limits; in the reference deployment, acknowledged job-trigger worker pools are also process-separated from ordinary late-acked Celery tasks so the latter cannot wait unacknowledged behind multi-hour jobs (ADR 0148). Most job kinds execute items serially in position order. Answer grouping explicitly opts into bounded intra-job parallelism because answer items are independent; PostgreSQL claims, heartbeats, cancellation, idempotency, and finalization remain authoritative (ADR 0149). M5 code execution adds a further separation (implemented in P16-01): student submissions run on a dedicated execution service over a defined contract on its own `runner` queue, never inside application workers (ADR 0039). Messages contain internal record IDs; workers load current database state and private files, checking permissions/eligibility before effects. Cancellation is cooperative between units. Keep RabbitMQ credentials private and access restricted to application infrastructure. Persist broker data and test recovery alongside application records/files; PostgreSQL remains the recovery source for application intent.

No request-spawned background threads and no database transactions held across Canvas network calls. Reprocessing produces reviewable proposals rather than silently replacing confirmed data.

Portable assessment packages follow the same lifecycle: bounded synchronous upload inspection only, then persisted PostgreSQL Job/JobItem export generation or per-assessment import execution. Generated/staged `.cornmark.zip` bytes live in private storage with server-generated keys and short expiry; metadata rows may remain after byte deletion. The ZIP reader is a single trust boundary enforcing path/count/size/compression/manifest/checksum rules before domain importers revalidate PDFs, images, references, and target cleanliness. Package bytes and assessment answer material are never logged (ADR 0142).

Preserve templates, source batches, derived PDFs, identity crops, and their database references. Cleanup must respect retained versions and active jobs. Back up database and private volumes consistently; validate restoration before release.

## Architecture Decision Records

[docs/decisions/](docs/decisions/README.md) records significant choices and their rationale. Follow the index’s numbering, template, statuses, and supersession rules. This document owns the current system overview; ADRs own decision history; PLAN.md remains authoritative for requirements. Link a new/replacement ADR when changing architecture rather than silently rewriting past rationale. Accepted planning records do not claim implementation or verification.

## Open decisions and plan gaps

All architecture decisions needed for implementation were resolved during the phases and recorded as ADRs; the items below are the only ones still open. They are operational/deployment questions, not unresolved design choices — resolve them before go-live; record approved decisions as ADRs and update the plan when its defaults, requirements, or gates change.

| Topic | Remaining detail / needed by |
|---|---|
| Deployment policy | Off-host backup destination, named operational owners, retention/deletion/audit periods, and a TLS-terminated deployment rehearsal; before production (procedures in [docs/operations.md](docs/operations.md), P10-03) |
| Live Canvas verification | Authorized test course/token for live read/passback verification; release blocker per PLAN.md — fake-adapter evidence does not establish live compatibility |
| Live gVisor-boundary verification | `tests/runner/test_live.py` requires a Linux host with `runsc` + the built sandbox image (`RUNNER_LIVE=1`); must be run and recorded on the deployment host before the Phase 16 gate (ADR 0039 implementation otherwise complete in P16-01) |

Resolved during implementation (kept for traceability): runtime/dependency versions ([ADR 0010](docs/decisions/0010-backend-toolchain-versions.md), [0011](docs/decisions/0011-frontend-toolchain-versions.md)), web server/routing ([0013](docs/decisions/0013-reference-deployment-and-routing.md)), recoverable dispatch via the Celery beat sweeper ([0017](docs/decisions/0017-job-dispatch-and-recovery.md)), PDF library ([0018](docs/decisions/0018-pdf-validation-and-private-file-import.md)), OCR engine ([0019](docs/decisions/0019-local-ocr-engine-and-match-evidence.md)), decimal capacity ([0014](docs/decisions/0014-decimal-point-capacity.md)) and upstream precision ([0015](docs/decisions/0015-upstream-point-precision.md)), export reconciliation ([0035](docs/decisions/0035-export-reconciliation-and-repair.md)) and in-flight race policy ([0036](docs/decisions/0036-export-in-flight-race-policy.md)), code-runner isolation ([0039](docs/decisions/0039-code-runner-isolation.md)).

The plan's single gating sequence puts Phase 3 before the grading engine (Phase 6), although Phase 3 includes post-grading correction integrity. Implement/test candidate matching integrity in Phase 3; record the dependency and complete real grading/export integration evidence in Phases 6/9. Do not claim an earlier mock proves the later integration. This interpretation was confirmed with the user on 2026-11-16 (P03-01): the Phase 3 gate is unchanged and no plan modification is required.
