# CornMark — Product and Implementation Plan

**Status:** Implemented; all phases verified through their acceptance gates — see [docs/PROGRESS.md](docs/PROGRESS.md) for recorded evidence. Live Canvas read/passback verification remains an explicit release blocker pending an authorized test environment; this plan's acceptance criteria are unchanged.

CornMark is a web application for instructors and teaching assistants to grade PDF submissions, including scanned handwritten work, with question-based rubrics. It imports Canvas course rosters and submissions, processes uploaded exam scans into student-matched submissions, supports coordinated grading, and exports reviewed totals.

This document defines the product scope, default decisions, dependencies, and acceptance gates for implementation by humans and AI agents. Defaults are actionable unless explicitly marked **blocking**. Do not treat an unanswered preference as a reason to stop independent work.

## 1. Product scope and release milestones

The primary workflow is **connect → sync course roster → import LMS PDFs or upload/split/match exam scans → outline → rubric → grade → review → export**.

- **Instructor:** connects an LMS account, manages course membership and manual roster entries, syncs the student roster, configures exams/templates, uploads and matches scans, edits rubrics, grades, reviews, and exports.
- **Teaching assistant (TA):** accesses assigned courses, views PDFs, creates/deletes unused exam configurations, edits assignment-level regrade-window settings, uploads/deletes scan batches, matches packets to students, grades, reviews course results, previews exports, downloads review/gradebook-import CSV files, and duplicates assessment configuration into courses they staff when the source course is one they instruct. Course staff-action policies control whether TAs may also release grades, export grades to the LMS, manage student extensions, and update the learner roster (ADR 0136). Regardless of those policies, TAs cannot manage staff members or invites or grading-setup edit-policy settings, change existing assignment structure/rubrics except where the effective grading-setup editing policy allows, alter later template revisions/versions, perform post-grading identity corrections, or approve review for export.
- **Observer:** a course-scoped read-only delegate who can view exactly what selected students can see, without student submission, staff, or notification authority. Instructors select observed students; LMS observer roles provision observer access with no default student targets (ADRs 0137, 0143).
- **Operator / Django superadmin:** deploys and maintains the Docker Compose installation and administers login users through Django admin. Instructors may also create passwordless login accounts while manually adding course staff (ADR 0130) or observers (ADR 0137). Staff course access remains explicitly course-scoped; imported or manually added students do not become login users.

| Milestone | Phases | Demoable outcome |
|---|---|---|
| M0: Reproducible foundation | 0–1 | A fresh checkout supports authenticated instructor/TA demo accounts and reproducible PDF fixtures. |
| M1: Assignment preparation | 2–5 | An instructor syncs a roster, imports LMS PDFs or splits/matches exam batches, and publishes a valid outline and rubrics. |
| M2: Grading MVP | 6–8 | Multiple graders safely grade, resume work, and resolve conflicting edits. |
| M3: Release candidate | 9–10 | An instructor reviews and exports verified totals; deployment and recovery are documented and tested. |
| M4: Grouped grading pilot | 11–13 | An instructor or TA groups similar answers per leaf question and grades each group as a unit, with every answer retaining its own editable result. |
| M5: Code projects | 14–18 | Students self-register (instructor-approved) and submit Python projects; instructors/TAs author tests and criteria, grade attempts in an isolated runner, and release feedback course-wide. |
| M6: Regrade requests | 19 | Learners dispute released grades per item; instructors and eligible TAs resolve with audited history, and post-export changes trigger targeted Canvas re-export. |
| M7: Direct-upload PDF assignments | 20–24 | Approved learners upload PDF submissions directly in CornMark (individual or group); instructors/TAs grade them with the exam outline/rubric pipeline, and instructors export reviewed totals to Canvas. |
| M8: Quizzes | 25–29 | Approved learners take instructor-authored online quizzes (typed questions, auto-grading where configured, staff review, publish, Canvas export) linked to ordinary Canvas assignments. |
| M9: Fixed-length PDF assignments | 30–33 | Instructors supply a fixed template PDF with marked question regions; learners upload same-layout PDFs that are validated against the template, graded with the existing pipeline, and eligible for answer grouping. |
| M10: Observer access | 34 | Observers securely view selected students’ learner-facing coursework in read-only mode; instructors manage selections, and LMS observer roles start untargeted. |

M2 is a usable internal grading pilot. M3 is required before production use. M4, M5, M6, M7, M8, and M9 are post-release enhancements on parallel tracks; none gates the M3 release candidate. Security and accessibility are requirements throughout, not tasks deferred until release.

### Included in the first release

- Canvas REST API v1 through an LMS adapter; one institution per deployment.
- Desktop-first web UI; responsive navigation and usable narrow-screen layouts.
- PDF submissions from Canvas and instructor-uploaded scanned-exam PDFs in multiple batches.
- Course-level Canvas roster sync before exam matching; blank exam templates uploaded by course staff with instructor-marked name/ID regions; template-based splitting, OCR-assisted roster matching, and a review/override page.
- Nested question outlines, additive or deductive rubrics, rubric groups and copying.
- Question-by-question grading, manual scores, adjustments, comments, saved views, revision history, and progress.
- Course-scoped instructor/TA membership, review statistics, member-readable CSV downloads, and policy-gated LMS total-score export.
- A fully offline demo/test path that never calls a live LMS.

### Explicitly deferred

- Scanner hardware integration and non-PDF image uploads. Scanners produce PDFs uploaded by instructors.
- Automatic/AI grading, plagiarism detection, annotations drawn on PDFs, and student-facing portals — except the authorized M10 observer read-only workflows (ADRs 0137, 0143), the authorized M5 code-project student workflows (self-registration, submission, and post-release feedback), the M7 direct-upload PDF-assignment student workflows (self-service upload/resubmission and group management, plus released-grade visibility and regrade requests per ADR 0115), the M8 quiz student workflows (self-service quiz taking and post-release grade visibility), matched-work learner exam visibility (exam entries appear only for learners with active matched exam work; grades/feedback appear after course-wide release; ADRs 0070, 0125), the Phase 19 regrade-request surfaces, and source annotations on code attempts. Answer-content recognition is in scope only for the Phases 11–13 similar-answer grouping aid — review and grade-propagation support, never automatic scoring. OCR/recognition otherwise remains limited to identity assistance; handwriting recognition quality is not guaranteed.
- Non-PDF submissions — except M5 Python source-file/ZIP code-project submissions — multiple independent assessments of the same answer, and grader-score aggregation.
- Live collaborative text editing, WebSockets, automatic export, and hard or automatic work locking/claiming — except the user-approved advisory, time-limited soft grading claims in ADR 0144 that steer next-ungraded distribution without locking grading writes.
- Multi-institution tenancy, institutional SSO, additional LMS implementations, LMS rubric passback, and localized interfaces.

## 2. Architecture and implementation defaults

**Confirmed stack:** Django backend and React frontend. Keep both in one repository, with an explicit HTTP API between them. Python owns business rules, persistence, authorization, LMS access, and background work; React owns browser interactions.

Choose compatible stable versions during Phase 0, record them, and commit both dependency lockfiles. This is a proposed stack, not a claim that any particular dependency version is current.

| Concern | Default |
|---|---|
| Backend | Django with Django REST Framework (DRF) |
| Frontend | React + TypeScript + Vite; React Router for application navigation |
| Persistence | PostgreSQL, Django ORM, and Django migrations |
| UI | Tailwind CSS with shared accessible React components |
| PDFs | PDF.js through `react-pdf`; rendered in the browser |
| Outline/rubric ordering | `@dnd-kit/core` and `@dnd-kit/sortable`, plus keyboard/button alternatives |
| Authentication | Django authentication, database-backed sessions, and Argon2id password hashing |
| Background work | Celery workers with RabbitMQ as the message broker; PostgreSQL Job/JobItem records remain authoritative for application progress, outcomes, and audit |
| Backend tests | pytest + pytest-django; PostgreSQL for database integration/concurrency tests |
| Frontend tests | Vitest + React Testing Library; Playwright for browser workflows |
| Tooling | uv for Python dependencies; pnpm for frontend dependencies; Ruff, mypy with django-stubs, ESLint, formatter, CI |
| API contract | Versioned REST API, OpenAPI schema via drf-spectacular, generated TypeScript API types |
| Exam processing | Python PDF processing and an OCR adapter in the worker; private source PDFs, derived PDFs, and identity crops; local processing by default |
| Initial deployment | Reverse proxy serving built React assets and routing API/private files to Django; Django web process + Celery workers + RabbitMQ + PostgreSQL + persistent private PDF volume; user-managed server with Docker Compose (confirmed deployment target) |

Use Django's session and password facilities; do not hand-roll session cryptography. Create a custom Django user model before the first migration. Keep course roles in course membership, independent of Django staff/superuser flags. Privileged administrative tools must not bypass domain invariants or provide ordinary course access implicitly.

Node is needed for frontend development/builds, not as a production application server. A different hosting target may require object storage and a managed worker; isolate those concerns behind interfaces.

### Repository and service boundaries

- `backend/config/`: Django settings, URL configuration, and web entry points.
- `backend/apps/accounts/`: custom user, superadmin account administration plus instructor-initiated passwordless staff-account creation (ADR 0130), authentication endpoints, and session lifecycle.
- `backend/apps/courses/`: course membership and shared course authorization policies.
- `backend/apps/lms/adapter.py`: typed Python adapter protocol and normalized data structures.
- `backend/apps/lms/canvas.py`: provider pagination, mapping, throttling, and errors; fake adapter beside it.
- `backend/apps/storage/`: private PDF storage interface and local-volume implementation.
- `backend/apps/jobs/`: persisted application jobs/job items, Celery tasks/routing, recoverable dispatch, and progress/retry/cancellation services.
- `backend/apps/assignments/`: submission versions, outline/rubric configuration, publication, and eligibility.
- `backend/apps/exams/`: template revisions, upload batches, page provenance/splitting, identity crops, OCR adapters, and roster match review.
- `backend/apps/grading/`: pure Python score calculations using `Decimal`, transactional saves, audit, review, and export services.
- `frontend/src/`: React routes, shared UI, feature components, and a centralized API client/generated types.
- `tests/e2e/`: Playwright tests against the real frontend, Django API, PostgreSQL, and fake LMS.

DRF serializers validate transport input, permission policies enforce access, and services enforce business rules inside appropriate transactions. Scope list querysets as well as detail/object access; object permissions alone do not secure list results. ORM constraints backstop uniqueness and referential integrity. UI components never call Canvas directly or compute authoritative grades.

Keep these as modules in one repository; no separate microservices are needed.

### API, session, and frontend contract

- Serve the browser app and backend under one origin: React routes at `/`, JSON API at `/api/v1/`, and authenticated PDF streaming through Django endpoints. SPA fallback must never intercept API/file errors. In development, Vite proxies backend paths to Django.
- Use Django sessions with DRF session authentication; do not introduce browser-stored bearer tokens. The session cookie is HttpOnly and secure in production. Provide a CSRF bootstrap flow and send Django's CSRF token on unsafe requests, including login/logout. Explicitly protect unauthenticated login endpoints against CSRF; do not assume DRF's authenticated-session checks cover them.
- Default API permissions require authentication. Exceptions such as login are explicit and still validated/throttled. All course data requires course authorization.
- Generate and validate an OpenAPI schema and TypeScript types from the backend contract. Commit the schema/types and check for drift in CI. Add contract changes before wiring a dependent frontend feature; do not duplicate model definitions by hand.
- Use consistent snake_case JSON fields, opaque string IDs, UTC ISO-8601 timestamps, decimal strings for points, integer revisions, and paginated collections with documented ordering/filter parameters. Convert naming only at a deliberate client boundary if needed.
- Standardize errors as `{code, detail, field_errors?, request_id}`. Grading saves include `expected_revision`; stale writes return HTTP 409 with the current authorized result/revision. Document authentication/CSRF failure codes so the UI handles expired sessions without discarding input.
- The API returns authoritative scores and states. Keep editable decimal values as strings in React; do not use JavaScript floating-point calculations for persisted/exported grades.
- Implement compare-and-swap updates and audit writes in Django `transaction.atomic()` blocks with conditional updates and appropriate locking. Handle concurrent first-result creation under a database unique constraint. Serialize configuration locking and first grading saves to prevent publication/edit races.
- Use Celery with RabbitMQ for task delivery/execution. Keep PostgreSQL Job/JobItem records authoritative for user-visible progress, attempts, cancellation, outcomes, and audit; Celery task state is not the application record. A separate Celery result backend is not required for this workflow and is not selected.
- Publish task messages only after the related database transaction commits. Persist dispatch intent with the application job so failed/missed publication can be detected and recovered after process/broker failure; a post-commit callback alone does not make database commit and message publication atomic. Select/document the dispatch recovery mechanism during Phase 2.
- Assume duplicate delivery/execution is possible. Use idempotent bounded tasks, database-backed duplicate/concurrent-execution guards, bounded retries/backoff, and explicit worker-loss recovery. Configure/test acknowledgment, redelivery, publisher confirmation, durable queue/message persistence, and shutdown behavior; none provides exactly-once external effects.
- Route expensive PDF/OCR work separately from routine sync/export work so long tasks do not consume all worker capacity. Pass internal record IDs, not PDFs, credentials, or student identity text, in task messages; load current authorized state and private files within workers. Apply task/process resource/time limits and bounded concurrency.
- Cancellation is an application state checked between work units, not a promise that forcefully terminating a worker undoes side effects. Recheck authorization/configuration and export eligibility before external writes. Do not start background threads from HTTP views or hold database transactions open during LMS network calls.

### LMS contract and sync behavior

Product terminology distinguishes the shared coursework object from workflows attached to it: **coursework** is the generic LMS-imported or CornMark-local record that carries identity, points, and availability; **assignment** is reserved for direct-upload PDF assignments; exam browser routes use `/courses/:courseId/exams/:assignmentId/…`, direct-upload assignment routes use `/courses/:courseId/assignments/:assignmentId/…`, and unmapped coursework setup uses `/courses/:courseId/coursework/:assignmentId/setup`. API paths/model names remain unchanged unless separately migrated.

The adapter supports `get_self`, paginated course/assignment/roster/submission listing, authorized file retrieval, and total-grade updates. Include provider, external course/assignment/user IDs, attempt number, timestamps, score scale, and typed errors in normalized data. Scope calls with their connection and external course/assignment IDs rather than assuming IDs are globally unique. Provider-specific knowledge lives behind the `apps.lms` provider registry and normalized adapter contract (ADR 0089): stored/API vocabulary is provider-neutral (`lms_submissions`, `lms` source type, `lms_open_at`/`lms_due_at`, gradebook export), and additional providers register a spec plus an `LMSAdapter` implementation — additional implementations themselves remain deferred scope.

- A connection belongs to one instructor. Courses have their own membership and are not visible to every installation user.
- Deduplicate provider courses within the configured institution. Persist the course's designated sync connection; another instructor's token must not silently replace it.
- Course display settings — name, description, term, and year — default to provider-supplied values refreshed on sync. Instructors, not TAs, may override any of them per course; every page that displays this data uses the effective values (ADR 0063).
- Anonymous grading is a per-course CornMark toggle (not LMS-synced). When enabled, every staff-facing grading surface shows a stable random per-enrollment identifier instead of the learner's real name; learner-facing surfaces always show the real name, and the course roster page always shows real names as the staff identity reference. Exam submissions additionally redact the marked name/ID regions themselves — staff renders of packet/batch pages, packet PDFs, identity crops, and OCR read text show opaque black boxes or blanks rather than the student's handwriting (ADR 0066). Stored audit snapshots keep real names (ADR 0065).
- Course rubric defaults are instructor-owned CornMark settings for new leaf questions: default scoring method (additive/deductive/manual), allow-negative, and allow-over-max. Existing leaf questions keep their own configuration; defaults apply only when a question is created (ADR 0068).
- Courses choose who may create/update outlines and rubrics: a course-wide `grading_setup_edit_policy` (`instructors_only` default / `all_staff`) with a nullable per-assignment override that inherits the course default live. Only instructors can change either setting; TAs can read them. The effective policy gates outline editing, rubric editing/copying, and grading-setup publication (ADR 0133); quiz question and code-project authoring keep their existing staff-wide permissions.
- Canvas teacher and TA enrollments may identify courses, but importing a course requires an instructor connection. CornMark TA membership is managed by an instructor, not inferred from a global account role.
- Instructors may instead create CornMark-native courses with no LMS/LTI connection (ADR 0109): any non-learner account can create a course and becomes its instructor, learners join by invite code only, and all assignment types work against the join-approved roster. While an assignment remains unlinked, its point maximum is CornMark-owned and editable under the assessment's existing setup-permission boundary — staff-wide for quizzes and code projects, and grading-setup-policy controlled for scanned exams and direct-upload PDF assignments. Because rescaling is deferred, local maximum edits are pre-work setup corrections: quiz/code-project learner attempts or exam/PDF grading lock the maximum; once linked, provider sync owns the value. Sync, submission import, and grade export stay unavailable until the course is later linked (e.g. by an LTI launch); roster sync never touches native enrollments.
- Sync explicitly on connect and on request; login reads cached data. Opening an assignment may offer a refresh but must not trigger duplicate jobs.
- Use persisted, idempotent jobs with bounded concurrency, pagination, retries/backoff, cancellation between items, and visible progress/errors. Honor provider throttling. Retry only suitable transient failures.
- An incomplete sync must not delete records absent from a partially fetched response. Mark stale/deleted external records only after a successful full reconciliation; preserve grading history.
- Provide course-level roster sync independently of assignments/files, with last successful sync time and actionable missing-identifier warnings. A successful roster sync is required before confirming exam matches; refreshing it preserves confirmed matches and flags enrollment/identity changes for review, which instructors acknowledge per row or in bulk on the roster page. Imported learners never create application login accounts. Instructors may manually add a student, TA, or instructor from the roster page in LMS-linked and disconnected courses (ADR 0130): manual students are CornMark-native roster rows marked as manual, outside provider sync reconciliation and without login access until an explicitly approved join link; manual staff become course members and may create a passwordless login account as described in the authorization rules. Manual roster people are locally gradable but are not LMS people: export workers must not attempt provider writes for their generated local keys, and gradebook-import CSV output omits those keys. Instructors may correct and remove roster people locally (ADR 0131): manual student name/email/SIS fields are editable; provider identity fields stay locked; staff role changes are limited to instructor ↔ TA; unused student rows hard-delete, while rows referenced by grading or workflow history deactivate instead so history is preserved. LMS-backed rows may reappear or regain provider-owned values on the next sync because deletion/edit overrides never write to the LMS. For disconnected courses with no LMS connection (ADR 0109) there is no roster sync — manual rows and join-approved enrollments substitute, and the sync gate does not apply.
- Import roster rows independently of files so missing submissions appear in management views. Empty rosters and assignments are valid states. Preserve Canvas user IDs and available institutional/SIS identifiers separately; absent IDs must not block manual matching.
- Track provider course-section information where available: REST roster sync stores section labels on enrollments and flags changes for review; LTI courses have no roster-wide section source, so the field stays unknown until a learner launch carries a platform-configured `custom.cornmark_section` claim, which updates that learner's enrollment (ADR 0103).
- Separate metadata refresh from file download status. Cache immutable PDF versions; do not depend on expiring LMS URLs after import.
- Credentials remain server-side and encrypted at rest. Revoked/expired tokens produce a reconnect state, not data loss.

