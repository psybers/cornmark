# CornMark testing

## Purpose and status

This document defines verification methods and required evidence. [PLAN.md](PLAN.md), especially its phase gates, remains authoritative. [ARCHITECTURE.md](ARCHITECTURE.md) describes boundaries; [DEVELOPMENT.md](DEVELOPMENT.md) tracks executable commands and test prerequisites. All phases are implemented and verified through their gates; `docs/PROGRESS.md` records actual results — this document remains the specification, not a report of passing checks.

## Test layers

| Layer | Planned tools | Responsibility |
|---|---|---|
| Backend domain | pytest | Pure Decimal scoring, status/eligibility rules, identity normalization and split calculations |
| Database/API integration | pytest-django + PostgreSQL | Constraints, permissions, transactions, CSRF/session behavior, job processing, API errors |
| Broker/worker integration | Real RabbitMQ + Celery workers with Django/PostgreSQL | Post-commit dispatch, duplicate delivery, worker loss, retries, cancellation, and recovery |
| Frontend components | Vitest + React Testing Library | Input/save states, accessibility interactions, matching controls, conflict preservation |
| Browser | Playwright | Real React + Django + PostgreSQL workflows with fake Canvas and deterministic OCR |
| Accessibility | Playwright + axe-core, keyboard-only browser tests, semantic component assertions, and manual assistive-technology/zoom review | WCAG 2.1 AA floor, WCAG 2.2 AA core-flow target, keyboard/focus/semantics/status/content alternatives/reflow |
| Contract | OpenAPI validation and generated-type drift checks | API/client agreement, decimal representation, error schema, documented pagination |
| Live integration | Authorized Canvas test course; local OCR engine smoke/evaluation | Provider and engine behavior that test doubles cannot verify |
| Code-runner boundary (M5, P16-01) | `backend/tests/runner/` — real subprocess harness execution plus `tests/runner/test_live.py` for the gVisor boundary (`RUNNER_LIVE=1`, Linux/runsc host only — skipped on macOS/other hosts) | Network denial, resource limits, descendant kill, evaluator separation — genuine boundary tests, never mocks |

Use focused tests for changed behavior and all checks required by the current gate. Do not add tests that merely mirror implementation details. No coverage percentage is specified; critical behavioral evidence is mandatory.

## Deterministic fixtures and isolation

Use only synthetic student identities, PDFs, OCR crops, and comments. Demo seed/reset must be idempotent, preserve stable fixture identities, refuse production databases, and use normal authentication/authorization. Demo is disabled by default and must never perform live Canvas writes.

Cover instructor, TA, unrelated user, and Django superadmin without ordinary course membership. Include multiple courses to detect cross-course leaks. Keep account users separate from roster learners.

Fixtures evolve with the phases: missing work, multi-file PDFs, multiple pages, replacement attempts, zero scores, import failures; then two exam batches, duplicate uploads/names, an ID with leading zeros, missing SIS IDs, wrong/ambiguous OCR, blank pages, and incomplete packets. Do not require future-phase schemas to seed earlier gates.

Offline workflows use fake LMS and stub OCR adapters with controlled errors/pagination. Local-engine OCR evaluation is a separate evidence set; do not mix nondeterministic recognition quality into deterministic browser assertions. Tests must not depend on a live account or download student data.

CI runs the backend suite in parallel with pytest-xdist (`-n auto --dist loadfile`), so tests must be worker-isolated: no reliance on serial ordering, shared mutable files/ports/queues across workers, or global process state; pytest-django provides per-worker test databases, and file-level grouping keeps tests that spawn real workers or brokers on one worker. New tests that touch shared infrastructure (real broker, fixed ports, shared temp paths) must preserve that isolation.

Email notification tests (ADR 0095) assert on Django's locmem `mail.outbox` with `EMAIL_BACKEND` overridden and execute deferred sends via `django_capture_on_commit_callbacks` — plain `db` fixtures never fire `transaction.on_commit` callbacks. Recipient assertions must cover preference-off suppression, dedupe-key at-most-once delivery, and the staff/learner audience rules per event kind.

## Required behavioral coverage

### Authorization and security

