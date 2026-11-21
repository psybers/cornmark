# Gradely architecture

## Purpose and authority

This document explains system boundaries, data flows, integrity controls, and unresolved design choices. [PLAN.md](PLAN.md) is authoritative for functionality, phases, milestones, and acceptance gates. This document describes the intended architecture; implementation is in progress (Phase 0 foundation exists in `backend/` and `frontend/`; most modules below are still planned). [DEVELOPMENT.md](DEVELOPMENT.md) covers setup/change procedures; [TESTING.md](TESTING.md) covers verification; [AGENTS.md](AGENTS.md) defines agent working instructions.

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

The directory layout below mixes existing modules (`config/`, `apps/accounts/`, `apps/courses/`, `apps/core/`, `apps/lms/` adapter seam + fake adapter/fixtures, `frontend/src/`) with planned modules; check `docs/PROGRESS.md` for implementation status.

| Module | Responsibility |
|---|---|
| `backend/config/` | Django settings, URLs, web entry points |
| `backend/apps/accounts/` | Custom user, superadmin-only account creation, sessions |
| `backend/apps/courses/` | Course membership and shared authorization policies |
| `backend/apps/lms/` | Typed provider adapter, Canvas implementation, fake implementation, encrypted connection lifecycle |
| `backend/apps/storage/` | Private storage interface and local-volume implementation |
| `backend/apps/jobs/` | Application job persistence, Celery tasks/routing, recoverable dispatch, retries/progress/cancellation |
| `backend/apps/assignments/` | Configuration revisions, submissions/attempts, publication, eligibility |
| `backend/apps/exams/` | Templates, batches, pages, candidates, OCR, identity review |
| `backend/apps/grading/` | Decimal scoring, transactional saves/audit, review and export services |
| `frontend/src/` | React routes/components, centralized API client, generated types |
| `tests/e2e/` | Browser workflows with real API/database and fake LMS |

DRF serializers validate transport input. Permission policies and scoped querysets enforce access. Services enforce business rules and transaction boundaries. Database constraints enforce uniqueness and relationships. React renders server results and retains editable input; it does not own authoritative score math, permissions, or Canvas credentials.

## Browser/API contract

- One origin serves React at `/`, JSON at `/api/v1/`, and authenticated private-file endpoints. Vite proxies backend paths in development. Production SPA fallback must preserve API/file errors.
- Use Django database-backed sessions, HttpOnly session cookies, DRF session authentication, and explicit Django CSRF protection, including unauthenticated login. No browser-stored bearer tokens.
- Use snake_case JSON, opaque string IDs, UTC ISO-8601 timestamps, decimal strings, integer revisions, and documented pagination/filter ordering.
- Errors follow `{code, detail, field_errors?, request_id}`. Grading writes carry `expected_revision`; stale edits return HTTP 409 with the current authorized result/revision.
- Generate an OpenAPI schema using drf-spectacular and TypeScript types from that schema with openapi-typescript (ADR 0012). Commit both artifacts and detect drift in CI.
- Preserve unsaved local edits on session expiry, failed requests, and revision conflicts. Only server acknowledgment warrants the saved indicator.

## Authorization and trust boundaries

Only the Django superadmin creates login users. Instructors manage course membership among existing users; Canvas learners are separate records and never automatically become users. Instructor/TA status belongs to a course membership, not a global account role. Django staff/superuser flags must not implicitly grant ordinary course API access or bypass domain invariants through administrative editing.

Instructors configure assignments, manage exam ingestion/matches, grade, approve review, and export. TAs grade and view authorized results; they cannot edit setup, manage members, or export. Every list, detail, mutation, file/crop request, and job action must enforce course access server-side. Protect the final course instructor from removal.

Treat uploaded PDFs, OCR text, names, comments, and LMS data as untrusted. Validate signatures, limits, page coordinates, and paths; keep files outside public assets. Apply processing CPU/memory/time limits and private cache/content headers. Identity crops receive the same access/retention controls as full submissions.

Keep encrypted Canvas tokens and encryption keys server-side. Validate approved LMS hosts and download/redirect destinations, block prohibited network destinations, and never forward credentials to arbitrary hosts. Logs must omit secrets, credential-bearing URLs, document contents, identity OCR text, and student comments. Operational procedures belong in DEVELOPMENT.md.

## Data flows and integrity boundaries