## 3. Domain rules and data model

Use UUIDs (or equivalent opaque internal IDs), timestamps, foreign keys, indexes, and database uniqueness constraints. The following is a conceptual schema; refine field types and relations in migrations without weakening the invariants.

| Entity | Required responsibilities / key fields |
|---|---|
| User | Custom Django user model; normalized unique email, name, framework-managed password hash, active flag; no global instructor/TA role |
| Session | Django-managed database session and opaque session cookie; user association, expiry, logout/revocation; never expose session IDs through APIs/logs |
| LmsConnection | Owner, provider, normalized approved base URL, encrypted token/key version, connection status |
| Course / CourseMember | External course identity, designated connection; unique `(courseId, userId)` membership with instructor/TA role |
| Assignment | External identity within course, name, external points, configuration state/version, active grading revision |
| Student / Enrollment | Canvas user ID or CornMark-native manual/join key, available institutional/SIS ID, display/sortable name, enrollment state, roster sync/manual provenance metadata; independent of login accounts |
| ExamTemplate / TemplateVersion / TemplateRevision | Assignment, blank PDF, page count/dimensions, identity-region page and normalized rectangles, processing settings/version; versions are coexisting printable forms (ADR 0058) each with their own revision chain, label, and applicable-question set |
| ScanBatch / ScanPage | Assignment, uploader, immutable source PDF/checksum, source page index, processing state, pinned template version; preserve original ordering/provenance |
| ExamCandidate / CandidatePage | Unmatched candidate packet, ordered references to source pages, template version/revision, split revision/status; exists before student assignment |
| IdentityRead / MatchDecision | Private name/ID crop keys, OCR raw/normalized text and confidence when available, engine version, suggested enrollment/reasons, confirmation/override actor/time/revision |
| Question | Assignment configuration revision, parent, title, position, leaf maximum points, scoring mode, bounds policy |
| RubricGroup / RubricItem | Question revision, ordered group/standalone placement, title/description, signed points; optional group ID on item |
| Submission | Unique `(assignmentId, studentId)` logical record with missing/submitted/excluded state; M7 group submissions key the record to a `PdfAssignmentGroup` instead of an enrollment (exactly one subject) |
| SubmissionVersion / SubmissionFile | Source type (Canvas, uploaded exam, or student PDF upload), nullable external attempt/file IDs, exam candidate provenance, timestamps, immutable private object key, checksum, byte/page count, import status; ordered files per attempt |
| GradingResult | Unique `(submissionVersionId, questionId)` current result, selected items, manual score, adjustment, comment, status, computed score, revision, first/last grader and timestamps |
| GradingResultItem | Relational selected-item links; enforce that items belong to the result's question revision |
| GradingResultEntry | Append-only audit of each save: actor, before/after values or snapshots, revision, timestamp |
| GradingClaim | User + submission version + question, expiry and renewal timestamps; advisory next-ungraded coordination only, never a grading-write lock (ADR 0144) |
| ViewerState | User + submission version + question, file/page, zoom, normalized viewport anchor; separate user + file rotation preference |
| SavedComment | Course + question + author, text, usage metadata; course-authorized suggestions only |
| Job / JobItem | Sync/download/export status, attempts, progress, deduplication key, sanitized errors |
| ExportBatch / ExportItem | Actor, approved score snapshot, external target, result, retry state, timestamps |
| AnswerGroupRun / AnswerGroup / AnswerGroupMember | Phases 12–13: assignment + leaf-question scope, pinned submission-version checksums, question region/template revision, recognizer/processing versions, run status and staleness; per-run group labels and memberships; each eligible answer accounted exactly once as grouped, ungrouped, blank, unreadable, unsupported, or failed |
| AnswerRecognition | Phases 12–13: private answer-crop object key, recognized text/representation, confidence, engine version; same course access and retention protections as IdentityRead, never mixed with identity evidence |
| StudentRegistration | Phases 14–18: self-asserted email/name/password, status (pending/approved/rejected/revoked), approved roster-enrollment link, actor/time audit; never auto-linked by claimed identity |
| CodeProject / ProjectVersion | Phases 15–18: course + linked Canvas assignment, availability/due dates, attempt limit/cooldown, common package requirements, publish state; immutable published snapshots of tests, criteria, configuration, and environment info |
| ProjectTest / ManualCriterion | Phases 15–18: versioned test definitions (name, points, hidden/visible visibility, per-kind student-reveal detail fields, timeout, CLI/function kind, structured cases, matcher expressions) and manual criteria (name, max points, stable identity for score carry-forward) |
| CodeAttempt / TestRun | Phases 16–18: immutable accepted submission (source archive/checksum, attempt number, state, failure taxonomy); per-version run records with per-test status/score and bounded output |
| ManualScore / SourceAnnotation / ProjectRelease | Phases 17–18: per-attempt criterion scores/comments with revision checks; text-range annotations tied to file + immutable attempt; course-wide per-project release events with permanent-open feedback |
| PdfAssignment / PdfAssignmentGroup / PdfAssignmentGroupMember | Phases 20–21: OneToOne profile on the linked Canvas assignment (open/due overrides, group settings, description); optional learner-formed groups over the course roster sharing one submission scope (ADR 0073) |
| QuestionPageSelection / PageSelectionEntry | Phases 22–23: per-attempt leaf-question page selections with audited staff overrides (ADR 0074) |
| Quiz / QuizSyncPrompt | Phases 25–29: quiz profile on a linked ordinary Canvas assignment (open/due overrides, Markdown description, revision counters); Canvas metadata-change prompts for quiz-linked assignments (ADR 0075 pattern) |
| QuizQuestion / QuizQuestionOption / QuizQuestionMatchItem | Phases 26–28: self-referencing question tree (parents group only, leaves carry points/type), per-type option/match-item children, expected-answer and normalization config, Markdown body |
| QuizAttempt / QuizResponse | Phases 27–28: one attempt per roster-linked approved learner per quiz; per-leaf-question typed response payloads (text/numeric/options/ordering/matching/file), draft autosave, deadline freeze, submission state |
| QuizAnswerGrade / QuizGradeEntry | Phases 28–29: per-response score, auto/manual provenance, comment, revision-checked audited saves |
| QuizRelease / QuizImage | Phases 26, 28: course-wide permanent-open grade-release event; private quiz body images referenced by Markdown |

### Exam ingestion and identity matching

**Confirmed requirements:** course-level Canvas roster sync, blank-template-based splitting, multi-batch PDF uploads, instructor-marked name/ID regions, and a match-review page showing the cropped images and suggested student with manual override. OCR-assisted matching is a first-release goal; manual matching must remain fully usable when recognition fails.

- Exam assignments have an ingestion mode: Canvas submissions or uploaded scans. Uploaded exams still link to a Canvas assignment for points and grade passback; no external submission ID is required. **Confirmed:** the instructor selects an existing Canvas assignment; creating Canvas assignments from CornMark is out of scope.
- The instructor uploads a blank PDF template and marks name/ID rectangles on specific pages. Store normalized coordinates, page dimensions, and template version. Preview extracted regions on an actual scan and allow rotation/alignment adjustment; template crops must not silently use invalid coordinates. The instructor may also mark a region per leaf question; these frame the grading workspace's default view for that question and, for uploaded exams, may additionally define the answer region analyzed by Phases 11–13 answer grouping. They are never identity/OCR-identity evidence in any case.
- **Exam versions (ADR 0058):** one exam may have multiple template versions — coexisting printable forms that may differ by content, page order, layout, page count, and question set. Each version owns an independent immutable revision chain (blank PDF, geometry, regions, settings) and an explicit applicable-question set of leaf questions; questions not applicable to a version are excluded from that student's grading denominator and totals. Versions are created by page-permutation auto-derivation (regions remapped through the inverse permutation), copy+adjust onto an uploaded PDF, or from blank. Once an exam has more than one version, each version must mark a version-marker region used for OCR version suggestion at batch upload; the instructor always confirms the version before splitting. Scan batches are segregated by version; every packet resolves identity/question regions through its own version's current revision.
- **Confirmed fixed-length splitting:** every student's ordered packet has exactly the blank template's page count, including intentionally blank pages. Split each batch into consecutive packets of that size; batches must contain complete packets and cannot silently carry leftover pages into another batch. A page count not divisible by the pinned packet size holds the batch for explicit correction rather than splitting it. Staff may reorder source pages and explicitly ignore extraneous source pages in the batch correction workflow, but only a nonzero included-page count exactly divisible by the packet size may be finalized; incomplete packets are never produced. Never discard blank pages automatically. Preview boundaries and allow scalable page-order/boundary correction while preserving the fixed packet size and source provenance; variable-length exams are out of scope. Divisible counts alone do not establish correct boundaries, so provide packet previews for detecting misordered/missing scans.
- Multiple batches append candidates to the same exam. Preserve original PDFs and a mapping from every derived page to batch/source page, including explicitly ignored source pages in correction history. Detect exact duplicate uploads and student collisions across all batches; a new batch never overwrites an earlier submission.
- Run PDF validation/rendering, splitting, crops, and OCR as retry-safe jobs with progress, cancellation, per-candidate failures, resource limits, and recovery after worker restart. Pin processing versions and record results. Template changes create a revision; reprocessing produces reviewable proposals rather than replacing confirmed work.
- Keep OCR behind a typed adapter. Evaluate and select a local engine using representative printed/handwritten identity crops during the exam phase; record accuracy/latency limitations. Do not promise reliable handwriting recognition. External OCR services require a separately approved privacy/deployment decision; never send student images outside the server by default.
- Match only against the course roster. Prefer a unique exact normalized institutional ID; use names as supporting evidence/suggestions. Preserve leading zeros in IDs. Duplicate names/IDs, conflicting name/ID evidence, low confidence, and unknown students remain unresolved. OCR-engine confidence and roster-match confidence are separate concepts.
- **Confirmed verification workflow:** a dedicated **Verify Matches** page appears in the exam grading flow before grading. It shows all candidates across batches, including suggested, unmatched, ambiguous, and already confirmed matches. OCR suggestions require instructor/TA verification, individually or through an explicit bulk action; a high-confidence suggestion alone never makes a packet eligible for grading. Show name/ID crop images, OCR text, suggested student, match reason/confidence, warning state, and a searchable roster override. Include full-packet preview and unmatched/ambiguous/confirmed filters.
- Unmatched candidates remain separate from student submissions and cannot be graded/exported. Confirmation transactionally links a candidate to an enrollment and creates a submission version. A uniqueness check prevents two packets silently mapping to the same student's active exam; require an explicit replacement/duplicate resolution. An instructor or TA may unconfirm a packet back to candidate status; the action is audited, supersedes the packet's submission version (preserved as history), and invalidates review/export snapshots like any other match change.
- Confirmed identity changes are audited and invalidate review/export snapshots. After grading starts, block ordinary reassignment; require a dedicated instructor correction flow with an impact preview, preserved history, and explicit confirmation. Confirmed decision: existing scores follow the corrected packet to the corrected student; preserve the packet, grading inputs/results, and history. Block conflicting active student submissions until explicitly resolved. Apply the identity correction and review/export invalidation atomically; never silently overwrite another student's work.
- Instructors manage later exam-template structure (replacement PDFs, regions/revisions, versions, and crop previews) and post-grading identity corrections. Instructors and TAs create exams through the initial blank-template upload, edit assignment-level regrade-window settings, delete unused exam configurations, manage scan uploads (including permitted batch deletion), splitting corrections, OCR matching, and packet confirmation; TAs can grade confirmed submissions (ADRs 0129, 0132).

### Similar-answer grouping

**Confirmed scope (Phases 11–13 / M4):** grouping similar answers is a review and grade-propagation aid for uploaded-scan exams only — confirmed packets with eligible active submission versions, one selected leaf question at a time. Canvas-imported submissions, unconfirmed packets, and questions without exactly one marked question region are unsupported, not silently approximated.

- The pipeline extracts the answer crop from the correct confirmed packet page, assesses crop quality, recognizes the response with a locally run answer-type-appropriate recognizer, compares safe normalized representations, and proposes reviewable candidate groups. The image remains the source of truth; recognition confidence is evidence, not proof. No external model APIs or runtime model downloads of student data.
- Equivalence is conservative: exact normalized text or selected-choice symbols; mathematical equivalence only where semantics are established under explicitly supported assumptions (e.g. exact rational arithmetic shows `1/2` equals `0.5`); never conflate differing domains, units, variables, signs, or constraints; never execute arbitrary recognized text; no fuzzy similarity or transitive chaining may merge answers on its own. Questions requiring method-based distinctions stay individually reviewed.
- **Supported answer kinds (confirmed):** (1) multiple-choice responses — marked checkbox/radio selections resolved via instructor-reviewed option mark-regions detected on the blank template (ADR 0050); written letter/number choices are deferred and read as unreadable until a resolver is added; (2) short answers, including mathematical expressions where equivalence detection applies (e.g. `0.5` = `1/2`). Other answer kinds are unsupported initially.
- Every eligible answer is accounted for exactly once per run — grouped, explicitly ungrouped, blank, unreadable, unsupported, or failed — and these states stay distinct from missing submissions. Blank is not inferred from recognition failure alone.
- Instructors and course TAs may start, cancel, retry, and view analyses and edit groups (merge, split, move, label, delete), including manual grouping without any machine suggestion. Deleting a group returns its member answers to the ungrouped state; already-saved per-answer scores are unaffected. Machine groups are proposals; uncertainty and omissions stay visible.
- Runs pin the submission-version checksum, question, per-version template revision/regions (ADR 0058 — each packet resolves its own version's marked region; questions not applicable to a version are excluded from that version's answers), and recognizer/processing versions. Membership, version, template/region, or configuration changes mark affected runs stale. Re-running never silently overwrites reviewed manual groupings; prior runs are preserved and stale results are surfaced.
- **Group grading (confirmed):** groups are finalized before grading — partial grouping is normal, and ungrouped responses are graded individually like any other answer. When grading a question, the instructor/TA grades each group as a unit: applying a grade to a group writes each member's own `GradingResult` and audit entries through the standard transactional save path. A member whose locked current result already exactly matches the applied inputs and recomputed score is treated as already applied and is not rewritten, so the group action cannot append a duplicate no-op audit entry. Every member result remains independently editable and overridable at any time, and later membership edits do not rewrite already-saved member scores. Groups themselves carry no score and do not affect review approval or export eligibility.
- Answer crops and recognition text receive the same private-storage, course-authorization, and retention protections as identity crops; identity crops are never accessed or mixed into answer analysis.

### Code projects

**Confirmed scope (M5 / Phases 14–18):** a course-scoped Python code-project workflow, independent of PDF exam grading — exam rules, permissions, review approval, and export are unchanged. This workstream authorizes exactly two exceptions to standing rules: student self-registration for code projects, and non-PDF (code) submissions. An independent workstream — not a prerequisite or successor to Phases 11–13.

**Student identity and access**