- Reject unauthorized list/detail access, mutations, job actions, PDF/crop downloads, and cross-course IDs. Test server rejection directly, not just hidden UI controls.
- Superadmin-only account administration; no public signup/account-creation invitations; instructor membership management among existing users plus the ADR 0130 passwordless manual-staff account path (instructor-only, no password collection, reset queued only for new active accounts, existing profile preservation, inactive-account and learner-backed-account rejection); final-instructor protection; no TA promotion, staff manual-add use, structural setup or later template-chain editing, post-grading identity correction, generic job-management, review approval, or course-policy writes. Initial exam creation, guarded unused-exam deletion, assignment-level regrade-window settings, and scan ingestion/matching, including permitted scan-batch deletion, are available to instructors and TAs per ADRs 0129 and 0132. Review and gradebook-import CSV downloads remain member-readable, answer-grouping run start/cancel/retry is available to instructors and TAs per ADR 0127, and TA grade release/LMS-export/extension/learner-roster authority is tested in both `all_staff` and `instructors_only` policy states per ADR 0136.
- Session expiry/logout/revocation, secure deployment cookie settings, CSRF on login and other unsafe endpoints, throttling, and safe error responses.
- LMS host restrictions, redirect/download destination validation, credential forwarding boundaries, and sanitized errors/logs.
- PDF content/signature and byte/page limits, encrypted/unprocessable files, path traversal prevention, private file/crop delivery, and processing time/resource limits.
- Portable assessment packages reject malformed ZIPs, traversal/duplicate/unreferenced files, oversized or deeply nested manifests, compression bombs, checksum/size mismatches, unsupported versions/kinds, invalid portable references, and revalidate imported PDFs/images. Export is instructor-only; import is instructor/TA target-scoped; teaching defaults/new native assignments remain instructor-only; cross-course/non-member access is hidden. Tests cover independent partial import outcomes, target conflicts, unpublished drafts, no student-data leakage, artifact expiry/cleanup, and active-job protection.
- Untrusted names/comments remain text. CSV spreadsheet-formula escaping is verified with hostile-looking fixture values.
- Student self-registration (M5): CSRF and throttling enforced, uniform anti-enumeration responses, safe password handling, pending/approved/rejected/revoked transitions audited, explicit instructor/TA approval plus roster-enrollment link required before any access, revocation effective on subsequent requests, and no privilege escalation to staff or other courses.
- Learner exam visibility is matched-work-gated and release-gated end to end: exam-mapped assignments are absent until the approved learner has active matched exam work, matched unreleased exams appear as pending without an exam action, detail/file/regrade endpoints 404 before course-wide release or when unmatched, and released file/question data remains scoped to the approved learner's own active submission.

### Sync and jobs

- Course roster sync is independent of assignment import; missing institutional IDs permit manual matches; provider sync does not reconcile connectionless manual rows and no learner account creation occurs for manual students. Manual student duplicate/reactivation, staff-account creation/reuse, reset-intent queuing, revocation behavior, and instructor/TA authorization need direct coverage.
- Pagination, throttling/backoff, revoked tokens, partial reconciliation, duplicate requests, source URL expiry, and immutable replacement versions.
- Real Celery/RabbitMQ dispatch after database commit, rolled-back job creation, failed publication and dispatch recovery, duplicate/republished messages, concurrent duplicate guards, worker/broker restart, bounded retries, cancellation between units, and idempotency. Inject failure after partial processing and retry.
- Verify task-specific acknowledgement behavior under failures: durable job wrappers schedule acknowledgement of their ID-only trigger when Celery constructs the consumer request — before ETA or pool queuing — and recover through PostgreSQL rows, item leases, in-job retries, and the throttled dispatch/finalization sweeper (ADR 0148). Include the queued-follower case: a trigger reserved behind an occupied one-concurrency worker must not be broker-redelivered after worker loss. Ordinary non-job tasks using the global late-ack policy still require broker redelivery coverage. Verify durable queue/message and publisher-confirm behavior; preserve progress/audit in PostgreSQL rather than relying on Celery result state. Test database commit followed by publication failure/crash explicitly.
- Assert task messages contain record IDs rather than files, credentials, or OCR identity text. Exercise worker-side authorization/eligibility checks and separate heavy-work routing with bounded resources.
- Eager/in-process Celery execution is useful for focused tests but does not prove serialization, broker routing, redelivery, or worker recovery. The suite includes a real broker/worker smoke task and broker reliability integration checks (see DEVELOPMENT.md test prerequisites). Offline means no live LMS/external OCR, not no local RabbitMQ service.
- Successful items survive failed siblings without duplicated downloads/submissions. Do not treat a partial provider response as a complete deletion list.

