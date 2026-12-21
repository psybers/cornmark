# ADR 0129: TA exam scan ingestion and packet matching

- Status: Accepted.
- Source: User decision on 2026-12-13 — for exams, TAs should have capabilities analogous to their assignment workflow: upload scans, match packets to students, grade, review totals/statistics, preview exports, and download CSVs.
- Affected phases: Phase 3 exam scan ingestion/matching, Phase 6 grading integration, and Phase 9 review/export interactions; no outline/rubric setup, later template-structure management, review-approval, LMS-export, or staff-administration permission is widened.
- Supersedes: None.
- Superseded by: Partially superseded by [ADR 0135](0135-duplication-target-staff-and-instructor-sources.md) for exam-duplication target membership only.
- Amended by: [ADR 0132](0132-ta-exam-creation-settings-and-deletion.md) — TAs may create an exam through the initial blank-template upload, edit the assignment-level regrade window, and delete an unused exam configuration; later template-structure management remains instructor-only; [ADR 0136](0136-course-staff-action-policies.md) — LMS export/reconciliation mutations now follow the course grade-export policy rather than a uniform instructor-only rule.
- Amends: [ADR 0007](0007-exam-processing.md), [ADR 0019](0019-local-ocr-engine-and-match-evidence.md), [ADR 0021](0021-scan-batch-packet-splitting.md), [ADR 0022](0022-packet-match-confirmation.md), [ADR 0023](0023-local-ocr-suggestions.md), and [ADR 0024](0024-match-integrity-and-reprocessing.md) by changing the human scan-ingestion/matching role from instructors only to course instructors and TAs.

## Context and problem

Uploaded-scan exams previously treated the entire ingestion and matching API as instructor-only. TAs could grade confirmed submissions and read review results, but could not upload scan batches, inspect or correct batch/page order, run OCR, confirm or override packet matches, or read packet evidence needed for that workflow.

That restriction made routine exam operations depend entirely on instructors even though TAs already carry substantial grading responsibility. It also did not protect a distinct structural boundary: scan ingestion and matching operate on batches, packets, identity evidence, and enrollment links, while template/structure management, review approval, and LMS export are separate operations.

Grading, review totals/statistics, export preview, and CSV download access were already available to course staff before this decision. The remaining question was the scan-ingestion/matching boundary.

## Options considered

- **Keep all exam ingestion and matching instructor-only** — rejected for this product policy because it prevents TAs from performing ordinary operational grading work even though they are already trusted with grades and learner feedback.
- **Allow instructors and TAs to ingest scans and match packets** — chosen. The workflow is course-scoped, audited where identity state changes, and bounded by existing batch deletion and matching invariants.
- **Also broaden later template management and post-grading identity correction** — rejected. Template replacement/revision/version management changes the exam structure, and post-grading identity correction moves existing scores and invalidates review/export; both remain instructor-only.

## Decision

Course instructors and TAs may use the scan-ingestion and packet-matching workflow for courses where they are members. This includes listing and uploading scan batches, inspecting batch/packet pages and private packet evidence, correcting batch/packet page order, detecting or setting the batch version, deleting batches when the existing service invariants permit deletion, running OCR match suggestions, viewing verification state, confirming/unconfirming/overriding matches, using bulk confirmation, and reading template/version metadata needed by the scan UI.

Course TAs must not gain authority over exam structure or post-grading identity correction. Exam duplication (target-side instructor-only at the time of this decision; see partial supersession by ADR 0135), blank-template replacement/revisions/renders/crop previews, template-version create/detail/question configuration, outline/rubric/setup publication, post-grading identity-correction preview/apply, review approval, LMS export/reconciliation, staff membership/invites, and generic job management remain under their existing instructor-only rules. Unrelated users remain unauthorized and receive the existing hidden-course response.

OCR remains advisory only: it never confirms identity by itself. Confirmed matches remain transactional, revision-checked enrollment links; unconfirmed packets remain outside grading/review/export eligibility as before.

## Rationale

Scan ingestion and first-pass packet matching are operational preparation for grading, the area where TAs already share responsibility. The actions are course-scoped and constrained by strong invariants: batch deletion is refused while processing or once confirmed grading provenance exists, post-confirmation page rewrites are audited, concurrent matches use revision checks, and unresolved collisions cannot be overwritten.

Keeping template management instructor-only preserves the structural boundary around what constitutes the exam. Keeping post-grading identity correction instructor-only preserves the stronger accountability boundary for moving existing scores and invalidating review/export after grading has begun.

## Consequences and tradeoffs

- A TA can upload a malformed or incorrect scan batch. Existing validation, splitting, deduplication, and page-order correction apply; because failed or in-flight batches can block review/export, TAs can also delete batches when no confirmed grading provenance makes deletion unsafe.
- A TA can confirm an incorrect packet identity before grading. This is visible in match audit state, can be corrected through the ordinary unconfirm/rematch workflow before grading, and is consistent with the trust already placed in TAs for grading and feedback release.
- Regression tests must cover representative TA scan upload/matching success, continued non-member rejection, and unchanged TA rejection for template management, exam duplication, post-grading identity correction, review approval, and LMS export.
- Documentation must distinguish shared scan ingestion/matching from instructor-only exam template management and post-grading identity correction.