- Students self-register without email verification; one account (one `StudentRegistration` identity claim per email) is reusable across courses. Every join submission also claims an institutional student ID, stored on the registration claim and the per-course `CourseJoinRequest` (ADR 0110); standalone registration may collect it optionally to pre-fill the join form. Access is granted per course through `CourseJoinRequest` rows: each course's instructors or TAs approve, reject, or revoke student join requests for *their* course only, and approval links the login to a specific course roster enrollment — or, for courses with no LMS/LTI connection (ADR 0109), to a CornMark-native enrollment created for the learner, since no provider roster exists to pick from; on native courses the claimed student ID becomes the native student's `sis_user_id` so exam packet matching gets institutional-ID evidence. Never link based on claimed email, name, or student ID alone; verify identity out of band — the plan cannot guarantee identity without a separate verification process. No student access until approved; approved learner accounts gain no staff, superadmin, or implicit course access. Manually added student roster rows have no login access unless staff explicitly select that roster row when approving a join request (ADR 0130). Student accounts are managed through the approval workflow and cannot be granted course-staff membership.
- Self-service course joining is invite-only: each course has a reusable, rotatable join code (optionally disabled by the instructor) that resolves to a course-scoped join URL. Generic account creation without a code remains allowed; approved learners use a code-entry page to request additional courses. Pending join queues are course-scoped — instructors see only requests aimed at their course.
- Each course's invite chooses an approval mode: **manual** (every join request waits for instructor approval) or **auto** (a join request is approved immediately only when the registrant's claimed email **or** claimed student ID (ADR 0110) matches exactly one active roster enrollment's `login_id`/SIS user ID in that course; zero or ambiguous matches — including claims that point at different enrollments — fall back to the manual queue). Auto-approval is a deliberate, audited relaxation of the never-infer rule, scoped to that single-match roster check — see ADR 0045. Only provider-roster-backed enrollments count as match evidence: native enrollments on disconnected courses (ADR 0109) store the self-asserted claimed email, while manual rows (ADR 0130) are instructor-entered rather than provider-verified, so neither can auto-approve — disconnected courses use manual approval. Instructors can revoke auto-approved links through the same per-course revoke path.
- Account enumeration must be prevented (uniform responses, throttling, uniform 404 for invalid invite tokens); CSRF-protected, throttled registration and join endpoints; safe password handling via Django's framework-managed hashing.

**Projects, tests, and configuration**

- Instructors and course TAs create and configure code projects, tests, limits, and manual criteria — a deliberate broadening of TA setup permissions for this domain; exam template management, post-grading identity correction, membership, review approval, and export permissions are unchanged.
- Projects link to an existing Canvas assignment (no creation from CornMark). Publication controls and optional open/due dates govern submissions; a submission accepted before the deadline may finish and count after it; staff may regrade existing attempts after the deadline. Staff author a Markdown project description shown to approved students at the top of the project page once the project is published.
- Learner-submitted work may allow late submissions when an effective due date exists (ADR 0117): an `allow_late_submissions` flag plus an optional absolute `late_cutoff_at` (must be later than the effective due; blank = no cutoff) extend the acceptance window past the due time without affecting grading/review/export of accepted work. Per-scope due-date extensions still apply — work received by the extended due is on time, and late timing is measured from it. When late submissions are enabled, an optional late-submission penalty deducts from the learner's final (selected-attempt) score: presets (none, lenient 5%/day cap 25%, standard 10%/day cap 50%, strict 10%/day cap 100%, flat 10% one-time) or a custom policy (one-time deduction, increasing per-interval deduction, or timed thresholds; percent of earned or possible points or fixed points; optional maximum penalty or unlimited; grace period in minutes). The earned score is always preserved separately from the adjusted total; the penalty derives from the counting submission's receipt time versus effective due plus grace, is shown to learners and staff, and the adjusted total is what review approval and LMS export carry.
- Course staff (instructors and TAs) may submit a project on behalf of a roster learner (ADR 0118): the intake path, submission scope (including group submissions), attempt numbering, limits, cooldown, grading, review, and export are identical to a learner submission, and the attempt records `submitted_on_behalf` plus the acting staff member. Staff submissions bypass the acceptance deadline and the learner-facing post-release closure as audited corrections (ADR 0122) — they may be entered after the effective due/cutoff — and the submit dialog offers a checkbox to waive the late-submission penalty for that submission (`late_penalty_exempt`); the receipt timestamp stays truthful and the submission is still reported as late. Learners see the attempt as their own with a "submitted by course staff" note.
- Course sync detects Canvas assignment-metadata changes relevant to linked code projects (`unlock_at`/`due_at` → project open/due dates, `points_possible` → publish-total warning). Each change is presented to staff individually on the course's code-projects page and course overview page (with a per-course badge on the staff course list); accepting a date copies the Canvas value onto the project setting, while points changes are warnings that link to the project for manual total fixes. Assignment names follow Canvas automatically. Decisions are remembered per provider value — a resolved prompt is not re-asked until Canvas changes that field again (ADR 0075).
- Once course-wide project grade release exists, learner submission intake closes even if an ordinary due/late/extension window would otherwise remain open (ADR 0122). Students upload project source as a ZIP archive or any selection of files — the learner UI bundles non-ZIP selections into a ZIP client-side — optionally with `requirements.txt`. The server normalizes archives by stripping wrapper directory prefixes shared by every member while preserving directories that may be Python modules the code imports. Instructors/TAs define common package requirements; student requirements may add to them unless the instructor disables student dependencies for the project, in which case the submission form hides the field and any non-empty student requirement set — the form field or a manifest member in the upload — is rejected so only the instructor-provided packages are installed. Instructor requirements are mandatory; incompatible student requirements produce an explicit submission failure. Packages come only from an operator-approved index — direct URLs, editable/local paths, and policy bypasses are forbidden; installation/builds run isolated with limits; resolved exact versions are recorded so regrading is reproducible.
- Tests support unit-test authoring plus a structured input/output builder for CLI tests and function tests. Function tests name a target function discovered across submitted Python files: exactly one matching file is used; if multiple files match, the only matching file containing an `if __name__ == '__main__':` guard wins, with explicit errors for zero or multiple guards; a missing function is reported explicitly. Function cases may optionally assert exact expected stdout/stderr captured from the call in addition to the return value. Discovery never imports student files into the evaluator; the chosen file executes only inside the student sandbox.
- Function inputs and simple expected outputs accept strings or unquoted Python literal values; authors may instead supply a matcher expression such as `re.match(r'[0-9]+', $result)` evaluated with `$result` bound to the return value in a separate bounded evaluator. Cross-process encoding for literals is safe and typed — never unpickle student-supplied data. Matcher/expression failures are reported to staff without leaking hidden details.
- Calls cross an isolation boundary; student code is never imported into the evaluator process. Each test has a name, points, visibility, and a configurable timeout defaulting to 60 seconds subject to operator-set hard caps.
- Visibility rules (corrected — visibility governs what students see *while working*, before release, and stays in force after release): each test is either **hidden** or **visible**. Hidden tests expose only a positional label — "Hidden 1", "Hidden 2", … numbered in project test order, never the real name — plus points and pass/fail, with zero case/output/diagnostic detail, before and after release. Visible tests show their real name plus whatever detail fields the instructor enables; with no fields enabled students see only name, points, and pass/fail. Revealable fields are per kind: function tests — supplied arguments, expected return value (literal or matcher), actual return value, observed stdout/stderr, expected stdout/stderr; CLI tests — arguments, stdin, observed stdout/stderr and exit code, expected stdout/stderr and exit code; unit tests — captured stdout/stderr/exit code and the test source itself. Hidden test names, source, expected outputs, diagnostics, and captured output must never leak via APIs, job errors, logs, artifacts, or student-readable execution resources; unrevealed fields are filtered server-side on every student path, and reveal flags never widen what the runner stores — they only gate student serialization.
- Instructors/TAs may define any number of manual grading criteria (name + max points). They enter per-attempt scores and optional comments; after release students see criterion names, maximums, awarded scores, and comments.
- Instructors/TAs select a text range in a read-only IDE-like source viewer and add annotations tied to the exact file and immutable submission attempt. Authors may edit/delete their own comments; students view annotations on their own attempts after release.

**Release, attempts, and scoring**

- An instructor or TA releases all grades and feedback for one project to the entire course at once — separate from review approval and LMS export. Before release students see no manual scores, comments, or annotations, but they do see per-test automated outcomes filtered by each test's visibility rules plus the automated total — feedback students can act on while still working. Release adds manual criterion scores/comments, annotations, source files, and combined totals; release is permanent-open for that project: later attempts, grading, and feedback become visible as produced, subject to test visibility rules; release-state enforcement applies to every student API, file, job status, and error path, not merely the UI.
- The graded attempt is the eligible attempt with the highest automated-test score under the current published version, tie-broken deterministically, plus its manual scores. A missing manual score is not zero — a total is incomplete until all criteria for the selected attempt are graded. All attempts are retained. Test/criterion configurations are immutable versioned snapshots; publishing a new version automatically regrades every retained eligible attempt, carries manual scores/comments forward for unchanged criteria, and requires grading of changed or new criteria. Only current-version scores count; automated regrades never consume student retries. Do not approve/export an incomplete selected attempt or select before relevant regrades finish.
- Optional attempt limit and cooldown apply together per submission scope — a student, or their group when grouped — per project; the initial submission counts. Infrastructure, dependency-resolution, and compilation failures never consume an attempt (compilation failures are deterministic and not staff-retryable — ADR 0053). Failure states distinguish invalid source, dependency resolution, compilation, student runtime/test failures, and infrastructure failures.
- Staff permitted by the course extension-management policy may grant assignment extensions per scope (ADRs 0069, 0114, 0136; instructors only by default): code projects get extra attempts added to that scope's attempt limit plus an absolute later deadline override; PDF assignments get an absolute later due-date override only; quizzes get optional extra timed-attempt minutes and/or an absolute later due-date override (PDF targets a student or submission group like projects; quizzes target a single learner). At least one grant component is required. Extended due dates are absolute later overrides — extensions can never shorten the schedule — and must be later than the current effective due. The same submission scope governs enforcement, so a grouped learner uses the group extension rather than an individual one.
- Group submissions are optional per project (ADR 0064): staff set a maximum group size, and approved learners form groups from the course roster — any active roster student may join, including learners without a login account. Group members share the submission, see each other's attempts, and share attempt limits/cooldowns/numbering; solo submissions remain possible. Membership is changeable by members (who may add others and remove teammates, but not themselves — leaving requires a teammate's or staff removal) or staff; a member who leaves keeps attempts they personally submitted but loses sight of the rest, while a member who submitted before leaving still receives the group's grade. Best-attempt selection is per group and the score fans out to every member's export row.
- Operators configure hard limits and safe defaults for upload/archive size, decompression, test count, per-test and total execution time, package installation, CPU, memory, processes, output, disk, queue capacity, and concurrency.

**Isolated execution**

- Student code runs on a dedicated execution service/host provisioned by the operator (it may co-locate with the application host) — the application only talks to it over a defined contract, with a separate queue and concurrency from existing workers. The concrete isolation technology and trust model are recorded in an ADR before implementation; ordinary subprocesses and assumed-secure containers are not sufficient by themselves, and the design must fail closed when protections are unavailable.
- The runner control plane is protected: never mount application files, credentials, broker/database sockets, or a privileged container socket into submissions. Student processes get no network, an unprivileged identity, a read-only base, an ephemeral filesystem, OS-level CPU/memory/PID/disk/output limits, and an enforced wall-clock kill including descendants. The test evaluator and secret test material stay inaccessible across filesystem/process/network boundaries.
- Package fetches go through a controlled stage restricted to the approved index; requirements syntax and dependencies are validated; package installation and any native builds are themselves treated as hostile code in the same isolation; credentials/metadata access and arbitrary egress are prevented; resolved artifacts/versions are frozen for reproducible regrading. Supported Python version and artifact retention are operator/ADR selections with explicit deployment prerequisites.
- Submissions and results live in private storage as immutable records; PostgreSQL-backed `Job`/`JobItem`, after-commit dispatch intent, RabbitMQ on a dedicated queue, ID-only messages, duplicate guards, worker-loss recovery, and rechecked eligibility — no database transaction spans execution or package fetches. Canvas export adapts/reuses existing export/reconciliation services without treating code submissions as PDF exam results or silently overwriting remote outcomes.

### Direct-upload PDF assignments

**Confirmed scope (M7 / Phases 20–24):** a course-scoped workflow in which approved learners submit a PDF directly in CornMark — individually or as a group — and staff grade it with the existing exam outline/rubric/grading/review/export pipeline. This combines the exam grading domain with the code-project submission model; exam ingestion/matching, answer grouping, and code-project execution are unchanged. Decisions: ADR 0073 (domain model, group submissions, learner access), ADR 0074 (per-attempt page selection), ADR 0098 (draft/published lifecycle).

- Each PDF assignment links to an existing Canvas assignment (the instructor selects it; CornMark never creates Canvas assignments). A `PdfAssignment` profile carries a draft/published lifecycle that gates learner visibility exactly like code projects and quizzes (ADR 0098: publish is a plain state flip, unpublish is refused once submission work exists, drafts 404 for learners), optional open/due overrides — the effective window is the override when set, otherwise the Canvas assignment's cached `unlock_at`/`due_at` — optional group-submission settings, and an optional staff-authored Markdown description shown to approved learners. An `lms.Assignment` already used by an exam or code project cannot also be a PDF assignment.
- Approved learners are the M5 student accounts: self-registered, joined to the course through the instructor/TA-decided student join-request flow (ADR 0038/0045), and linked to a course roster enrollment. The student-access exception is extended to this domain by ADR 0073; exam authorization is unchanged. Learners without an approved login cannot submit but may still be roster members of a group.
- Uploads are single PDF files validated like other private PDFs (signature, configured byte/page limits, encrypted/unprocessable rejection) and stored immutably in private storage with checksum and page count. Learners may resubmit any number of times until the effective due time; every accepted upload creates a new `SubmissionVersion` (`student_upload` source) and the newest attempt is immediately the active gradable version — the last submission is the one graded, with no instructor acknowledgment step. All attempts and their files are retained; grading results on superseded attempts remain as history. Uploads after the effective due time are rejected unless the assignment allows late submissions (ADR 0117 — `allow_late_submissions` plus an optional `late_cutoff_at` later than the effective due; blank cutoff = no cutoff), in which case uploads are accepted until the cutoff and the active version's receipt time drives the optional late-submission penalty described in the code-projects section. The due date never blocks grading, review, or export of accepted work. Once course-wide grade release exists, learner uploads and learner page-selection edits close even if an ordinary due/late/extension window would otherwise remain open (ADR 0122). Staff may view every attempt and its submission history.
- Course staff (instructors and TAs) may upload a PDF on behalf of a roster learner (ADR 0118): same intake validation, submission scope (including group submissions), newest-attempt-wins semantics, grading, review, and export as a learner upload, recorded with `submitted_on_behalf` and the acting staff member. Staff uploads bypass the acceptance deadline and the learner-facing post-release closure as audited corrections (ADR 0122), and offer a checkbox to waive the late-submission penalty for that version (`late_penalty_exempt`); learners see the submission as their own with a "submitted by course staff" note.
- Group submissions follow the code-project group rules (ADR 0064 parity, generalized by ADR 0073): when enabled, approved learners form groups from the course roster — any active roster student may join, including learners without a login account. Members share one submission and its attempt history; membership may be changed by members (add/remove others, no self-leave) or by staff, including the staff ungrouped-student override surface. Attempt scope, submission scope, and score fan-out follow the group; a member who leaves keeps attempts they personally submitted but loses sight of the rest. Group and individual submission scopes never merge.
- A group submits once for many enrollments, so `Submission` gains a nullable `submission_group` reference with exactly one of `enrollment`/`submission_group` set (check constraint plus partial unique constraints). Every roster learner is accounted exactly once — an individual submission or membership in a group submission — and missing group work counts as missing, never as zero. Review, statistics, CSV, and export consume group submissions through the same services as individual ones; the group's total fans out to every member's Canvas export row.
- After each upload, the submitting learner selects which pages of their PDF are relevant to each leaf question. The selection is per-attempt metadata — not grading input and never score-affecting. An empty selection means the whole document. Instructors and TAs may override any selection at any time; every change is audited with actor, time, and previous value. Selection frames the grader's default view only; all pages of the PDF always remain reachable.
- Outline, rubric, publication locking, transactional grading saves with revision checks, review statistics, and policy-gated Canvas export reuse the existing assignment-scoped machinery. Eligibility rules carry over: only the active acknowledged attempt is gradable, exclusions require recorded reasons, and review approval/export bind to the current results revision exactly as for exams.
- Learner grade visibility follows the exam model (ADR 0115, amending the earlier deferral): staff release grades course-wide through the shared assignment release control, after which approved learners see their own active attempt's per-leaf-question scores, selected rubric items, adjustments, and comments plus the full regrade-request history, and may dispute any graded leaf question. Requests target one leaf question on the learner's submission — the shared group attempt for grouped work, where any current member may file — pin the active attempt at filing, allow re-dispute of resolved items, resolve upheld/adjusted/denied through the same transactional grading-save path as exams, and never gate review approval or export. File download/ink variants and exam-style answer-region framing remain exam-only for variable-length work; the fixed-length exception is defined below and by ADR 0121.

### Fixed-length PDF assignments

**Confirmed scope (M9 / Phases 30–33):** a variant of the M7 direct-upload PDF-assignment workflow in which every submission follows one instructor-supplied fixed template — same page count and page geometry — instead of an arbitrary learner-produced document. The instructor uploads a template PDF and marks a region per leaf question, very similar to exam template markup but without name/ID regions, version markers, or multiple template versions, and without any name/OCR matching: students upload their own PDFs directly. Decisions: ADR 0119 (template domain, match rule, revision pinning), ADR 0120 (answer-grouping eligibility). Template management (upload, region markup, replacement) is instructor-only, matching exam template management — the M7 TA broadening does not extend to the template chain.