### Exams and matching

- Split by the pinned template packet size, preserve blank pages and source-page provenance, hold page-count-incompatible uploads for explicit correction, reject layouts whose included pages cannot form complete packets, and never carry leftovers across batches.
- Preview/correct packet boundaries with fixed size, stage multi-page reorder/ignore corrections with explicit save and stale-version conflict handling, and retain source provenance across batches/reprocessing.
- Validate normalized identity regions and rotation/alignment previews. Confirm all-candidate visibility, including already verified and unmatched packets.
- Wrong OCR, duplicate names/IDs, conflicting name/ID evidence, absent identifiers, manual fallback, manual override, and bulk-confirm revision conflicts.
- Transactional student assignment and duplicate-student collision handling. Unverified packets stay out of grading.
- A later batch reopens verification. Confirmed packets remain gradable; unconfirmed candidates are ignored for grading and do not block review approval/export — only scan batches still queued/processing or failed mid-split block (ADR 0077).
- Post-grading correction keeps scores/history with the packet, rejects unresolved target collisions, audits identity changes, and invalidates review/export. Test this integration once grading exists, not solely with an earlier-phase placeholder.

### Scoring and configuration

Use independent expected values rather than calling the production calculation to obtain test expectations.

| Case | Expected behavior |
|---|---|
| Additive, maximum 10, nothing selected | Score 0; result is graded on save |
| Deductive, maximum 10, nothing selected | Score 10 |
| Deductive, penalties -2 and -1, adjustment +0.50 | Score 7.50 |
| Additive awards 12, maximum 10 | Score 10 by default; 12 only with over-max policy |
| Manual 0 | Valid numeric score; result is graded on save |
| Input 1.235 | Reject as more than two decimal places; do not silently round grading input |
| Calculated value 1.235 requiring rounding | 1.24 with half-up rounding to two decimals |
| Empty eligible population | Show no submissions; never 100% completion or misleading statistics |

Also test bounds/negative policy, malformed/nonfinite numeric values, mode/sign consistency, item ownership, manual-selection exclusion, parent totals, cycles/reparenting, publish validation, configuration lock after first save, and replacement-attempt eligibility. Client payload scores must not override server calculations.

### Concurrency

Use real PostgreSQL transactions and independent connections for races. Do not substitute SQLite or wrapping tests that hide commit/locking behavior. Coordinate competing writes so the race is exercised rather than accidentally serialized by the test harness.

Prove that:

- Two writes with the same expected result revision yield one success and one conflict.
- Concurrent first-result creation produces one current result and consistent history.
- Writes to separate questions both succeed.
- Publication/editing cannot race the first grading save.
- Competing match confirmations cannot assign conflicting packets silently.
- Audit records and current state commit together or both roll back.

A separate two-browser-session test verifies conflict display, preserved local input, comparison/reload/reapply, and refreshed progress. Merely showing a conflict API response does not verify that UI behavior.

### Code projects (M5)

Phases 14–17 are implemented and their gates passed; Phase 18 is in
progress. The runner boundary layer landed in P16-01: `backend/tests/runner/`
covers contract validation, archive/requirements policy, literal/matcher
safety, real harness execution (function discovery, CLI/unit tests,
timeouts with process-group kill, output bounds, spec hygiene), service
orchestration against a scripted Docker client (container configs,
fail-closed runtime checks, evaluation), the package-proxy allowlist, HTTP
plumbing, and the app-side client — all host-independent. Genuine
gVisor-boundary evidence (`test_live.py`: runsc registration, sandbox
image, end-to-end evaluate, network denial, wall-clock kill) requires a
Linux host with runsc; it cannot run on macOS and is verified in CI by
`.github/workflows/runner-live.yml` (`RUNNER_LIVE=1`, run 45486577047:
5/5 passed — see docs/PROGRESS.md P16-GATE resolution). Full-pipeline
e2e/adversarial coverage landed in P18-01
(`apps/projects/tests/test_e2e.py`, real-broker runner-queue tests in
`apps/jobs/tests/test_broker_integration.py`).