### LMS import

An instructor connects Canvas; a designated connection serves each course. Normalize external identity within its provider/institution/course context. Course-level roster sync works independently of assignment submissions and preserves available Canvas/SIS identifiers, including leading zeros.

Persist sync/download progress and errors. Repeated jobs must not duplicate courses, students, attempts, or files. Partial pagination failures cannot delete absent records. Retain previous submissions/history on resubmission, revoked credentials, and roster changes. PDFs remain usable after source URLs expire.

### Uploaded exams

1. Select an existing Canvas assignment and sync its course roster.
2. Upload/version the blank PDF template; mark name/ID rectangles using normalized coordinates and preview alignment on scans.
3. Upload PDF batches. Split consecutive packets using exactly the template page count, preserving blank pages. Reject incomplete batches; do not combine trailing pages across batches.
4. Preserve source PDFs and ordered source-page provenance. Duplicate uploads and student collisions must not silently create replacements.
5. Process private identity crops with a local OCR adapter. A unique institutional-ID match is stronger evidence than a name suggestion; ambiguous/conflicting evidence stays unresolved. OCR failure retains the manual path.
6. Verify Matches shows every candidate across batches, including confirmed and unmatched packets. Instructor confirmation/override links the packet to a course enrollment and creates a submission version transactionally. Bulk confirmation checks the exact candidate set and current revisions.

Unconfirmed packets cannot be graded/exported. Confirmed packets may be graded while other packets await matching, but any unresolved/unverified/conflicting candidate blocks assignment-wide review approval and export until confirmed or explicitly excluded with a recorded reason. New batches reopen verification and invalidate review/export eligibility.

A post-grading identity correction requires instructor impact review, explicit confirmation, audit, and conflict checks. Scores and history follow the corrected packet; another student's active work cannot be overwritten. Invalidate review/export snapshots atomically. How to repair an already completed remote export remains open below.

### Configuration and grading

Only leaf questions are graded; parent totals derive from descendants. Publishing requires valid leaf configuration and totals equal to the Canvas maximum. Published configuration is immutable; unpublishing is allowed only before grading exists. Serialize configuration changes against the first save.

Use Python `Decimal` and Django `DecimalField`. Grading inputs permit up to two decimal places; reject more precise inputs. Calculated values requiring rounding use `ROUND_HALF_UP` to two decimal places. JSON points remain strings. The plan defines additive, deductive, manual, adjustment, and bounds behavior; do not duplicate scoring logic in the client.

One current result exists per submission version/question. Explicit draft/graded status distinguishes an ungraded answer from a graded zero. A transactional conditional revision update writes inputs, authoritative score, and append-only history together. Handle concurrent creation under the unique constraint. Different questions save independently; same-question stale writes conflict rather than overwrite.

Keep immutable submission versions and their files: attempt number, provider submission/file identities, source type, object keys, checksums, and attachment order are never rewritten once recorded, and resubmissions create new versions rather than mutating existing ones. The exception is provider-mirrored metadata on a version — score, excused, and submitted_at — which the LMS itself mutates after submission (for example, when work is graded), so submission sync may refresh those fields on the same attempt; a provider submission ID that changes attempt number is rejected as a per-record conflict instead. Mirrored-metadata changes are not separately audited: the provider remains authoritative and resync reconciles them, while Gradely-authored grading decisions use the append-only result/audit records described above. Replacement attempts require acknowledgment and fresh grading; retain old work. Progress uses eligible active versions and published leaves, with missing, excluded, failed, draft, and graded states separate.

### Review and export

Review uses fully graded eligible active submissions and displays its denominator/omissions. Statistics, CSV, and Canvas payloads share authoritative totals. Missing work does not silently become zero. CSV output must escape spreadsheet formulas.

Review approval and export previews bind to current results/identity eligibility. Only an instructor explicitly triggers export of totals to the selected existing Canvas assignment. Persist approved snapshots and per-student outcomes; retry failed items without repeating successful items. Recheck authorization, revisions, and assignment-wide match completion before each remote write. Do not export comments by default.

Local transactions cannot make remote writes atomic. Report uncertain provider outcomes and reconcile before retrying. A correction/new batch blocks remaining writes but cannot undo a write already accepted by Canvas.

## Job and storage lifecycle