- A `PdfAssignment` carries a submission-format choice: `variable` (the existing M7 behavior, the default) or `fixed`. All other profile settings — Canvas assignment link, open/due overrides, late submissions, group submissions, description, draft/published lifecycle — are shared unchanged.
- Fixed-length assignments own a single template chain: the instructor uploads a blank/template PDF and marks normalized question regions per leaf question on it (the same `{kind, page, rect}` region contract as exam templates, restricted to the question kind — no name/ID/marker regions exist). Every template or region/setting change creates a new immutable revision; there are no coexisting versions. Learners can download the current template PDF from the assignment page.
- Upload intake additionally validates the submission PDF against the current template revision: page count must equal the template's and each page's MediaBox dimensions must equal the template's recorded page dimensions. Mismatched uploads are rejected with an explicit error before any version is created; the general PDF validation (signature, byte/page limits, encryption/corruption) is unchanged. Each accepted fixed-length version records the template revision it matched.
- There is no per-attempt page selection for fixed-length assignments (pages are fixed by the template); the selection endpoints and UI apply only to `variable` assignments. Grading, review, statistics, regrade requests, grade release, and Canvas export reuse the existing PDF-assignment machinery unchanged, including group submissions and staff on-behalf uploads (which obey the same template match). After course-wide grade release, the learner grade view also shows the learner's own active attempt cropped to the single pinned-template region for each leaf question alongside the existing score/rubric feedback (ADR 0121); crop reads remain approved-learner scoped, fixed-format-only, private, and independent of answer-grouping runs.
- Answer grouping (Phases 11–13 machinery) extends to fixed-length assignments: eligibility covers their active `student_upload` versions with no packet/confirmation requirement, and the marked question region on the pinned template revision defines the answer region on the corresponding page of the student's own PDF. Variable-length assignments, LMS-submission assignments, and uploaded-scan exams keep their existing eligibility rules. Grouping remains a review/grade-propagation aid only — never automatic scoring.

### Quizzes

**Confirmed scope (M8 / Phases 25–29):** a course-scoped workflow in which instructors and TAs author online quizzes of typed questions — with optional sub-question nesting — linked to an ordinary existing Canvas assignment for points and grade passback. Approved learners (M5 student accounts) answer in an online form, may revise answers until the effective due time, and see grades only after staff authorized by the course grade-release policy publish them. The Canvas side is always a normal assignment: quizzes never import or create Canvas quiz/question content — only assignment metadata (name, description, availability window, points) syncs. Decisions recorded in the Phase 25–29 ADRs.

- Each quiz links to one existing Canvas assignment via a `Quiz` profile (same one-per-assignment pattern as `CodeProject`/`PdfAssignment`; an `lms.Assignment` used by an exam, code project, PDF assignment, or quiz cannot carry a second profile). The profile carries optional `open_at`/`due_at` overrides resolved against the Canvas cached `unlock_at`/`due_at`, a staff-authored Markdown description shown to learners, and `revision`/`results_revision` counters for compare-and-swap config edits and grading-currency checks.
- Course metadata sync refreshes quiz display fields from provider values; provider changes to fields that map to quiz settings surface staff review through sync prompts following the ADR 0075 pattern (generalized or quiz-scoped — decided in the Phase 25 ADR). Title/dates/points shown to staff and learners use the effective synced/override values.
- Questions form a tree: a question may nest child questions (sub-questions); only leaf questions carry points and a response type — parents group and display only, mirroring the outline leaf-only scoring invariant. Leaf points use `Decimal` (≤2 decimal places); the quiz cannot be published while the leaf total differs from the assignment's `points_possible`.
- Leaf question types: `short_answer`, `essay`, `numeric`, `file_upload`, `multiple_choice` (select-one or select-many modes), `ordering`, `matching`, and `true_false`. Multiple-choice/ordering/matching carry ordered option/match-item children; ordering and matching record the correct sequence/pairing for grading.
- Every question has a Markdown body that supports instructor-inserted images; images are stored privately and served through authenticated endpoints (never public unauthenticated URLs), with upload validation (type/size) and safe serving.
- `file_upload` leaves let the instructor restrict accepted file types to a subset of the supported catalog (ADR 0111); the learner interface shows the allowed types and the server enforces them on the detected file type at upload.
- Where a type permits it, instructors configure an expected answer for automatic grading: short answer accepts a set of accepted strings plus normalization options — strip surrounding/inner whitespace, case folding, and regular-expression matching (regexes are validated for syntax and bounded complexity at authoring time and executed with resource limits); numeric accepts a value with an optional tolerance; multiple choice records correct options; ordering/matching record the correct arrangement; true/false records the key. Essay and file-upload questions are always manually graded. Partial-credit and per-type exact-match policies are fixed in the Phase 28 grading ADR; ambiguous responses (e.g. ordering partially correct) follow that policy, never silent zero.
- Each approved learner has at most one `QuizAttempt` per quiz. While the attempt is open (published quiz, within the effective window, not yet finalized), the learner autosaves typed responses per leaf question; all edits are permitted until the effective due time, after which the attempt freezes server-side — unless the quiz allows late submissions (ADR 0117), in which case answers stay editable and submittable until the optional `late_cutoff_at` (later than the effective due; blank = no cutoff) and the attempt's receipt time drives the optional late-submission penalty described in the code-projects section. Responses are drafts until the learner submits or the window closes; submission state is visible to the learner. Attempts cannot be started after the effective due time, or after the cutoff when late submissions are enabled. Once course-wide grade release exists, attempts cannot be started, answer/file writes close, explicit submission is rejected, and any in-progress attempt becomes read-only even if an ordinary due/late/extension window would otherwise remain open (ADR 0122).
- A quiz may set an optional per-attempt time limit in whole minutes (ADR 0112): the clock starts only when the learner starts the attempt, the deadline is `min(start + limit, effective due)`, and the attempt auto-submits at that instant — including when the learner has navigated away — with a live countdown shown while taking the quiz. Untimed quizzes keep the freeze-without-auto-submit behavior. On timed quizzes, staff permitted by the course extension-management policy may grant a learner extra whole minutes through that learner's quiz extension (ADR 0138): the stored total extends the attempt deadline — possibly past the due date for that attempt — increasing the total after submission re-opens the attempt so the learner gets extension-minutes-only counted from the instant they next open it, and removing the whole grant during that reopened window closes it again as submitted; a re-opened attempt never opened stays open until grade release closes it. The same extension may independently grant a later quiz due date (ADR 0114); the extension-aware due feeds the attempt deadline clamp, so extra time can still extend a timed attempt past even that later deadline.
- Grading is server-authoritative with `Decimal`: auto-gradable responses score on save/submit via the quiz grading service; essay/file-upload responses and any staff override receive manual scores with comments. Every persisted grade is computed on save (no draft state), saves carry revision checks and write append-only audit entries atomically, and stale same-question edits return conflicts.
- Students never see any score, grade, correctness signal, or answer key before release — response APIs, job statuses, and error paths must not leak grading state. The instructor (or TA per the grading-permission rule) reviews responses, adjusts manual/auto scores, then finalizes the quiz and publishes grades course-wide through a permanent-open `QuizRelease` event (parity with `ProjectRelease`); after release learners see per-question scores, feedback, and configured correct answers for auto-gradable leaf questions on their own submitted attempt (ADR 0087).
- After release, learners may dispute an individual leaf-question grade through a per-question regrade request within the configurable post-release window (parity with the Phase 19 exam/code-project surfaces; ADRs 0085, 0116): at most one open request per attempt+question, any resolved request may be re-disputed, staff resolve upheld/adjusted/denied with a required student-visible note, and `adjusted` re-saves through the same CAS-graded path as manual grading. Accepted Canvas export items whose attempt totals later change are flagged `needs_reexport` for a follow-up batch.
- Canvas export is explicitly triggered by staff permitted under the course grade-export policy (instructors always; TAs when delegated, ADR 0136): after release and eligibility recheck (all roster learners accounted — submitted, missing, or excluded — and all gradable responses scored), totals per enrollment go through the LMS adapter's grade-update path with the same partial/uncertain-outcome recording and reconciliation discipline as code-project/PDF-assignment export. Missing work is never silently zeroed; excluded responses require recorded reasons.
- Quizzes reuse the course authorization model: instructors and TAs author and grade; release and export follow the course staff-action policies (ADR 0136); the Django superadmin and ordinary course members without quiz-relevant roles get nothing. Every list/detail/mutation, file, and export endpoint is course-authorized server-side.

### Outline, rubric, and scoring invariants

1. Only **leaf questions** are graded. Parent points are the sum of descendants and cannot be edited independently. Reparenting must prevent cycles and cross-assignment references.
2. Use Python `Decimal` and Django `DecimalField` for points with up to two decimal places; represent points as decimal strings in JSON and avoid floating-point score drift. Reject grading inputs with more than two decimal places. Round calculated values requiring rounding, including displayed statistics, half up to two decimal places (`ROUND_HALF_UP`); export the authoritative decimal total.
3. A published outline has at least one positive-point leaf, valid ordering, and a leaf total equal to the assignment maximum (provider-owned when linked, CornMark-owned while unlinked). A mismatch blocks publishing/export. Rescaling LMS totals is deferred.
4. Each leaf uses one explicit mode: **additive** starts at zero with nonnegative rubric awards; **deductive** starts at the leaf maximum with nonpositive penalties. Groups organize items only; they do not score or enforce exclusivity. An empty selection is valid in both modes.
5. A leaf must have at least one rubric item or be explicitly configured for manual scoring. Manual mode requires a numeric base score and disables rubric selection for that result.
6. Score = mode base plus selected item values (or manual base) plus signed adjustment. Clamp to `[0, leaf maximum]` by default. Separate instructor-configured `allowNegative` and `allowOverMax` policies relax the corresponding bound.
7. A zero score is not an ungraded result. There is no draft state: every persisted result is `graded` on save, and `graded_at` records the first save. Autosave finalizes each result; later edits preserve the graded status and the original `graded_at`.
8. Persist score inputs, computed score, and audit entry atomically. The server recomputes scores; reject unknown items, invalid decimals, stale revisions, and unauthorized fields.

### Configuration and submission versioning

- Outline and rubrics are editable drafts until **Publish grading setup** validates the whole assignment.
- Before any grading exists, an instructor can unpublish and edit. After grading begins, structural/point changes stay locked for the first release, with one exception: score-neutral rubric amendments remain allowed — instructors may add rubric items/groups and edit existing entries' titles, descriptions, and sibling order, because saved results select items by id and recompute identically (ADR 0067). Item points, reparenting, deletion, scoring mode/base/bounds, and all outline changes remain locked. Copying the assignment configuration to a new assignment remains possible; automatic regrading is deferred.
- Keep published configuration immutable so saved scores and audit entries retain their meaning — configuration revision snapshots are never rewritten, and post-grading amendments apply to the live rubric only, never altering an already-saved score. Fixing the remaining lock requires an explicit migration/regrade workflow.
- Import resubmissions as new immutable versions. Never overwrite PDFs or transfer scores silently. Show the new attempt as needing grading; retain old results and require instructor acknowledgment of the active attempt change.
- Review and export use only the active acknowledged version. A pending attempt change blocks export for that student.
- For multiple PDF attachments, preserve their order and provide a file picker. Show unsupported/missing/corrupt file errors explicitly; never silently grade only an arbitrary first file.

### Concurrency and progress

- Every grading mutation supplies an integer expected revision. A transactional compare-and-swap updates only a matching revision and appends history. Return a conflict response on mismatch; never silently overwrite another grader.
- Different questions can save independently. On a same-question conflict, preserve local input and offer comparison with the current server state, reload, or explicit reapplication against its latest revision.
- Update progress after saves and on focus/periodic refresh; live push is unnecessary. Progress responses include when they were refreshed.
- Define the grading denominator as eligible active submitted versions × published leaf questions applicable to each version's exam form (ADR 0058). Missing submissions are shown separately and never silently receive zero. Instructor exclusions require a recorded reason and are visible in review/export.
- Counts distinguish graded, missing, excluded, import failed, and pending replacement. Zero eligible submissions displays “No submissions,” never a misleading 100% complete.

### Regrade requests

- Learners may dispute released grades per item — one leaf question on an exam submission version, or one automated test/manual criterion on a code-project attempt — during a configurable window after grade release (course default with per-assessment override, ADR 0116), including requests filed after Canvas export (Phase 19, ADR 0071).
- Lifecycle is `pending → upheld | adjusted | denied` with append-only request history, one open request per item, and re-dispute of resolved items as new linked requests. Requests never block review approval or export; resolutions invalidate review/export eligibility like any other score change.
- Instructors resolve any request; TAs only items they last saved or graded; automated test disputes re-run by any course staff under the current published version with prior outcomes preserved; Canvas re-export follows the course grade-export policy and, after export, targets only students whose exported totals changed (ADR 0072).

## 4. Security, privacy, and usability requirements

These apply from the first relevant phase.

- Authorize every server read, mutation, PDF request, job action, and export against course membership. Inaccessible IDs must not reveal other courses' records. Never rely on hidden buttons for authorization. Four instructor-controlled course policies choose whether TAs may release grades, export grades to the LMS, manage extensions, or update the learner roster (defaults: release/export/roster all staff, extensions instructors only; ADR 0136); review approval, staff-membership management, invitations, and policy writes remain instructor-only. Assessment duplication uses a source/target split for exams, direct-upload PDF assignments, quizzes, and code projects: instructors and TAs may duplicate into a target course they staff, but the source assessment must belong to a course where they are an instructor. Missing target/source membership remains hidden; TA-only source membership is forbidden; users with no instructor role anywhere cannot duplicate. Copies are inactive drafts and never include submissions, attempts, grades, scan/match state, review/export state, or history (ADR 0135). Portable assessment export/import uses the same source/target trust split for exams, direct-upload PDF assignments, quizzes, and code projects: export is instructor-only; instructors and TAs may inspect/import into target courses they staff, while instructor-owned target-course teaching defaults and new CornMark-native assignment creation remain instructor-only. Portable `.cornmark.zip` packages contain only reusable authoring configuration and assets, never students, membership/roster data, submissions, attempts, grades, review/export state, extensions, comments, synchronization state, credentials, or history; imports create unpublished drafts. Course overview supports selective multi-assessment export and inspect-then-select import; duplicate dialogs support type-filtered import. Package generation/import execution use PostgreSQL-backed background jobs, bounded private staging/downloads, independent per-assessment outcomes, short artifact retention, and strict ZIP/asset validation (ADR 0142).
- The Django superadmin administers application users through protected Django admin; provide the standard superuser bootstrap command and documented initial-credential handoff/reset procedure. Public signup and staff-account invitations remain unavailable. **Authorized staff-onboarding exception (ADR 0130):** a course instructor may manually add an instructor/TA from the course roster; when the normalized email has no existing account, CornMark creates a passwordless login user and queues the existing reset-email flow. The instructor never chooses or sees a password, existing account profiles are not overwritten, inactive accounts and accounts already backing learner self-registration access are rejected, and access remains only the selected course membership. **Authorized learner exceptions (M5, amended by ADR 0045; extended to direct-upload PDF assignments by ADR 0073):** students may self-register without email verification; one account per email is reusable across courses, and access is granted per course through staff-decided join requests — normally requiring explicit instructor/TA approval linked to a course roster enrollment, never inferred from claimed email/name, except the ADR 0045 auto-approve rule (exactly-one active provider-backed roster `login_id`/SIS-ID match within the invited course). Pending join queues are course-scoped; joining is invite-code only. Instructors may add existing users to their courses; TAs cannot self-promote. Prevent removal of the final course instructor. Test admin access separately from course access.
- Use secure, HttpOnly, SameSite cookies, session expiry/revocation, login throttling, CSRF/origin protection on mutations, and schema-based input validation. Configure and test Django/DRF session, CSRF, origin, proxy, and cookie settings rather than assuming defaults cover every endpoint.
- Validate LMS hosts against deployment configuration. Block private/loopback/link-local destinations for remote LMS connections and revalidate redirect/download destinations to prevent server-side request forgery. Never forward tokens to arbitrary file hosts.
- Stream PDFs through authenticated same-origin routes with appropriate private caching/content headers. Validate file signature and configured byte/page limits, not just extension. Store files outside the public web directory using opaque keys; prevent path traversal.
- Apply upload limits at the reverse proxy and application, verify PDF signatures/content, reject encrypted/unprocessable documents with clear errors, and run PDF/OCR processing with CPU/memory/time limits. Private identity crops and OCR text have the same course access and retention protections as exam PDFs; keep them out of logs.
- Encrypt LMS tokens using a managed deployment key and documented rotation procedure. Never log passwords, tokens, file URLs with credentials, PDF contents, or student comments. Sanitize provider errors.
- Treat names and comments as untrusted text. Do not render arbitrary HTML from LMS data.
- Document data retention, user/course deletion, audit retention, and PDF cleanup. Cleanup must respect retained submission versions and active jobs. Back up database and files consistently; verify restoration before release.
- Accessibility is a core product requirement, not post-release polish. WCAG 2.1 Level AA is the non-negotiable ADA Title II web-rule floor; CornMark additionally targets WCAG 2.2 Level AA for core workflows where it is stricter or adds usability protections. Localization is deferred.
- Every user-facing function must be operable with keyboard alone, without a keyboard trap. Pointer, drag-and-drop, spatial drawing/resizing, text-range selection, and hover interactions require keyboard-operable alternatives; precise numeric/form alternatives are required where spatial accuracy matters. Clipped scrollable regions must be keyboard-reachable when scrolling is necessary.
- Use semantic HTML and native links, buttons, inputs, tables, headings, landmarks, and disclosure controls before ARIA. Custom widgets must expose accurate names, roles, values, states, and relationships and implement the expected keyboard interaction model; do not label controls as tabs/buttons unless they behave accordingly.
- Focus must remain visible, unobscured by sticky/floating UI, and move predictably on route changes, dialogs/popovers/transient editors, pagination, validation, deletion, and dynamic insertion. Modal dialogs trap focus appropriately and return focus to the invoking control or logical continuation point.
- Forms require persistent visible labels/instructions, appropriate autocomplete/input types, programmatically associated field errors, error summaries where applicable, and preservation of user input after failures. Placeholder or `title` text must never be the only label or instruction.
- Navigation, repeated controls, help entry points, and component behavior must remain consistent and predictable. Focusing or changing a control must not cause an unexpected context change; form submission or explicit confirmation is required before significant submission/navigation side effects.
- Asynchronous loading, progress, completion, failure, validation, autosave, timer, and job state changes must be perceivable through appropriate status text/live regions without disruptive focus movement or continuous announcements.
- Meaningful state must never depend on color alone. Text contrast must meet 4.5:1 for normal text and 3:1 for large text; essential non-text indicators must meet 3:1. Inline links require a permanent non-color distinction such as underline.
- Images, icons, charts, matrices, PDFs, scans, crops, annotations, and other visual/spatial content require appropriate text or data equivalents. Decorative images use empty alternatives; content-bearing document images expose meaningful context rather than generic labels. Use real text rather than images of text for content authored in CornMark whenever possible. Born-digital PDF text, extracted/OCR text where available, region structure/coordinates, transcripts, accessible tables, or documented accommodation paths must make document workflows usable; browser-PDF escape hatches and best-effort handwriting OCR are mitigations, not automatic compliance claims.
- Essential information must not be available only through mouse hover, `title` attributes, tooltips, truncated text, or visual position. Supplemental disclosures must be operable by keyboard and touch and remain dismissible, hoverable, and persistent as required.
- Interactive targets must meet at least the WCAG 2.2 minimum of 24×24 CSS pixels unless a documented exception applies; prefer larger targets for frequent, precise, destructive, or touch-heavy actions.
- Workflows must survive 200% and 400% browser zoom, a 320 CSS-pixel viewport, and WCAG text-spacing overrides without loss of content or functionality. Horizontal scrolling is limited to content that genuinely requires two-dimensional layout and must remain keyboard accessible with row/context preservation.
- Timed behavior must disclose the limit before starting where applicable, provide the required turn-off/adjust/extend behavior, avoid continuous announcements, and honor configured extra-time accommodations.
- Single-character shortcuts require a way to disable them, remap them to include a modifier, or scope them to a clearly focused component; they must never conflict with focused controls or override normal browser/assistive-technology behavior. Every shortcut action also needs a visible control.
- Provide loading, empty, retry, permission, expired-session, offline, and partial-failure states. Failed saves preserve local input and visibly distinguish unsaved/saving/saved/failed/conflict.