Remaining M5 coverage is governed by PLAN.md §6 Phase 18 and the §7
evidence table; see docs/PROGRESS.md for per-issue gate verdicts.

- Registration → approval → linked-enrollment flow end to end; rejection, revocation, duplicate-registration, and concurrency cases; unapproved/unenrolled students cannot reach any course data; exam authorization regression suite unchanged.
- Project/test configuration: immutable publish-version snapshots, regrade triggers, points-total validation against the Canvas score scale, TA access for project config but not staff-membership/export administration, consistent 404/403 for unauthorized course access.
- Submission intake: archive/requirements attack rejection (traversal, links, special files, bombs, oversize), language-specific archive-ignore filtering (including ignored payloads not counting toward extraction limits), incompatible student requirements producing explicit submission failure, failure taxonomy distinguishing invalid source / dependency resolution / student runtime / infrastructure, and infrastructure failures never consuming attempts.
- Runner boundary: genuine sandbox tests (not mocks) proving network denial, OS-level resource limits, wall-clock kill including descendants, evaluator separation (student code never imported into the evaluator), and fail-closed behavior when protections are unavailable. Package fetches restricted to the approved index with frozen resolved versions for reproducible regrading.
- Jobs: dedicated queue/concurrency, duplicate delivery, worker-loss recovery, simultaneous-retry, deadline-crossing, and cancellation handling on real RabbitMQ/PostgreSQL with ID-only messages.
- Release/feedback: pre-release students see no grades, outcomes, output, manual feedback, or annotations on any API/file/job/error path; hidden-test source/expected/diagnostics/outputs never reachable via API, jobs, logs, or artifacts; per-test visibility flags suppress stdout/stderr and diagnostics when off.
- Regrade/selection/export: manual-score carry-forward for unchanged criteria, changed/new criteria requiring grading, best-attempt selection with deterministic tie-break, incomplete selected attempt blocking approval/export, and export reconciliation preserving uncertain-outcome handling.

### Review/export

Independently verify totals, mean, median, population standard deviation, histogram inputs, minimum/maximum, and denominators. Only fully graded eligible active submissions contribute total-score statistics; missing work does not become zero. Per-question statistics use the question's complete eligible applicable population once every applicable answer is graded, even when other questions remain ungraded, and partial question distributions are withheld while their graded/applicable denominators remain visible. Code-project per-test and per-criterion statistics follow the same independent-completion rule over learners with a selected attempt. UI, CSV, and payload totals agree.

Test policy-gated explicit export (instructors always; delegated TAs under `all_staff`), instructor-only review approval, selected Canvas assignment/user targets, approved snapshots, stale review rejection, per-student outcomes, failed-item retries, and uncertain remote outcomes. Manual/connectionless roster rows must terminate as not-sent without a provider write and must not emit generated local keys in gradebook-import CSV output. Unverified/ambiguous exam packets block the whole assignment's approval/export. A new batch or correction blocks remaining queued writes. Simulated timeout tests must distinguish a definite failure from a potentially accepted remote write.

Already completed remote writes cannot be rolled back by a local transaction. The reconciliation policies listed in ARCHITECTURE.md need explicit resolution and tests before live passback.

## Browser workflows and accessibility

Maintain both golden paths as their phases become available:

1. Superadmin-created instructor logs in → connects fake Canvas → syncs roster/imports PDFs → publishes outline/rubrics → TA grades → instructor reviews → previews/exports to fake Canvas.
2. Instructor selects existing Canvas assignment → configures template/identity regions → uploads two batches → verifies/overrides/resolves matches → grades → reviews/exports.

