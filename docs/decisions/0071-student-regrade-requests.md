# ADR 0071: Student regrade requests

- Status: Accepted (product decisions confirmed in design discussion; implementation not started). Amended 2026-12-02: any resolved request may be re-disputed, not only `denied` ones. Amended 2026-12-03: learner grade views show the full per-item request history, not only the latest request; amended again 2026-12-03: history entries include the learner's own request reason. Amended: the open-ended request window is superseded by the configurable window in ADR 0116.
- Source: User-directed product scope — learners may dispute released grades per item on both PDF exams and code projects, at any time after release including after Canvas export. PLAN.md Phase 19.
- Affected phases: Phase 19 (new); depends on the learner exam-grade-release surface (ADR 0070) and Phase 17 code-project release.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Learners can already view released grades — per-question exam results (ADR 0070) and per-test/criterion code-project feedback (P17-01) — but have no way to dispute an item. PLAN.md §1 defers student-facing portals except explicitly authorized learner workflows, so this request workflow needed a scoped authorization plus decisions on lifecycle, targeting, resolution authority, and audit. Canvas grade passback is a reviewed total only (PLAN.md §8), so disputes that change an already-exported total raise a re-export question handled separately in ADR 0072.

## Options considered

- **Whole-attempt disputes only** — rejected by product decision: per-item targeting gives students precision and keeps staff queues small.
- **Exam-side only or code-side only** — rejected: both released-grade surfaces exist and share the same lifecycle shape.
- **Requests blocked until resolved before review approval/export** — rejected: requests are allowed at any time after release, including post-export; pending requests never block, only resolutions flow through existing invalidation.
- **Time-boxed request window** — rejected: no deadline was requested; requests remain open indefinitely post-release.
- **Generic polymorphic request model across both domains** — rejected in favor of domain-specific request types (exam question vs. code test/criterion) because resolution mechanics differ completely (human re-save vs. runner re-execution); a shared lifecycle/status vocabulary is kept without a forced single table.
- **TA resolution based on course role alone** — rejected: a TA may resolve only items they last saved/graded.

## Decision

- Two request types share one lifecycle: `pending → upheld | adjusted | denied`, with a required student reason and a student-visible resolution note.
- Exam requests target one leaf question on the learner's active acknowledged submission version and resolve by re-saving the `GradingResult` through the existing transactional path. Code-project requests target one automated test or one manual criterion on any attempt whose results the learner can see — resolution affects that attempt's own results and best-attempt selection is unchanged. Criterion disputes resolve by adjusting the `ManualScore`.
- Test disputes resolve by staff-triggered re-execution of the attempt under the current published version. The existing publish-regrade path cannot do this: `needs_regrade`/`_runs_cover_version` skip attempts already covered under the current version — the common dispute case — so Phase 19 adds a forced re-execution variant that bypasses the coverage checks. `TestRun` persistence is `update_or_create` per `(attempt, project_version, test_ref)`, so a same-version re-run overwrites prior rows in place; prior outcomes must be preserved (snapshot into request event history or versioned run records) rather than silently lost. Re-execution runs every test in the version snapshot, so nondeterministic programs may change non-disputed tests' outcomes; those incidental changes are audited like any regrade and count toward ADR 0072 total-change marking. There is no manual override of automated test scores.
- For test disputes the resolving staff member records the terminal status: `adjusted` when the re-run changes the disputed score, `upheld` when the outcome is identical, `denied` when the dispute is rejected without re-running — always with a resolution note.
- At most one open request per item; any resolved request may be re-disputed as a new request linked to the prior sequence. Requests and resolutions carry append-only event history so the full dispute sequence is retained and visible to staff. Requests pin their target at filing; if the target is superseded (new acknowledged submission version, identity correction, publish-triggered regrade), the request stays open and staff resolve against current state or deny it as moot.
- Requests are accepted at any time after grade release — before or after Canvas export — and never block review approval or export. Resolutions invalidate review/export eligibility exactly like any other score change.
- Resolution authority: instructors resolve any request. A TA may resolve only items they last saved or graded — the latest `GradingResultEntry.actor` for exam questions, `ManualScore.last_grader` for code criteria. Automated test outcomes have no human grader; any course staff (instructor or TA) may resolve a test dispute via the forced re-run, since it applies no human judgment.
- Group attempts (ADR 0064): any member within the attempt-visibility scope (current members plus personal submitters) may file a request on the shared attempt; resolution applies to the attempt and fans out to every member's grade/export view.
- Visibility: hidden code tests expose only their student-visible label and outcome in request UI; under anonymous grading (ADR 0065/0066) staff see requests under the same anonymized labels as the grading workspace, so the queue adds no identity exposure. Learners may only request on their own released results.
- No notification system: students see request status and resolution notes on their grade views on next load — the full per-item request history (every request in the dispute chain, oldest first, each with the learner's own request reason), not only the latest request.

## Rationale

Per-item targeting matches how students actually dispute work and keeps each request attached to exactly one resolvable object. Reusing the existing save/regrade paths means every resolution inherits revision checks, audit entries, and invalidation rules rather than creating a parallel scoring channel. The last-saver rule for TAs mirrors actual grading responsibility: whoever last touched the item owns its correctness, while instructors retain override authority consistent with all other grading permissions. Allowing post-export requests avoids forcing a false deadline; the cost — possible Canvas divergence — is contained by ADR 0072's targeted re-export rather than by restricting when disputes may be filed.

## Consequences and tradeoffs

- New domain models/migrations for exam and project regrade requests plus append-only request-event history; new learner endpoints under the existing `learner/` API surface and staff queue endpoints per course/assignment/project; OpenAPI and generated TypeScript types updated.
- TA eligibility requires a precise last-saver lookup: latest `GradingResultEntry` per `GradingResult` (entries are append-only and never deleted, but `actor` is nullable via `SET_NULL` — a null actor means instructor-only) and `ManualScore.last_grader` (also nullable — null means instructor-only). "Items they graded" means last saver, not any past saver.
- Automated test disputes are open to any course staff because resolution is a mechanical re-run under the current published version with no human score judgment; if staff should instead be able to override an automated outcome manually, that would be a new capability requiring its own decision.
- The forced re-execution variant is new machinery, not a reuse of `enqueue_regrade` as-is: it needs its own job-item path (or a force flag through `needs_regrade`, `run_regrade_item`, and `_persist_version_runs`' coverage check), durable dispatch, and cancellation/eligibility checks per the standing Celery rules. Whole-attempt re-runs mean a single-test dispute can perturb other tests — accepted because runner results are the source of truth and every change is audited, but staff should see a preview of which tests will re-run.
- Re-disputes create new request rows rather than reopening old ones, preserving immutable history; staff UI must link the sequence.
- Requests deliberately do not gate review approval or export — a course can export while requests are pending; any later resolution that changes a total triggers ADR 0072 re-export marking.
- No email/push notifications means students must revisit the grade view; acceptable for v1 and consistent with the deferred notification scope.
- Verification: lifecycle/permission/visibility test coverage per the Phase 19 gate; concurrency on one-open-request enforced by database constraint, not check-then-insert.