## 5. UI and interaction contract

### Navigation and completion

Global navigation contains Courses, Settings, and account controls. Assignment navigation shows the following steps; **Verify Matches** is an additional required step for uploaded exams and is omitted for Canvas-imported submissions. Completion is derived from data:

| Step | Completion rule |
|---|---|
| Edit Outline | Valid leaf structure and points total |
| Create Rubric | All leaves configured and grading setup published |
| Manage Submissions | At least one PDF/complete exam packet imported; no unresolved file-import, splitting, or attempt issues unless explicitly excluded with a recorded reason |
| Verify Matches (uploaded exams only) | At least one confirmed student packet; no scan batch still queued/processing or failed mid-split; no unresolved duplicate-student conflicts |
| Grade Submissions | Every eligible leaf result saved (graded); nonempty denominator |
| Review Grades | Instructor reviewed the current results revision; any later score/attempt change invalidates review |

For uploaded exams, candidate packets staff never confirm are ignored for grading: they produce no submission and do not block review approval or grade export. Only scan batches still queued/processing or failed mid-split block those steps until their matches resolve. Read-only review remains available; confirmed packets can still be graded. A new batch or corrected identity invalidates review approval and pending export eligibility. Export status is separate from review completion. Show numerical progress and blockers; allow useful navigation to incomplete steps without enabling invalid mutations.

### Course roster and exam preparation screens

- Course roster page: last sync, sync progress/errors, Canvas/institutional IDs where available, enrollment changes, and counts; accessible without importing assignment submissions.
- Exam setup: choose a Canvas assignment, manage exam template versions (ADR 0058 — create via page permutation, copy+adjust, or blank; mark name/ID and version-marker regions; set applicable questions), upload/preview blank template PDFs, mark labeled name/ID regions, preview alignment/crops, and version settings.
- Manage Submissions includes exam batch uploads/progress, page/boundary previews and corrections, and a link to the dedicated Verify Matches page. Show original batch/page provenance and unresolved/duplicate counts.
- The Verify Matches page defaults to all candidates across all batches, with pagination and filters rather than hiding strong suggestions or already verified matches. Cards/table show actual name/ID crop images, OCR text, suggested/confirmed student, explanation/warnings, roster search, confirm/override, and full submission preview. Allow an instructor or TA to verify or override any match and manually assign any unmatched packet. Bulk confirmation must identify the exact reviewed candidate set and skip conflicts/stale revisions. New batches add unverified candidates without invalidating unchanged confirmed matches; grading remains available for confirmed packets while unconfirmed candidates are ignored for grading.

### Grading workspace

- Header: course/assignment breadcrumb, student/submission position, current question, save state, help, previous/next submission, and next ungraded.
- Left pane: one PDF page at a time, file picker, page controls, zoom, pan, rotate, and **Save view**. Maintain a useful minimum pane width; stack panes on narrow screens.
- Right pane: leaf-question picker, authoritative score/max, rubric groups/items, manual score when configured, adjustment, comment, and recent comment suggestions.
- Status strip: per-leaf grading status and progress. Instructor-only configuration controls respect the published-configuration lock; TAs never receive editable rubric controls.
- Save view stores file/page, zoom, and a normalized viewport anchor per user/version/question. Rotation is per user/file, not a shared modification of the PDF. Restore safely across viewport sizes.
- For uploaded scans, switching to a question with a marked template region and no saved view frames that region (page plus fitted zoom); an explicitly saved view always takes precedence. Canvas-imported submissions have no shared layout and keep the existing default.
- Autosave after a short debounce, with an explicit Save/retry control. Flush pending changes before navigation; if saving fails, keep the user on the current work or ask whether to leave with unsaved changes. Never indicate “Saved” before server acknowledgment.

### Keyboard map

| Shortcut | Action |
|---|---|
| Left / Right arrow | Previous / next submission |
| PageUp / PageDown | Previous / next PDF page |
| `z` | Next ungraded submission for current leaf question |
| `,` / `.` | Previous / next leaf question |
| `1`–`9` | Toggle the corresponding visible rubric item |
| `?` | Open shortcut help |

Groups are not numbered toggle targets. Show shortcuts next to the first nine selectable items. Disable application shortcuts in text inputs, editable content, modal dialogs, and conflicting focused controls; because several shortcuts are single character keys, also provide the disable/remap/focus-scope control required by §4. Preserve normal browser and assistive-technology behavior. Provide buttons for every shortcut action.

### Answer groups (uploaded exams)

- A per-question **Answer groups** view lists candidate groups with labels, member counts, representative and individual answer-crop thumbnails, recognition evidence, and uncertainty; ungrouped, blank, unreadable, unsupported, and failed answers remain visible and distinguishable. Job progress, stale-run notices, and links into the grading workspace for each answer are shown.
- Instructors and TAs can merge, split, move, and label groups, and create manual groups without a machine suggestion. Edits use revision checks with conflict handling that preserves local input.
- In the grading workspace, finalized groups are presented as a unit: grading a group applies the grade to every member with a preview of affected answers, writing each member's own result through the normal save path without rewriting exact matches into duplicate no-op history entries. Ungrouped responses are graded individually. Any member can be overridden individually afterward, and group-assigned result changes are audited like any other save.
- Views paginate/stream rather than loading the whole exam; crop previews expose alignment problems before analysis. Everything is keyboard-operable with non-color-only state indicators.

### Code projects (M5)

- **Students:** self-registration (throttled, CSRF-protected, no account-enumeration signals), pending/approved status visibility, course project discovery for approved enrollments, multi-file/ZIP upload with optional `requirements.txt`, attempt limit/cooldown and history, submission progress before release, per-test automated results honoring visibility rules both before release (outcomes + automated total only — hidden tests shown as "Hidden N" with points/pass-fail) and after release (plus manual criterion scores/comments and source annotations on own attempts).
- **Staff (instructors and TAs):** project creation/linking to an existing Canvas assignment, availability/due dates, retry settings, common package requirements, versioned test authoring (unit-test source plus structured CLI/function input-output cases, literal arguments/results, matcher expressions, per-test hidden/visible visibility with per-kind student-reveal detail fields, points, timeouts), arbitrary manual criteria, draft/publish lifecycle with regrade progress, per-attempt manual grading, read-only IDE-like source viewer with keyboard-accessible text-range annotations, course-wide release, per-student attempt/result inspection, instructor-only review approval, and policy-gated export.
- Hidden and unrevealed test names, source, expected outputs, diagnostics, and captured output never appear in student-visible DOM, network responses, or downloads; release-state enforcement is server-side on every endpoint. Everything is keyboard-operable with accessible status announcements; form input is preserved on errors.

### PDF assignments (M7)

- **Staff (instructors and TAs):** an Assignments course tab after Exams listing PDF assignments; create/configure a PDF assignment against an existing Canvas assignment (open/due overrides, group settings, description); reuse the outline/rubric authoring and publication flow; a submissions view showing every roster learner's or group's state, attempt history, and private PDF; grading workspace reuse with page-selection display and audited staff override; review/statistics and policy-gated Canvas export identical in behavior to exams.
- **Learners (approved students):** assignment discovery with availability windows, group management when enabled (create/join/leave-equivalent via teammate removal, per ADR 0064 parity), single-PDF upload and unlimited resubmission until the effective due time, per-attempt page selection for each leaf question, and submission/attempt history. Upload errors preserve the selected file and any entered selections; deadline rejection is explicit, not silent.
- Page selection UI is keyboard-operable with per-question page pickers; the grader's view always offers every page regardless of the selection. Group membership and submission state are visible to members only within their course scope.

### Quizzes (M8)

- **Staff (instructors and TAs):** a Quizzes course tab after Assignments listing quizzes; create/link a quiz against an existing Canvas assignment (open/due overrides, Markdown description); a question-tree editor with per-type config panels, expected-answer settings (including short-answer normalization/regex), Markdown body editing with image insertion, points-total validation, and publish; a responses/attempts view with per-question answer review, manual scoring and overrides; finalize-and-publish release control; policy-gated Canvas export.
- **Learners (approved students):** quiz discovery with availability windows on the learner coursework surface; a quiz-taking form rendering every question type (text/numeric inputs, MC select-one/many, ordering and matching controls, T/F, file upload) with autosave and explicit save states; answer editing until the effective due time with server-enforced freeze; submission confirmation; post-release per-question scores and feedback on their own attempt only.
- All quiz surfaces are keyboard-operable; autosave failures preserve entered input and surface actionable errors; no score or correctness signal appears anywhere before release.

## 6. Phases and acceptance gates

Phases are ordered dependency gates, not promises of single-session completion. Split a large phase into small reviewable tasks; finish and verify its gate before starting a dependent phase. All acceptance workflows must run without live credentials unless specifically labeled live integration.

### Phase 0 — Repository and reproducible tooling

**Depends on:** Nothing.

Tasks:
- Initialize `backend/` with Django/DRF and `frontend/` with React/TypeScript/Vite. Configure uv/pnpm lockfiles, PostgreSQL, Celery application/worker entry points, RabbitMQ Compose service, and the custom user model before initial migrations.
- Create `.env.example`, `.gitignore`, CI, Django migration commands, Python/frontend lint/typecheck/test commands, frontend production build, and the initial responsive shell. Configure the Vite API proxy and production same-origin routing.
- Establish the API error envelope, OpenAPI generation, generated TypeScript types, and a typed frontend API client using a health endpoint as the first contract smoke test.
- Document environment variables including database URL, Django secret key, allowed hosts, trusted CSRF origins, secure-cookie/proxy settings, app origin, token encryption key, LMS host allowlist, PDF storage root, file/page limits, RabbitMQ connection credentials, worker routing/concurrency/time-limit configuration, and demo mode.
- Create `AGENTS.md`, `README.md`, and `docs/PROGRESS.md` with reproducible commands and milestone tracking.

**Gate:** From a fresh checkout, documented uv/pnpm install, Django migrate, and backend/frontend dev commands work. Python/frontend lint and typechecks, health API contract/shell smoke tests, schema/type drift check, Django system checks, and frontend production build pass. Production routing serves React deep links and preserves API 404 responses. A harmless task traverses a real RabbitMQ broker and Celery worker; unit/eager execution alone does not satisfy this smoke check. No secrets or generated PDFs are committed accidentally.

### Phase 1 — Authentication, course authorization, and offline fixtures

**Depends on:** Phase 0.

Tasks:
- Implement Django users/sessions, CSRF bootstrap, login/logout/current-user endpoints, superadmin account administration, course membership management, and instructor/TA restrictions; connect React account screens through the typed API client.
- Add idempotent Django management commands for demo seed/reset and a fake Python LMS adapter with deterministic courses, assignments, instructor/TA accounts, and actual multi-page PDF fixtures.
- Include missing submissions, two PDF files, a replacement attempt, zero scores, and an import-error fixture; keep fixtures small and entirely synthetic.
- Demo mode uses normal authentication/authorization, is disabled by default, and refuses live LMS writes. Seed/reset commands must refuse production databases.

**Gate:** Instructor/TA login and logout work across React and Django; expired/revoked sessions fail. Missing/invalid CSRF tokens are rejected on unsafe endpoints, including login; session identifiers are not exposed to JavaScript. Account administration is superadmin-only apart from the later ADR 0130 instructor-initiated passwordless course-staff path; public signup/invitation account creation is unavailable. A TA cannot change membership and an unrelated user cannot read course data. A documented reset reproduces fixture identities and data without network access.

### Phase 2 — LMS connection, jobs, and submission import

**Depends on:** Phase 1.

Tasks:
- Implement Python LMS adapters, encrypted connection management, host validation, persisted Django Job/JobItem records, Celery task execution/routing, and recoverable post-commit dispatch. Implement/test duplicate-execution guards and broker/worker restart handling. Expose authorized job creation/status/cancel endpoints; generate their client types.
- Build course/assignment browsing, a course-level roster page/sync independent of assignments, and manual sync controls with progress, stale-data indicators, and retry states.
- Import roster/submission versions; download and validate PDF attachments into private storage; serve authorized files.
- Handle pagination, throttling, token revocation, unsupported files, interrupted downloads, and retry-safe reconciliation.

**Gate:** pytest tests with a fake adapter prove pagination, retry, deduplication, resubmission preservation, partial-failure behavior, and recovery after worker/broker restart. Real RabbitMQ/Celery integration tests prove post-commit visibility, dispatch-failure recovery, duplicate-delivery safety, acknowledgment/redelivery behavior, and cancellation between units. Repeating course roster sync produces no duplicate students/enrollments or login users and preserves identity data needed for manual matching. Repeating submission sync produces no duplicates. Imported PDFs load after simulated source URL expiry. Cross-course file access is denied. A live Canvas read smoke test is documented and optional until credentials are available.

### Phase 3 — Exam templates, batch splitting, and roster matching

**Depends on:** Phase 2.

Implement in reviewable substeps:
- **3A — Manual ingestion:** exam mode, private blank-template and batch upload, region-marking UI, fixed-template-page-count splitting/preview/correction with incomplete-batch rejection, page provenance, multi-batch deduplication, and manual roster matching.
- **3B — OCR assistance:** local OCR adapter evaluation, queued crop recognition, roster suggestions with ambiguity handling, and the dedicated Verify Matches page showing all candidates with image-based review, override, unmatched resolution, and bulk confirmation. Manual workflow stays available if OCR fails.
- **3C — Integrity and recovery:** concurrent match confirmation, duplicate-student resolution, audited corrections, template revision/reprocessing, worker recovery, and authorization/resource limits.
- Extend deterministic demo fixtures with two exam batches, an incomplete packet, repeated upload, duplicate names, an ID with leading zeros, a wrong/ambiguous OCR suggestion, and a missing institutional ID. Use stub OCR in deterministic tests and real local-engine smoke tests separately.

**Gate:** An instructor syncs a course roster and marks identity regions on a blank template; an instructor or TA uploads two batches, verifies fixed-size packet boundaries, opens Verify Matches to see all candidates, reviews crop images and OCR suggestions, overrides an incorrect match, manually resolves an unmatched packet, and confirms unique student submissions ready for grading. Ambiguous/unmatched work stays out of grading/export. Repeated uploads/jobs create no duplicate packets/submissions. Tests cover preservation of blank pages, non-divisible batch rejection, all-candidate visibility, re-opening verification after another batch upload, page provenance, batch collisions, stale concurrent matches, TA scan-ingestion/matching access, denied cross-course access, OCR failure with manual fallback, and worker restart. Record local OCR evaluation evidence without claiming guaranteed handwriting accuracy.

### Phase 4 — Outline configuration

**Depends on:** Phase 3.

Tasks:
- Add assignment draft configuration and leaf/parent outline rules.
- Support create/edit/delete, reorder, reparent, keyboard alternatives, and totals with actionable validation.
- Guard deletion of parent subtrees with an explicit impact confirmation.

**Gate:** A nested outline survives reload; cycles, invalid points, cross-assignment parents, and TA edits are rejected on the server. Parent totals are correct; an LMS-total mismatch is visible and cannot be published.