Exercise saved PDF views, file/page navigation, graded zero, reload/resume, failed save/retry, typing shortcuts inside comments, session expiry, next-ungraded exhaustion, and independent grader sessions. Include keyboard-only navigation, move alternatives to drag/drop, focus handling, labels, status announcements, non-color states, and narrow-screen usability. WCAG 2.1 Level AA is the minimum compliance baseline; the project target remains WCAG 2.2 Level AA for core flows. Tooling does not replace manual interaction review.

For every new or changed user-facing workflow, add proportionate accessibility evidence rather than treating accessibility as a final audit:

- component assertions for accessible names, roles, states, headings/landmarks, labels, described errors, table structure, disclosure state, and non-color state indicators;
- keyboard-only operation of every pointer, drag, hover, selection, spatial editing, scroll-container, and shortcut workflow, including focus order, visible focus, focus trapping/restoration, and no keyboard traps;
- live-region/status assertions for asynchronous loading, progress, completion, validation, autosave, timers, and failures, without continuous or disruptive announcements;
- persistence of user input and predictable focus after failed saves, validation errors, cancellation, deletion, pagination, and dynamic insertion;
- text/data equivalents for images, icons, charts, PDFs, scans, crops, annotations, and spatial regions; generic alternative text is insufficient for content-bearing document images. When adding or changing an image surface, classify it first (decorative / functional / content-bearing) following [docs/alt-text-audit.md](docs/alt-text-audit.md): decorative images get empty `alt` and no other exposure; functional images inside controls get action-oriented names on the control; content-bearing document images must expose the meaningful available information (page number, region labels, scan provenance, recognized text where redaction rules allow) or an honest statement that no text equivalent exists — never bare strings like "name crop" or "Template page 1". Enlarged-image dialogs must repeat the equivalent as an in-dialog caption rather than relying on the dialog label alone. `frontend/src/alt-text-guard.test.ts` enforces the regression floor;
- narrow-viewport/reflow checks, with document-level horizontal overflow limited to content that genuinely requires two-dimensional layout and keyboard access to any necessary scroll container;
- shortcut coverage proving character-key shortcuts can be disabled/remapped or are properly scoped, never fire inside editable/conflicting controls, and have visible non-shortcut controls.

Add and maintain automated axe-core scans for representative authenticated staff and learner routes. Keep scans passing for covered routes affected by a change, and add proportionate route coverage when introducing a high-risk workflow. Serious/critical WCAG A/AA violations are release-blocking; moderate violations must be explicitly tracked rather than silently ignored. Suppress only verified false positives with the narrowest selector and a documented reason. Until the automated suite covers all representative routes, uncovered high-risk interactions require the manual/browser evidence below and the automation gap must be recorded. An axe pass is necessary evidence but is never sufficient by itself.

The implemented scan suites are `frontend/e2e/axe-scans.spec.ts` and `frontend/e2e/learner-axe-scans.spec.ts` (`@axe-core/playwright`), sharing the single harness `frontend/e2e/axe-helper.ts`: fully API-mocked scans of representative staff/public surfaces (login, settings, help index/article, exam template editor, sparse and dense pagination grading matrix, per-question quiz grading, quiz grading workspace, grading workspace, code-project syntax-highlighted source review, LTI deep-link assignment selection) and learner surfaces (coursework, PDF-assignment upload/selection/review, quiz start/in-progress/timed/submitted/regrade states, exam review, code-project attempt review, learner settings/help). They run in the standard browser matrix without touching shared state, and every scan attaches a route-level JSON report (`axe-<surface>.json`) retained in CI as a workflow artifact.

The harness enforces three tiers. Serious/critical **violations** fail the scan. Serious/critical **incomplete** results — nodes axe could not finish evaluating, the bucket in which the ADA-01 prohibited-ARIA defect first surfaced — also fail unless the specific nodes are suppressed through the harness's suppression mechanism: every suppression requires a non-empty documented reason AND a narrowing CSS selector matched per node against the live DOM, and may add the `glyphOnly` constraint (the element's own rendered text must contain no letters or digits) so a control that later gains real visible text can never stay suppressed. Suppressed nodes are loudly reported in the run output, annotations, and JSON report on every scan. Moderate/minor findings are attached as JSON, surfaced as annotations, and printed without failing.