Celery with RabbitMQ owns delivery/execution; PostgreSQL Job/JobItem records own progress, attempts, cancellation, outcomes, and audit. Publish after commit and persist dispatch intent with the job so publication failures/crashes can be recovered. A post-commit hook alone is insufficient for reliable dispatch; the recovery mechanism is decided in [ADR 0017](docs/decisions/0017-job-dispatch-and-recovery.md): a Celery beat sweeper republishes jobs whose `dispatch_pending` intent outlives a grace period.

Treat delivery/execution as potentially duplicated. Use idempotent bounded work units and database guards against concurrent duplicate effects. Configure/test acknowledgments, redelivery, publisher confirmation, durable queues/messages, retries/backoff, worker-loss recovery, and graceful shutdown. Do not claim exactly-once processing or blindly retry uncertain Canvas writes.

Separate expensive PDF/OCR routing from routine sync/export work with bounded worker concurrency and resource/time limits. Messages contain internal record IDs; workers load current database state and private files, checking permissions/eligibility before effects. Cancellation is cooperative between units. Keep RabbitMQ credentials private and access restricted to application infrastructure. Persist broker data and test recovery alongside application records/files; PostgreSQL remains the recovery source for application intent.

No request-spawned background threads and no database transactions held across Canvas network calls. Reprocessing produces reviewable proposals rather than silently replacing confirmed data.

Preserve templates, source batches, derived PDFs, identity crops, and their database references. Cleanup must respect retained versions and active jobs. Back up database and private volumes consistently; validate restoration before release.

## Architecture Decision Records

[docs/decisions/](docs/decisions/README.md) records significant choices and their rationale. Follow the index’s numbering, template, statuses, and supersession rules. This document owns the current system overview; ADRs own decision history; PLAN.md remains authoritative for requirements. Link a new/replacement ADR when changing architecture rather than silently rewriting past rationale. Accepted planning records do not claim implementation or verification.

## Open decisions and plan gaps

These are not new defaults. Resolve them when the affected implementation begins; record approved decisions as ADRs and update the plan when its defaults, requirements, or gates change.

| Topic | Unresolved detail / needed by |
|---|---|
| Runtime and dependencies | Compatible versions, formatter, web server and reverse-proxy implementations; Phase 0 or first affected phase. Python PDF library resolved by [ADR 0018](docs/decisions/0018-pdf-validation-and-private-file-import.md) (pypdf) |
| Task execution settings | Celery/RabbitMQ versions, acknowledgment/redelivery and retry settings, queue routing/capacity, and recoverable dispatch mechanism; Phase 0 setup / Phase 2 reliability gate |
| Local OCR | Resolved: RapidOCR/PP-OCRv4 engine, alignment/normalization/confidence approach by [ADR 0019](docs/decisions/0019-local-ocr-engine-and-match-evidence.md); real-scan re-evaluation evidence due in P03-05/P03-07 |
| Numeric storage | Resolved: field capacity by [ADR 0014](docs/decisions/0014-decimal-point-capacity.md) and upstream >2-decimal provider values rejected per-item by [ADR 0015](docs/decisions/0015-upstream-point-precision.md) |
| Export reconciliation | Resolved: per-student outcomes, read-back reconciliation of uncertain writes, retry of definite failures only, corrective re-export for wrong-student repair (ineligible stale targets require explicit retract (provider grade-clear, never a posted 0)/leave), Gradely-approved totals authoritative over remote edits — by [ADR 0035](docs/decisions/0035-export-reconciliation-and-repair.md); implementation in P09-04/05 |
| Export races | Resolved: sequential per-item writes with per-write recheck of revision/approval/destination/blockers/item total, stop-on-invalidation, no rollback of accepted writes — by [ADR 0036](docs/decisions/0036-export-in-flight-race-policy.md); implementation in P09-04/05 |
| Deployment policy | Actual resource/upload limits, session lifetime/throttle settings, TLS/proxy arrangement, retention/deletion/audit periods, backup ownership/schedule and recovery targets; before production |

The plan's single gating sequence puts Phase 3 before the grading engine (Phase 6), although Phase 3 includes post-grading correction integrity. Implement/test candidate matching integrity in Phase 3; record the dependency and complete real grading/export integration evidence in Phases 6/9. Do not claim an earlier mock proves the later integration. This interpretation was confirmed with the user on 2026-11-16 (P03-01): the Phase 3 gate is unchanged and no plan modification is required.