### Phase 5 — Rubric builder and publication

**Depends on:** Phase 4.

Tasks:
- Build additive/deductive/manual modes, signed item validation, bounds policy, group ordering, and accessible move controls.
- Support copying rubrics only from courses the instructor can access. Copy structure into new IDs; reject incompatible scoring settings until resolved. Approved narrowing (ADR 0028): "incompatible scoring settings" means a scoring-mode mismatch (including manual mode, which has no rubric structure); bounds flags and dormant manual base are copied with the rubric and re-validated against the target leaf.
- Add whole-assignment publication validation and immutable published revisions.

**Gate:** Grouped/standalone items retain order after reload and copying. Mode/sign mismatches fail validation. Valid configuration publishes; incomplete leaves fail. Unauthorized copying fails. Unpublish/edit is allowed only before grading begins.

### Phase 6 — Transactional grading engine

**Depends on:** Phase 5.

Tasks:
- Implement Python result services, `Decimal` score math, bounds, selections, comments, transactional revision checks/audit entries, and progress queries; expose validated DRF endpoints and update generated frontend types.
- Add submission-version eligibility and explicit acknowledgment of replacement attempts.
- Lock published configuration after the first saved grading result.

**Gate:** Domain tests cover additive/deductive empty selections, manual zero, adjustments, decimal bounds, graded-on-save results, exclusions/missing work, unmatched exam candidates, confirmed scan submissions without external submission IDs, and replacement attempts. PostgreSQL transaction tests using independent connections prove atomic audit writes, safe first-result creation, and that two same-revision writes yield one success/one HTTP 409 conflict; different-question writes both succeed. Do not substitute SQLite or transaction-wrapped tests that mask real concurrency.

### Phase 7 — PDF grading interface

**Depends on:** Phase 6.

Tasks:
- Build the React grading route and split panes, file/page navigation, zoom/pan/rotation, saved views, question picker, rubric controls, comments, adjustments, and manual scoring, integrated with the Django API and private PDF endpoints.
- Add debounced autosave with graded-on-save results, explicit retry, and navigation protection.
- Implement keyboard map/help and permission-aware controls.

**Gate:** A TA grades an answer including zero points, reloads, and sees identical inputs and status. Multi-file/multi-page navigation and saved views work. Network/save failures retain input. Typing shortcuts in comments does not navigate or toggle items. A core workflow is operable by keyboard.

### Phase 8 — Multi-grader coordination and management

**Depends on:** Phase 7.

Tasks:
- Build paginated submission/question status matrix with filters, missing/import-error states, exclusions, and next-ungraded navigation.
- Add progress refresh and same-question conflict comparison/reload/reapply UX.
- Show first/last grader and authorized audit history. Keep “next ungraded” advisory; soft claims may steer distribution but never lock grading writes (ADR 0144). Matrix question columns show the names of staff holding unexpired soft claims as “currently grading” while applicable ungraded answers remain, so graders can coordinate manual work (ADRs 0145, 0147).

**Gate:** A two-session browser test proves separate questions save independently and competing edits cannot silently overwrite each other. Local edits survive a conflict. Progress updates after refresh, and next-ungraded reports exhaustion clearly. Missing and excluded submissions remain distinct.

### Phase 9 — Review, statistics, and controlled export

**Depends on:** Phase 8.

Tasks:
- Build student totals, question breakdowns, histogram, mean/median/population standard deviation/min/max, and member-readable CSV downloads with spreadsheet-formula escaping where applicable.
- Compute total-score statistics only for fully graded eligible active submissions; label the denominator and excluded/missing/incomplete counts. Compute per-question statistics independently once every eligible active applicable answer for that question is graded, labeling the question's graded/applicable denominator and withholding partial question distributions. Missing and incomplete work never contributes a total or becomes zero. Use the same authoritative totals in UI, CSV, and LMS payloads.
- Add instructor review acknowledgment tied to a results revision and export preview with destination, score snapshot, eligible students, and blockers. For uploaded exams, enforce assignment-wide match completion before review approval or export; recheck before each remote write and block remaining writes if a new batch or identity correction invalidates eligibility.
- Export total scores only, on explicit confirmation by staff permitted under the course grade-export policy (ADR 0136). Do not send comments by default or overwrite unrelated LMS feedback. Never export a zero for missing work automatically.
- Persist per-student outcomes, retry only failed items, and detect result changes since preview/review. Before each remote write, verify the item still matches the approved revision. Report provider/network ambiguity and support reconciliation before retrying uncertain writes.

**Gate:** Fixture aggregates match independently calculated expectations; incomplete work is not treated as zero. A grade change or identity correction invalidates review/preview. An unresolved or unverified exam packet blocks assignment-wide review approval/export; a new batch blocks remaining queued export writes. Identity correction preserves packet scores and rejects unresolved student collisions. Fake-adapter tests prove correct Canvas user/assignment targets for both LMS imports and uploaded exams, rejection of unconfirmed identities, no TA-triggered LMS export, partial-success reporting, and safe retries. Demo export records payloads and cannot contact a live LMS. Live passback remains a release verification item until tested against an instructor-authorized test assignment.

### Phase 10 — Release verification and operations

**Depends on:** Phase 9.

Tasks:
- Complete accessibility and core workflow checks; fix outstanding loading/error/empty states.
- Verify authorization across routes/jobs/files, request throttling, CSRF protections, secret redaction, host restrictions, and PDF limits.
- Document reverse-proxy/static asset routing, Django web/Celery worker/RabbitMQ deployment and broker credential/persistence/recovery procedures, migrations/rollback strategy, backup/restore, encryption-key rotation, retention/deletion, job recovery, and storage cleanup. Run Django deployment checks against production settings; verify debug is disabled, secrets are external, and proxy/TLS/host settings are correct.
- Measure representative workloads: 100 students × 10 leaf questions and multi-page PDFs. Paginate management tables, avoid loading all PDFs/results into browser memory, and record measured timings/environment before setting release budgets.
- Verify Compose volume persistence and backup/restore of original batches, templates, derived submissions, identity crops, and OCR/match audit data; include PDF/OCR resource usage in workload measurements.
- Run both LMS-import and uploaded-exam offline golden paths and record live Canvas read/passback results when an authorized test environment is available.

**Gate:** CI passes Python/frontend lint and typechecks, pytest domain/PostgreSQL integration tests, Vitest component tests, OpenAPI/type drift checks, Playwright workflows, real Celery/RabbitMQ integration checks, Django deployment checks with production configuration, and the frontend build. A fresh developer can launch the documented demo. Backup restoration and interrupted-job recovery succeed. Record remaining risks and verification evidence; absent live integration verification must be reported as a release blocker for live LMS deployment, not hidden by passing mocks.

### Phase 11 — Similar-answer benchmark and recognizer selection

**Depends on:** nothing new (consumes Phase 3/7 exam packets and question regions). Post-release enhancement toward M4; does not gate M3.

Define the product contract and choose the recognizer before building the pipeline:

- Define scope, answer categories, review-status meanings, stale-run behavior, permissions (instructor + TA), crop visibility/retention, and manual-edit concurrency, per §3 "Similar-answer grouping" and §5 "Answer groups".
- Assemble an authorized, human-labeled answer set per answer type (printed and real handwriting evaluated separately; synthetic fixtures for deterministic tests only, never substituted for handwriting evidence). Partition by exam/question/writer to prevent leakage. Include misalignment, printed prompt/background, blanks, crossed-out/multiple answers, similar-looking symbols, fractions/decimals, signs, units, and domain-sensitive expressions.
- Define metrics up front — provisional target at least 99% pairwise precision on reviewed held-out proposed within-group pairs, plus false-merge counts/rates, coverage, recall, abstention, and reviewer effort; the user approves final thresholds and datasets before release claims.
- Evaluate RapidOCR as an explicit baseline, appropriate locally runnable handwritten/math recognition candidates, and a manual-only baseline; record license, offline deployment, model provenance, hardware/resource budget, and failure modes. Record the decision in a numbered ADR.

**Gate:** The contract, labeled dataset, and metric definitions are documented; recognizer candidates are evaluated against the baselines with a recorded report (precision, false merges, coverage, per-answer-type breakdowns, abstention, reviewer effort, commands/outcomes in `docs/PROGRESS.md`). If representative scans are unavailable, recognition quality is recorded as unverified — not a pass, and dependent phases do not proceed on unverified quality claims.

### Phase 12 — Similar-answer analysis backend

**Depends on:** Phase 11 (selected recognizer and approved metrics).

- Answer-crop extraction enforcing the single-region rule from the correct confirmed packet/page (pinning submission-version checksum, question, actual template revision/region, and processing/model versions per run).
- A typed recognition/comparison adapter implementing the conservative equivalence rules in §3.
- Persisted `AnswerGroupRun`/`AnswerGroup`/`AnswerGroupMember`/`AnswerRecognition` records, run staleness marking, membership uniqueness, and exactly-once answer accounting across grouped/ungrouped/blank/unreadable/unsupported/failed states.
- Versioned API/OpenAPI contract + generated client types.
- Runs execute on the heavy Celery queue through the PostgreSQL Job/JobItem pattern with per-item outcomes, recovery, cancellation, and duplicate guards; resource bounds apply and messages carry record IDs only. Identity crops are never accessed.

**Gate:** Focused tests prove eligibility scoping (uploaded exams, confirmed packets, active versions, single-region enforcement including multi-region rejection), course authorization and TA access, correct page/region/rotation, failure/blank/unsupported distinctions, safe comparison and mathematical counterexamples, no false merges from transitive similarity, exactly-once answer accounting, membership uniqueness, revision conflicts, stale-run marking, and preservation of reviewed manual groupings across re-runs. Real PostgreSQL concurrency and RabbitMQ/Celery tests cover dispatch, duplicate delivery, cancellation, and worker recovery.

### Phase 13 — Similar-answer review UI and grade propagation

**Depends on:** Phase 12 (analysis API).

- The per-question Answer groups view: labels, counts, representative/member crops, recognition evidence, uncertainty, ungrouped/failed/unsupported states, job progress, and stale notices.
- Merge/split/move/label edits with revision-checked conflicts; machine groups remain proposals — instructor/TA manual grouping always available.
- Group grading in the workspace: applying a grade to a finalized group writes per-answer results through the standard save path without rewriting exact matches; ungrouped answers grade individually; any member can be overridden afterward.

**Gate:** UI workflows are covered by component and browser tests including keyboard operation and accessible states. Group-grading tests prove grading a finalized group writes each member's own audited `GradingResult` where the grade differs or is absent, exact matches do not gain duplicate no-op audit entries, ungrouped answers grade individually, per-answer overrides survive, and groups never affect review/export eligibility. The Phase 11 held-out evaluation report is attached as release evidence; an inconclusive or unrepresentative sample is reported as such, not a pass.

### Phase 14 — Code-project contract, student identity, and enrollment

**Depends on:** nothing new beyond existing auth/course foundations. Parallel track to M4; does not gate M3. First task: amend supporting docs (`ARCHITECTURE.md`, `TESTING.md`, `DEVELOPMENT.md`) and record numbered ADRs for student-identity/authorization and the runner isolation/trust model (the latter may land as a proposed ADR whose final selection gates Phase 16, not Phase 14).

- CSRF-protected, throttled student self-registration with safe password handling and uniform anti-enumeration responses; `StudentRegistration` model with pending/approved/rejected/revoked states and audit. *(Amended by ADR 0045: registration is now a per-email identity claim; per-course access moved to `CourseJoinRequest` rows decided independently per course, entered via course join invite codes with manual or roster-matched auto approval.)*
- Instructor/TA student approval workflow: explicit approve/reject/revoke per course, link an approved login to a course roster enrollment — never inferred from claimed email/name except the ADR 0045 auto-approve single-match rule; uniqueness and concurrency protections; approved learners get a distinct access policy with scoped querysets and no staff privileges.
- Student-facing registration/status/join UI and staff approval UI plus instructor-only course invite management; course roster surfaces pending join requests to instructors and TAs, scoped to that course.
- Versioned API/OpenAPI + generated client types; migrations; focused authorization tests proving unapproved/unenrolled students cannot reach any course data and exam authorization is unchanged.

**Gate:** Registration → approval → linked-enrollment flow works end to end; rejection, revocation, duplicate-registration, and concurrency cases behave correctly; account-enumeration and privilege-escalation tests pass; exam authz regression suite unchanged and green.

### Phase 15 — Code project and test configuration

**Depends on:** Phase 14 (approved learner identities and access policies).

- `CodeProject`/`ProjectVersion` domain: link to an existing Canvas assignment, availability/open/due dates, attempt limit/cooldown, common package requirements, Markdown project description, draft/publish lifecycle producing immutable versioned snapshots of tests, criteria, configuration, and environment info.
- `ProjectTest` authoring: name, points, hidden/visible visibility, per-kind student-reveal detail fields, timeout (default 60s, operator caps), unit-test source, and structured CLI/function cases — literal string/Python-literal arguments and expected outputs, matcher expressions with `$result`, optional expected stdout/stderr assertions. `ManualCriterion` definitions with stable identities defining which edits count as "changed" for score carry-forward.
- Staff UI (instructors and TAs): project setup, test editor with syntax/name/points/timeout validation, structured I/O case builder, manual-criteria editor, publish flow. Combined points total validated against the assignment score scale; revisions and safe error responses; course boundaries enforced server-side.
- Versioned API/OpenAPI + generated client types; publish invalidates prior approvals/exports per existing rules.

**Gate:** Draft/publish/version-snapshot tests prove immutability and regrade triggers; validation rejects bad syntax, unknown functions-at-authoring where checkable, invalid matcher expressions, and points-total mismatches; TA access allowed for project config but not membership/export; unauthorized course access returns 404/403 consistently.

### Phase 16 — Hardened runner, package pipeline, and submission execution

**Depends on:** Phase 15 (published project versions) and the Phase 14 runner-isolation ADR reaching an accepted technology decision — implementation must not start on an unaccepted isolation choice.

- Dedicated execution service/host per the ADR: app talks to it over a defined contract on a separate queue/concurrency; control plane protected — no app files, credentials, broker/DB sockets, or privileged socket mounts into submissions.
- Student execution: no network, unprivileged identity, read-only base, ephemeral filesystem, OS-level CPU/memory/PID/disk/output limits, enforced wall-clock kill including descendants; fail closed when protections are unavailable. Function discovery and CLI/function test execution happen only inside this boundary; the evaluator process never imports student code and matcher/literal encoding is safe and typed (no unpickling).
- Package pipeline: controlled fetch stage restricted to the operator-approved index; requirements validation; installs/builds (incl. native) treated as hostile code in the same isolation; no credential/metadata access or arbitrary egress; resolved exact versions frozen for reproducible regrading.
- Submission intake: safe validation/unpack of Python file or ZIP (reject traversal, links, special files, archive bombs, oversize); shared wrapper-directory prefixes are normalized while module directories are preserved (ADR 0048); optional `requirements.txt` checked against instructor-mandated packages — incompatible requirements produce an explicit submission failure. Private immutable storage; failure taxonomy distinguishes invalid source / dependency resolution / student runtime / infrastructure.
- `CodeAttempt`/`TestRun` persistence, atomic eligibility enforcement (enrollment, published/open/due state, attempt limit/cooldown, idempotency) under simultaneous requests; `Job`/`JobItem` + RabbitMQ dedicated queue with duplicate guards, worker-loss recovery, rechecked eligibility, ID-only messages; infrastructure, dependency-resolution, and compilation failures never consume attempts or double-grade.

**Gate:** Adversarial synthetic submissions prove archive/requirements attacks are rejected; genuine sandbox-boundary tests (not mocks) demonstrate network denial, resource-limit enforcement, descendant kill, and evaluator isolation; timeout/kill, package-install failure/egress-block, duplicate-delivery, worker-recovery, simultaneous-retry, and deadline-crossing tests pass on real RabbitMQ/PostgreSQL; failure-taxonomy tests prove infra failures preserve attempts.

### Phase 17 — Results, regrading, release, annotations, and export

**Depends on:** Phase 16 (durable execution producing per-test results).

- Per-test status/score and bounded-output storage honoring visibility rules — the stored record keeps full fidelity for staff; student serialization applies hidden/"Hidden N" labelling and per-kind reveal-field filtering on every path, pre- and post-release; `ManualScore` per attempt+criterion with Decimal validation, revision conflicts, atomic audit; `SourceAnnotation` text-range annotations against immutable source with author ownership, range validation, and audit.
- Course-wide per-project release by staff authorized under the course grade-release policy: pre-release students see no manual grades, feedback, output they weren't granted, or annotations — but do see visibility-filtered per-test automated outcomes and the automated total; post-release feedback opens permanently and new results appear as produced; enforcement on every student API/file/job/error path.
- Publish-triggered regrade: new version enqueues durable automated regrades for every retained eligible attempt; manual scores/comments carry forward for unchanged criteria; changed/new criteria require grading; partial failures tracked; only current-version scores count; regrades never consume retries.
- Best-attempt selection: highest automated score under current version, deterministic tie-break, plus that attempt's manual scores; incomplete selected attempt blocks approval/export; selection waits for relevant regrades.
- Instructor-only review approval and policy-gated Canvas export adapted from existing services — code totals mapped to the linked assignment's score scale; current version, regrade completeness, membership, and approved snapshot rechecked before each write; uncertain-outcome reconciliation preserved; code submissions never treated as PDF exam results.
- Staff UI: per-attempt results/manual grading, IDE-like read-only source viewer with annotations, release control, regrade progress, attempt inspection; student UI for visibility-filtered results before release and full feedback after release per §5.