Current documented suppressions, all matching cases the independent accessibility audit manually reviewed and closed: non-text glyph controls (contextual-help `?` links, `×` close buttons, PDF pane navigation/zoom/pan glyph buttons — no visible text label exists, so WCAG 2.5.3 label-in-name does not apply and axe's incomplete bucket only reflects its inability to classify symbols), the exact single-letter/symbol markdown toolbar buttons (`B`, `I`, `</>`, `{ }`, `•`, `---`; these are inherently indeterminate for axe's human-interpretability heuristic and their accessible names contain any visible alphanumeric text), manually reviewed disclosure triangles marked with `data-disclosure-glyph`, and scan-scoped canvas-layer cases where axe cannot determine a programmatic background — the page-number badges over arbitrary scanned PDF thumbnails (learner assignment review), manually token-verified per the audit. Canvas-adjacent exam-PDF navigation/zoom controls use the exact glyph-control suppressions above rather than a broader section-level suppression. The only current exclusion is the pdf.js text layer (`.react-pdf__Page__textContent`) on the grading workspace and learner exam review scans — transparent selection spans whose color-contrast findings are a verified false positive; the visible glyphs are the rendered canvas bitmap underneath. New scans should follow the same mocked-harness pattern (`frontend/e2e/mocks/`); scan findings of real violations in already-remediated surfaces are compliance bugs — fix them in the same change or record a narrowly-scoped exclusion with explicit reasoning in docs/PROGRESS.md. `frontend/e2e/learner-keyboard.spec.ts` automates the keyboard walkthroughs for PDF upload/page-selection/review, quiz start/answer/pagination/confirm-submit, exam question navigation, and code-project attempt/annotation/regrade flows.

High-risk or custom interactions — template region editing, PDF/page navigation, source annotations, drag/reorder controls, grading matrices, dialogs/popovers/transient editors, paginated quiz navigation, timed behavior, and document review — require keyboard-only browser tests plus periodic manual screen-reader review. Maintain manual evidence for VoiceOver/Safari on macOS and preferably NVDA/Chrome or NVDA/Firefox on Windows when release-critical accessibility behavior changes. Verify representative flows at 200% and 400% browser zoom, at a 320 CSS-pixel viewport, and with WCAG text-spacing overrides.

A workflow is not accessibility-complete merely because automated scans pass. Completion requires keyboard operability, predictable visible focus, correct semantics, perceivable validation/status changes, non-color state, adequate contrast/targets, surviving zoom/reflow, and a genuine text/data equivalent or documented accommodation path for document content. Best-effort OCR—especially handwriting OCR—and opening a PDF in a browser viewer are mitigations, not proof that scanned handwritten content has an equivalent.

## ADR verification

For a significant architecture change, review its [ADR](docs/decisions/README.md) against PLAN.md and identify tests/evidence for its security, authorization, integrity, recovery, and operational consequences as applicable. Keep tests aligned with the current accepted decision, including superseding ADRs. A decision marked Accepted is not evidence that its implementation passes checks. Record actual commands/results in progress records; do not invent evaluation results in an ADR. This review requirement does not select an additional automated documentation tool.

## Phase gates, CI, and evidence

Do not reproduce phase checklists here: use PLAN.md §6 for the current gate and §7 for milestone evidence. CI grows with implementation and ultimately runs Python/frontend lint/typechecks, pytest/PostgreSQL integration tests, component tests, schema/type drift checks, browser workflows, Django deployment checks with production configuration, and the frontend build, plus the Celery/RabbitMQ integration checks required by the implemented phases.

For each completed task/gate record exact commands, environment, results, relevant fixture/demo steps, and checks not run with reasons in `docs/PROGRESS.md` once created. Never mark a gate complete on a screenshot, mock-only result, or unrun test. An unavailable tool/credential is a verification limitation, not a pass.

Before production, verify consistent database/file restoration, interrupted jobs, volume persistence, and representative 100-student × 10-leaf workloads with multi-page PDFs and OCR. Record measurements before choosing performance budgets. Live Canvas read/passback verification needs an instructor-authorized test assignment and remains a live-deployment blocker until recorded.