**Gate:** Release before/after access tests (including later attempts and error paths) prove no leakage; hidden tests expose only positional "Hidden N" labels — never names — plus points/pass-fail, and hidden/unrevealed source/expected/diagnostics are never reachable via API, jobs, logs, or artifacts; per-field reveal-flag suppression verified for every kind; pre-release results show visibility-filtered outcomes and the automated total without manual feedback; regrade carry-forward/conflict/version-race tests pass; best-attempt selection, incomplete-vs-zero, and export reconciliation tests pass; annotation ownership/anchor tests pass.

### Phase 18 — Code-project verification and operational gate

**Depends on:** Phase 17.

- End-to-end workflows: registration → approval → project discovery → upload → execution → release → feedback, plus staff configuration/publish/regrade/export paths, all through the real stack.
- Full adversarial and isolation verification per the Phase 16 gate scope extended to the complete pipeline; package-reproducibility evidence (index snapshot → identical resolved versions across regrade); nondeterministic-program, cancellation, stale in-flight run, and partially-completed-export handling.
- Operational documentation: runner provisioning/trust assumptions, supported Python version, package mirroring, artifact retention/cleanup, backup/restore coverage for submissions/results, queue/concurrency tuning, incident recovery; deployment checklist updated for the new service.
- Accessibility and core-workflow checks for all new student/staff surfaces.

**Gate:** CI passes all Python/frontend lint, typecheck, pytest (incl. PostgreSQL concurrency and real RabbitMQ/Celery), Vitest, OpenAPI/type drift, Playwright, Django deployment checks, and frontend build for the whole product. Sandbox isolation evidence comes from genuine boundary tests, not mocks. Backup restoration and interrupted-job recovery succeed for code-project data. Record remaining risks and verification evidence in `docs/PROGRESS.md`; absent live Canvas verification is reported as a release blocker for live export, not hidden by passing mocks.

### Phase 19 — Student regrade requests

**Depends on:** Phases 9 and 17 (review/export machinery for exams and code projects); exam-side requests additionally depend on the learner exam-grade-release surface. Decisions: ADR 0071 (request lifecycle and resolution authority), ADR 0072 (post-export re-export).

- Learner-initiated regrade requests on released grades for uploaded-scan/PDF exams, direct-upload PDF assignments (ADR 0115), and code projects. Exam and PDF-assignment requests target one leaf question on the learner's active acknowledged/newest submission version — for PDF group submissions any current member may file and resolution applies to the shared attempt; code-project requests target one automated test or one manual criterion on any attempt whose results the learner can see (resolution affects that attempt's own results; best-attempt selection is unchanged). Group attempts (ADR 0064): any member within the attempt-visibility scope may request, and resolution applies to the shared attempt.
- Request lifecycle `pending → upheld | adjusted | denied` with a required student reason and a student-visible resolution note. Requests carry an append-only event history; any resolved item may be re-disputed as a new request linked to the prior sequence. At most one open request exists per item. Requests pin their target at filing; if the target is superseded (new acknowledged submission version, identity correction, publish-triggered regrade), the request stays open and staff resolve against current state or deny it as moot.
- Requests are allowed after grade release within a configurable window — a course default (14 days) overridable per assessment, where `0` disables new requests and an explicit unlimited mode removes the deadline; deadlines end at 11:59 PM in the course/LMS timezone (ADR 0116, amending ADR 0071's open-ended window). Requests may be filed before or after Canvas export and never block review approval or export. Resolutions flow through the existing transactional save paths and invalidate review/export eligibility exactly like any other score change.
- Resolution authority: instructors resolve any request; a TA may resolve only items they last saved or graded (`GradingResultEntry` latest actor for exam questions, `ManualScore.last_grader` for code criteria). Automated test outcomes have no human grader; any course staff (instructor or TA) may resolve a test dispute by re-running the attempt under the current published version — a forced re-execution variant of the existing regrade path, since publish regrades skip attempts already covered under the current version; there is no manual override of automated test scores. For test disputes the staff member records the terminal status (`adjusted` when the re-run changes the disputed score, `upheld` when identical, `denied` when rejected without re-running) with a resolution note. Canvas re-export follows the course grade-export policy.
- Requests and resolutions respect existing visibility rules: hidden code tests expose only their student-visible label/outcome in request UI; under anonymous grading (ADR 0065) staff see requests under the same anonymized labels as the grading workspace — no new identity exposure.
- Email notifications (ADR 0095): students still see request status and resolution notes on their grade views on next load — the full per-item request history, each entry including the learner's own request reason, not only the latest request — and staff likewise see queues in-app; email is an additional channel, never the only record. Instructors are emailed when a student requests course access (manual-approval join requests only — auto-approved links send nothing); instructors and the staff member who last graded the disputed item are emailed when a regrade request is filed; all course staff are emailed when grades are released for an exam, quiz, or project. Learners are emailed when a quiz, PDF assignment, or code project crosses its effective open time, when grades are released on work they submitted, and when their regrade request is resolved. Every user can toggle each kind on or off in settings (all default on); delivery is best-effort SMTP and never blocks or fails the triggering action.
- A resolution that changes a total already written to Canvas marks the affected students' export items for targeted re-export (ADR 0072): a policy-authorized export scoped to changed students only, reusing the existing `update_grade` overwrite path and its reconciliation semantics, and requiring a current review approval like any export. Group fan-out may mark multiple members' export rows.
- Whole-attempt re-execution for test disputes runs every test in the version snapshot; nondeterministic programs may change non-disputed tests' outcomes as a side effect. Those incidental changes are audited like any regrade (new `TestRun` rows, `results_revision` bump) and count toward ADR 0072 total-change marking; prior `TestRun` outcomes for the re-run version must be preserved in request history or versioned run records rather than silently overwritten.

**Gate:** Request lifecycle tests cover create/resolve/deny/re-dispute, one-open-request enforcement, and full history retention; permission tests prove instructor/TA last-saver rules and learner scoping (own attempts only, approved enrollment required, release-gated); resolution tests prove exam saves and project re-runs/criterion adjustments flow through existing audited paths, including forced same-version re-execution and prior-outcome preservation; post-export tests prove only changed students are re-exported via grade overwrite under a current review approval, uncertain outcomes reconcile, and Canvas divergence is never silent; anonymous-grading and hidden-test visibility tests prove no identity or unrevealed-detail leakage; frontend Vitest/Playwright and accessibility checks cover the learner request UI and staff queues; OpenAPI/type drift clean.

### Phase 20 — PDF-assignment domain, groups, and submission ingest

**Depends on:** Phases 2 (PDF validation/private storage/jobs), 14–15 (learner accounts and join approvals). Parallel track; does not gate M3–M6. Decisions: ADR 0073.

- `apps/pdfassignments` domain: `PdfAssignment` OneToOne profile on `lms.Assignment` with `ingestion_mode="student_uploads"`, optional open/due overrides resolved against the Canvas cached window, group settings, and description; staff CRUD API enforcing course authorization, Canvas-assignment exclusivity (not already an exam or code project), and TA setup permissions per the M5 broadening.
- `PdfAssignmentGroup`/`PdfAssignmentGroupMember` models and services mirroring the code-project group rules (ADR 0064): roster-wide membership including non-login learners, member add/remove without self-leave, staff full control including the ungrouped-student add surface, pinned membership history.
- `Submission`/`SubmissionVersion` schema change: nullable `enrollment` plus `submission_group` FK with exactly-one check constraint and partial unique constraints; `student_upload` source type; provider-ID handling for non-LMS attempts. Migration updates every consumer (grading queue/progress/matrix, review dataset/CSV, export items, demo seed, admin).
- Learner upload service: PDF signature/byte/page validation reusing the existing private-file pipeline, immutable `SubmissionFile` storage, attempt numbering, effective-window enforcement, idempotent submission, and per-group vs per-enrollment scoping identical to the project attempt-scope rules.
- Staff and learner read APIs: assignment lists, submission/attempt history, private PDF streaming through the authenticated file routes.
- Versioned OpenAPI + generated TypeScript types; focused authorization, constraint, race, and deadline tests on real PostgreSQL.

**Gate:** Group/individual submission scoping tests prove exactly-one-subject integrity, shared group history, member-leave semantics, and no scope merging; upload tests cover valid/invalid/encrypted/oversized PDFs, deadline boundaries (open/due override vs Canvas window), unlimited resubmission with last-attempt-active semantics, and attempt-history retention; authorization tests prove learner scoping (approved enrollment only), staff/TA permissions, and no cross-course leakage; existing exam/grading regression suites stay green.

### Phase 21 — PDF-assignment staff and learner UI

**Depends on:** Phase 20.

- Staff Assignments course tab after Exams: assignment list, create/edit flow (Canvas assignment picker, open/due overrides, group settings, description), outline/rubric authoring and publication reuse, submissions overview with per-learner/group state and attempt history, private PDF viewing.
- Learner surfaces: assignment discovery with availability windows and group management (member parity with code projects), upload/resubmit flow with explicit deadline errors, attempt history.
- Group management UI for both learners and staff, including the staff ungrouped-student add-to-group control generalized from the code-project groups panel.
- Accessibility, keyboard operability, loading/empty/error states, and preserved form input on failures per the UI contract.

**Gate:** Playwright/Vitest coverage of the staff create→configure→publish→view-submissions path and the learner discover→group→upload→resubmit path; manual keyboard/a11y checks on the new surfaces; no exam or code-project regression.

### Phase 22 — Per-attempt question page selection

**Depends on:** Phase 20 (attempts exist); outline leaf questions come from Phase 21's published configuration.

- `QuestionPageSelection` current-state model plus append-only `PageSelectionEntry` audit (actor, time, previous pages) per ADR 0074; selections keyed to (submission version, leaf question) with ordered page numbers validated against the version's PDF page count.
- Learner API/UI: after each upload, per-leaf-question page pickers; selections editable until the effective due time on the active attempt; frozen on superseded attempts.
- Staff API/UI: instructor/TA read and override of any selection with mandatory audit; visible in the submissions view.
- Empty selection = whole document; selection is metadata only — never consulted by scoring, review totals, or export.

**Gate:** Selection tests prove per-attempt scoping, page-bound validation, audit completeness for student and staff changes, deadline freeze, and that scoring/review/export outputs are byte-identical with and without selections; permission tests cover learner self-scope vs staff override; frontend tests cover the picker and override UI.

### Phase 23 — Grading workspace and review integration

**Depends on:** Phases 21–22; reuses the Phase 6–9 grading engine unchanged.

- Grading workspace support for `student_upload` versions: queue/navigation/progress/matrix inclusion, PDF rendering of the attempt's file, page-selection display per leaf question, and staff selection override from the grading view.
- Confirm eligibility semantics: newest attempt auto-active (no acknowledgment), grading allowed after the due date, exclusions/audit identical to exams.
- Review/statistics/CSV and policy-gated Canvas export work for PDF assignments including group fan-out; re-verify approval binding, revision invalidation, and export reconciliation against group submissions.

**Gate:** Grading save/conflict/audit tests on PDF-assignment versions match exam behavior; group submissions produce one graded result set fanned out correctly in review totals and per-member export items; export tests prove approval binding, partial-failure reconciliation, and no silent zero for missing group work; frontend tests cover the workspace integration.

### Phase 24 — PDF-assignment verification and operational gate

**Depends on:** Phase 23.

- End-to-end workflows through the real stack: registration → join approval → group/individual upload → resubmit → page selection → grade → review → export (fake LMS), including staff override and deadline edge cases.
- Full authorization/adversarial pass on every new endpoint; private-PDF access checks; concurrency tests for simultaneous uploads, group membership changes, and grading saves on real PostgreSQL; real RabbitMQ/Celery recovery for any new job kinds.
- Documentation: DEVELOPMENT.md/TESTING.md updates, demo seed coverage for PDF assignments, `docs/PROGRESS.md` evidence; ADR implementation status recorded separately from decision status.

**Gate:** CI passes all lint, typecheck, pytest (PostgreSQL concurrency + real RabbitMQ/Celery), Vitest, OpenAPI/type drift, Playwright, and build for the whole product. Live Canvas export verification remains an instructor-action-only release blocker exactly as for exams; record remaining risks and evidence in `docs/PROGRESS.md`.

### Phase 25 — Quiz domain, Canvas linking, and metadata sync

**Depends on:** none beyond the existing course/assignment/LMS machinery (independent of the M7 track).

- `backend/apps/quizzes/` domain: `Quiz` profile on `lms.Assignment` (one per assignment across exam/code-project/PDF-assignment/quiz profiles), open/due overrides, Markdown description, `revision`/`results_revision`, publish state; migrations, admin, services.
- API contract + generated types: quiz list/detail/create/link, settings update with `expected_revision`, sync-prompt list/resolve; OpenAPI regeneration and drift check.
- Canvas metadata sync: quiz-linked assignment changes (`unlock_at`/`due_at`/`points_possible`) produce staff-review sync prompts per the ADR 0075 pattern (generalize or quiz-scope per the Phase 25 ADR).
- Frontend: Quizzes course tab after Assignments; quizzes list page (link existing synced assignment, display effective window/points, prompt surface).
- Domain ADR(s) for the quiz model and sync-prompt approach recorded before implementation lands.

**Gate:** Permission tests (instructor/TA/student/non-member) on every endpoint; sync-prompt upsert/re-open/resolve tests; one-profile-per-assignment constraint tests; contract drift clean; frontend tab/list tests.

### Phase 26 — Question authoring

**Depends on:** Phase 25.

- `QuizQuestion` tree (self-FK nesting, leaf-only points/type), ordered children, all ten response types with per-type option/match-item models, Markdown body field.
- Expected-answer configuration: short-answer accepted strings + strip-spaces/lowercase/regex flags (regex validated and resource-bounded), numeric value+tolerance, MC correct options, ordering sequence, matching pairs, T/F key.
- Private quiz images: upload endpoint with type/size validation, authenticated inline serving, Markdown references (ADR for storage/visibility).
- Publish validation: leaf-point total equals the assignment's `points_possible`; config lock rules once attempts exist (ADR).
- Frontend question-tree editor: add/reorder/nest, per-type config panels, image insertion, live points total.

**Gate:** Tree/cycle/points validation tests; per-type config validation tests incl. regex rejection; image upload/access tests; publish-block tests; editor component tests.

### Phase 27 — Learner quiz-taking

**Depends on:** Phase 26 (published quizzes exist).

- `QuizAttempt` (one per roster-linked approved learner) and `QuizResponse` per leaf question with typed payloads; draft autosave APIs; effective-window and publish-state enforcement; server-side deadline freeze; file-upload answers via private storage with validation.
- Learner UI: quiz discovery on the coursework surface, quiz-taking form for every question type, autosave status, submit/finalize, attempt history; no score data in any payload.
- Staff read view of attempts/responses (scores still hidden pre-release).

**Gate:** Window/publish/freeze enforcement tests; autosave conflict and preservation tests; file-upload validation and private-access tests; student-vs-staff-vs-outsider authorization tests; frontend form tests for all types.

### Phase 28 — Auto-grading, staff grading, and release

**Depends on:** Phase 27.

- `apps/quizzes/grading.py`: pure-Python `Decimal` auto-grading for short answer (normalization + regex + alternates), numeric tolerance, MC single/multi, ordering, matching, T/F; manual-only essay/file upload; per-type partial-credit policy fixed by ADR.
- `QuizAnswerGrade`/audit entries: computed-on-save scores, revision-checked staff manual scores/comments/overrides, append-only grade history.
- Staff grading UI: per-attempt response review (Markdown + images, file download, ordering/matching display), score entry/override.
- `QuizRelease` finalize-and-publish (parity with `ProjectRelease`): permanent-open course-wide grade visibility; pre-release leak audit across every student path.
- Grading ADR(s) for matching semantics and release rules.

**Gate:** Independently computed expected-score tests per type incl. edge cases; stale-revision 409 tests; release-state filtering tests on every student endpoint; missing-vs-zero and excluded semantics; audit completeness.

### Phase 29 — Canvas export and operational gate

**Depends on:** Phase 28.

- Instructor-triggered Canvas export of quiz totals per enrollment through the LMS adapter grade-update path; eligibility recheck (release current, every roster learner accounted, all gradable responses scored); partial/uncertain outcome recording and reconciliation.
- CSV export of responses/scores; e2e Playwright workflow (register → join → take quiz → auto-grade → staff grade → release → export) on the fake LMS; demo seed coverage.
- Full authorization/adversarial pass; docs updates (DEVELOPMENT.md/TESTING.md/PROGRESS.md); ADR implementation status recorded.

**Gate:** CI passes all lint, typecheck, pytest (PostgreSQL concurrency + real RabbitMQ/Celery where applicable), Vitest, OpenAPI/type drift, Playwright, and build. Live Canvas export verification remains an instructor-action-only release blocker exactly as for exams.

### Phase 30 — Fixed-length template domain and staff API

**Depends on:** Phase 24 (PDF-assignment domain). Parallel track; does not gate M3–M8.

- `PdfAssignment.submission_format` (`variable` default / `fixed`) plus `PdfTemplate`/`PdfTemplateRevision` models: immutable revisions carrying the template PDF object key/checksum, page count, per-page MediaBox dimensions, question-only normalized regions, processing settings/version — no name/ID/marker regions, no `TemplateVersion` rows.
- Staff API: set submission format, upload/replace the template PDF (validated like other private PDFs), create a new revision with edited regions/settings, read current template + revisions, stream the template PDF for preview/download; region `question_id` validation against leaf questions mirrors the exam template rules.
- Versioned OpenAPI + generated TypeScript types; authorization tests (instructor/TA setup permissions, course scoping) and revision-immutability tests on real PostgreSQL.

**Gate:** Template upload/region/revision API tests prove immutable revision chains, question-region validation, CAS conflict handling, and staff-only authorization; contract drift clean.

### Phase 31 — Fixed-length intake, learner surfaces, and template access

**Depends on:** Phase 30.

- PDF sandbox geometry: parsing returns per-page MediaBox dimensions alongside the page count (existing callers unchanged); fixed-length upload intake rejects page-count or page-dimension mismatches against the current template revision with explicit errors, and records the matched revision on each accepted `SubmissionVersion`.
- Template download for approved learners (authenticated private-file streaming of the current template PDF) and its link on the learner assignment page; staff template preview/download.
- Page-selection suppression: selection read/write paths return empty/unsupported for `fixed` assignments and the learner/staff selection UI hides for them; outline, grading workspace, review, regrade, release, and export paths verified unchanged for both formats.
- Versioned OpenAPI + generated types; mismatch rejection, idempotent resubmission, on-behalf upload, and group-submission tests on real PostgreSQL.

**Gate:** Intake tests prove exact page-count/dimension matching, rejection before version creation, revision pinning per attempt, and identical grading/review/export behavior to `variable` assignments; learner template download authorization tests pass; selection endpoints reject `fixed` cleanly.

### Phase 32 — Answer grouping for fixed-length assignments

**Depends on:** Phases 12–13 (grouping machinery) and Phase 31.

- Grouping eligibility extended per ADR 0120: fixed-length `student_upload` versions join the answer universe with no packet/confirmation requirement; runs pin the template revision and resolve each answer's region/crop from the pinned revision and the submission's own PDF page.
- `supports_answer_groups` and the grading-matrix/workspace links reflect the extended eligibility; run staleness triggers on new template revisions and config/outline changes as for exams.
- Versioned OpenAPI + generated types; grouping tests cover eligibility, per-version revision resolution, unsupported states (missing region, page out of range), stale marking, and unchanged exam/variable behavior.

**Gate:** Grouping run/recognition/member tests on real PostgreSQL prove fixed-length answers are accounted exactly once across all six states, regions resolve from the pinned revision, stale runs preserve prior results, and no exam or variable-length regression; real RabbitMQ/Celery coverage for the run job path.

### Phase 33 — Fixed-length verification and operational gate

**Depends on:** Phase 32.

- End-to-end workflows through the real stack: staff template upload/markup → learner template download → upload (accept + mismatch rejection) → resubmit → grade → group answers → review → export, including group submissions and staff on-behalf uploads.
- Full authorization/adversarial pass on every new endpoint; private template/submission PDF access checks; concurrency tests for simultaneous uploads and template revision changes on real PostgreSQL; docs updates (DEVELOPMENT.md/TESTING.md/PROGRESS.md, demo seed coverage).

**Gate:** CI passes all lint, typecheck, pytest (PostgreSQL concurrency + real RabbitMQ/Celery), Vitest, OpenAPI/type drift, Playwright, and build. Live Canvas export verification remains an instructor-action-only release blocker exactly as for exams; record remaining risks and evidence in `docs/PROGRESS.md`.


### Phase 34 — Observer access to learner-facing workflows

**Depends on:** learner exam visibility, direct-upload PDF assignments, quizzes, code projects, and regrade surfaces. Decisions: ADR 0137, amended for LMS observer targets by ADR 0143.

- Course-scoped observer grant/target models with explicit instructor-managed student selections on both manual and provider-backed grants; independent manual/provider provenance, immediate revocation, serialized writes, and migration coverage.
- Instructor-only roster management for observers: add/edit/revoke manual observer access, edit target selections on manual and active provider-backed observers, select zero or more students when editing, reuse eligible active accounts or create passwordless accounts with queued reset delivery. TAs never manage observers regardless of the learner-roster policy.
- LMS adapter contract and roster synchronization for normalized observer roles. A provider observer is provisioned with zero target students; when the provider login ID is a valid email, sync reuses or creates an active passwordless account and queues reset delivery only for a newly created account. Invalid/missing login IDs do not provision access. Roster synchronization owns provider grant identity/lifecycle and never overwrites staff-selected targets.
- Explicit request-time learner access contexts with `observed_enrollment` on observer-enabled read endpoints; strict read-only rejection of unsafe observer requests before mutations; fail-closed target/course/revision checks on every private PDF, image, crop, and page-text route.
- Observer frontend: course/student selection, single-student auto-selection, in-course student switching, persistent read-only/observed-student banner, reused learner-facing views with action affordances disabled or hidden, and accessible keyboard/focus behavior.
- Observers receive no email notifications. Notification fan-out and preferences remain account-specific and are not proxied through observation.
- Versioned OpenAPI/generated TypeScript artifacts, roster/help documentation, demo seed coverage, backend/frontend authorization tests, and accessibility evidence.

**Gate:** Authorization tests cover self access, observer zero/single/multiple explicit targets, inactive/revoked targets, cross-course targets, multiple observers per student, role overlap, malformed observer parameters, and every enabled learner read/private-file endpoint; mutation tests prove observer uploads, quiz starts/responses/submits, group writes, code submissions, page-selection writes, and regrade filings are rejected before domain effects. Roster tests prove instructor-only management and provider/manual provenance independence; sync tests cover valid/invalid observer login IDs, account reuse/creation/reset intent, zero default targets, staff-target preservation across sync, and partial-sync non-destruction. Frontend tests cover selection, switching, read-only affordances, focus management, and accessibility states; contract drift clean.

## 7. Verification and agent execution protocol

### Required working procedure

1. Read `PLAN.md`, `AGENTS.md`, and `docs/PROGRESS.md` if present. Identify the earliest incomplete phase and inspect existing implementation before changing it.
2. State the task scope, dependencies, relevant invariants, API/schema changes, and acceptance checks. Break work into reviewable tasks; avoid unrelated dependency upgrades or future-phase features.
3. Implement a vertical slice with Django migrations/services/API, generated client types, and React UI as relevant, using the real persistence and permission boundaries required by the phase. Label mocks explicitly; never substitute placeholders for a completed acceptance gate.
4. Run checks appropriate to the change, then all phase-gate checks. Record exact commands, outcomes, and unrun checks with reasons. Do not claim mocked tests verify live provider behavior.
5. Update `docs/PROGRESS.md` with completed tasks, known defects, decisions, next task, and demo steps. Mark a phase complete only when all its gate criteria pass; otherwise use “in progress” or “blocked” with the concrete dependency.
6. Report changed behavior, verification, limitations, and the next milestone. Commit only when requested or authorized; keep any commits small and phase-scoped.

### Decision and change control

- This plan defines product intent; repository instructions define development procedures. Surface material contradictions rather than silently weakening acceptance criteria.
- Resolve routine implementation details using the documented defaults. Record consequential architecture decisions as numbered ADRs in [docs/decisions/](docs/decisions/README.md), following its template and lifecycle. Each ADR must include context/problem, actual options considered, decision, rationale, consequences/tradeoffs, status, and impacted phases/gates. Accepted ADRs must agree with this plan; a proposed ADR does not authorize a scope change. Preserve superseded decisions and link replacements. Update the ADR index and affected documentation with architecture changes.
- Ask for clarification only when a missing decision materially changes required behavior or a dependent task cannot safely proceed. Continue independent authorized work while waiting.
- Scope changes must update affected domain rules, schema/migrations, tests, and phase gates together.
- Never reset user work, delete unrelated data, commit secrets, or declare a phase complete based only on a UI screenshot.

### Minimum evidence by milestone

| Milestone | Evidence |
|---|---|
| M0 | Fresh setup commands, auth/authorization checks, deterministic seed/reset |
| M1 | Course roster sync, multi-batch split/match demo, OCR/manual fallback evidence, private PDF/crop access checks, published configuration demo |
| M2 | Score edge-case tests, transactional conflict tests, two-session grading workflow |
| M3 | Independently verified totals, export failure/retry tests, accessibility checks, recovery record, release checklist |
| M4 | Held-out grouping evaluation report (precision, false merges, coverage, per-type breakdowns), propagation audit/override tests, stale-run preservation evidence, real broker/worker recovery |
| M5 | Genuine sandbox-isolation evidence (adversarial submissions, resource limits, evaluator separation), hidden-data leakage tests, release-policy enforcement across all student surfaces, package-reproducibility record, concurrency/recovery tests, approval/export reconciliation evidence |
| M7 | Group/individual submission-scope integrity tests, upload validation/deadline/resubmission evidence, page-selection audit tests, grading/review/export parity with exams incl. group fan-out, full authorization pass on learner and staff surfaces |
| M8 | Question-tree/points/publish validation tests, per-type auto-grading edge cases with independently computed scores, deadline-frozen autosave tests, release-state leak audit on every student path, export reconciliation evidence, full authorization pass on learner and staff surfaces |
| M9 | Template revision immutability and region-validation tests, page-count/dimension match rejection evidence, per-attempt revision pinning, selection-suppression tests, grouping eligibility/accounting tests on fixed-length submissions, full authorization pass on template/submission and learner answer-crop surfaces |

**M5 evidence status (recorded at P18-02, Phase 18):** verified — genuine gVisor-boundary tests (runsc registration, sandbox image, end-to-end evaluate, network denial, wall-clock kill; CI run 45486577047 via `.github/workflows/runner-live.yml`, not runnable on macOS), adversarial submission/archive/requirements rejection, hidden-data leakage and release-policy tests, package-reproducibility assertions in the e2e suite, real RabbitMQ/PostgreSQL concurrency/recovery tests incl. the dedicated `runner` queue, approval/export reconciliation tests, full-pipeline e2e (P18-01). Explicitly unmet/deferred — live Canvas export verification remains instructor-action-only and unexecuted (release blocker per `docs/live-lms-verification.md`); `RUNNER_LIVE` evidence is CI-verified on a Linux runsc runner, not reproduced on a local macOS host; backup restoration and interrupted-job recovery for code-project data are covered by the shared `pgdata`/`private-files` procedures in `docs/operations.md` §6 but a code-project restore drill is still a §10 checklist item. Per-issue commands/results: `docs/PROGRESS.md` P14-GATE through P18-02.

**M4 evidence status (recorded at P13-GATE, Phase 13):** verified with caveats — held-out grouping evaluation report in `benchmarks/answer-grouping/README.md` (RapidOCR pairwise precision 0.9151 vs provisional ≥0.99 bar, 36 false merges, per-kind/modality breakdowns, coverage/recall/abstention; inconclusive items — printed-modality stratum absent, reviewer effort unmeasured — reported as such, not passes); group-grading propagation/override/audit tests (`apps/grouping/tests/test_group_grading.py`, 10 tests on real PostgreSQL incl. atomic rollback, per-member `GradingResult`+audit, override survival, no review/export side effects, concurrent-apply race); stale-run preservation evidence (P12 marking/staleness suite + manual-group preservation tests); real RabbitMQ/Celery broker/worker recovery for run dispatch (P12-GATE `TestGroupingJobDelivery` + `test_broker_integration.py`). Explicitly unmet/deferred — recognizer held-out precision remains below the provisional bar pending a full Phase-12-pipeline re-score on the sealed split and user approval of final thresholds/datasets (ADR 0040 item 5); MC option-set resolution abstains on bleed-contaminated reads; no browser/e2e or dedicated keyboard/a11y frontend tests cover the Answer-groups surface (component tests only); stale-run *display* paths untested in the frontend. Per-issue commands/results: `docs/PROGRESS.md` P11-GATE through P13-GATE.

## 8. Decisions to confirm when relevant

The defaults below permit implementation to begin. Record any user overrides and revise affected gates.

| Decision | Working default | Needed by |
|---|---|---|
| Application stack | Confirmed: Django/DRF backend + React/TypeScript/Vite frontend | Phase 0 |
| LMS scope | Canvas only, Python adapter boundary for future providers | Phase 2 |
| Deployment | Confirmed: user-managed server with Docker Compose; same-origin React assets + Django API/Celery workers/RabbitMQ/PostgreSQL/private volumes | Phase 0 |
| Account onboarding | Confirmed: Django superadmin administers login users; no public signup or account-creation invitations. ADR 0130 adds instructor-initiated passwordless account creation solely while manually adding course staff | Phase 1 |
| TA membership | Default: instructors add existing users to courses or use the ADR 0130 manual staff path to create a passwordless account; no automatic roster-based staff access | Phase 1 |
| Background execution | Confirmed: Celery with RabbitMQ; PostgreSQL application job records remain authoritative | Phases 0, 2 |
| Grade passback | Reviewed assignment total only; manual explicit export | Phase 9 |
| Scanned exams | Confirmed: course roster sync, blank template/identity regions, multi-batch upload/splitting, OCR-assisted match review and override | Phase 3 |
| Split policy | Confirmed: fixed template page count per student; consecutive complete packets per batch; no automatic blank-page removal | Phase 3 |
| OCR confirmation | Confirmed: dedicated Verify Matches step shows all matches/unmatched packets; an instructor or TA verifies or overrides; explicit bulk confirmation supported | Phase 3 |
| Canvas exam assignment | Confirmed: instructor selects an existing Canvas assignment; no assignment creation from CornMark | Phase 3 |
| Identity correction after grading | Confirmed: scores follow the corrected packet; audited instructor confirmation; reject unresolved student collisions | Phases 3, 6, 9 |
| Score precision | Confirmed: grading inputs up to two decimals; calculated rounding half up to two decimals | Phase 6 |
| Unresolved exam matches | Confirmed: unconfirmed candidate packets are ignored for grading and do not block review approval/export; scan batches still queued/processing or failed mid-split block until resolved (ADR 0077) | Phase 9 |
| Answer grouping scope | Confirmed: uploaded-scan exams only, confirmed packets, one marked leaf-question region; Canvas imports unsupported initially | Phases 11–13 |
| Group grading semantics | Confirmed: groups finalized first (partial grouping allowed); grading a group writes each member's own editable, audited result, except exact matches are not rewritten into duplicate no-op history entries; ungrouped answers grade individually; per-answer override anytime | Phases 11–13 |
| Machine groups | Confirmed: proposals only — instructor/TA merge, split, move, label, and manual grouping always available; uncertainty stays visible | Phases 11–13 |
| Code-project student onboarding | Confirmed: self-registration without email verification; per-course join requests decided by that course's instructors or TAs; roster-enrollment link required before any access; never inferred from claimed identity except the ADR 0045 auto-approve single-match rule; invite-code entry | Phase 14 |
| Code-project staff permissions | Confirmed: instructors and TAs configure projects/tests/criteria/limits; feedback release and Canvas export follow course policy; exam template/membership permissions and instructor-only review approval are unchanged | Phase 15 |
| Code-runner isolation | Confirmed: dedicated operator-provisioned execution service (same-host container default or separate host); gVisor (`runsc`) per-execution sandbox per ADR 0039 (Accepted); fail closed | Phase 16 |
| Code-project grading/release | Confirmed: best automated attempt + manual scores; publish regrades all retained attempts; course-wide permanent-open release under the grade-release policy, separate from Canvas approval/export | Phase 17 |
| Retention and operational ownership | Document a deployment-specific policy before production | Phase 10; production blocker until assigned |
| Live integration credentials | Use offline adapter until an authorized test course is available | Live release verification only |
| Regrade requests | Confirmed: per-item learner requests on released exam/PDF-assignment/quiz/code-project grades within a configurable post-release window (course default, per-assessment override); instructors resolve all, TAs only last-saved items; automated test disputes re-run by any course staff; post-export changes require policy-authorized targeted re-export | Phase 19 |
| PDF-assignment student access | Confirmed: reuse M5 self-registered accounts and per-course join approvals; learners without login may still join groups | Phase 20 |
| PDF-assignment groups | Confirmed: optional per assignment; shared group submission with code-project group rules; staff manage groups including ungrouped-student add; group total fans out to each member's Canvas row | Phase 20 |
| PDF-assignment resubmission | Confirmed: unlimited resubmits until effective due time or course-wide grade release, whichever comes first; newest attempt is graded automatically; full history retained | Phase 20 |
| PDF-assignment page selection | Confirmed: learner selects relevant pages per leaf question per attempt; staff/TA may override with audit; selection frames grading view only and never affects scores | Phase 22 |
| PDF-assignment Canvas export | Confirmed: same review-approval → policy-authorized totals export as exams | Phase 23 |
| Quiz Canvas linkage | Confirmed: quiz links to an ordinary existing Canvas assignment; assignment metadata (name/dates/points) syncs only — never Canvas quiz/question content | Phase 25 |
| Quiz student access | Confirmed: approved M5 self-registered student accounts linked to a course roster enrollment | Phase 25 |
| Quiz grading/release | Confirmed: auto-grade where expected answers are configured; staff manual grading for essay/file upload and overrides; staff finalize and publish grades course-wide under the grade-release policy; policy-gated Canvas totals export | Phase 28 |
| Fixed-length PDF template | Confirmed: instructor-supplied template PDF with question-only regions, immutable revisions, no versions/identity regions/name matching; learners download the template and upload same-layout PDFs | Phase 30 |
| Fixed-length match rule | Confirmed: page count and per-page MediaBox dimensions must equal the template's; mismatches rejected before a version is created | Phase 31 |
| Fixed-length page selection | Confirmed: not applicable — pages are fixed by the template; selection remains variable-length only | Phase 31 |
| Fixed-length answer grouping | Confirmed: grouping extends to fixed-length submissions using the pinned template revision's question regions; never automatic scoring | Phase 32 |
