# ADR 0074: Per-attempt question page selection for PDF assignments

- Status: Accepted — implemented and verified through the Phase 22–23 gates (see `docs/PROGRESS.md` P22-GATE/P23-GATE entries); Phase 24 e2e evidence in P24-01.
- Source: PLAN.md §3 "Direct-upload PDF assignments", Phase 22.
- Affected phases: 22–23 (M7).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Learners uploading multi-page PDFs to a PDF assignment must tell staff which pages answer which outline question, so graders are not forced to hunt through the whole document. Staff must be able to correct wrong selections. The selection must not become a grading input or a score input.

## Options considered

- **Page numbers only (ordered list of 1-based page indices per leaf question, per attempt).** Chosen — matches the user's requirement ("which page(s)"), is trivially validatable against the stored `page_count`, and needs no geometry/template machinery.
- **Arbitrary page regions/rectangles.** Rejected for M7: requires coordinate normalization, rendering, and template-like markup that exams already have via marked question regions; deferred as a possible later enhancement.
- **Selection as a separate document/annotation layer vs fields on the grading result.** Selections belong to the submission *attempt*, not to a grader's result — they exist before grading and are shared across graders. Kept as its own model keyed to `(SubmissionVersion, Question)`, parallel to but independent of `GradingResult`.
- **Blocking grading until selection is complete.** Rejected: an empty selection means "whole document," so there is always a well-defined grader view; requiring selection would add a failure mode without protecting scores.

## Decision

- `QuestionPageSelection` holds the current ordered page list per `(submission version, leaf question)`; `PageSelectionEntry` is an append-only audit of every change (actor, timestamp, previous pages, source: student or staff).
- The learner may set/update selections on their active attempt until the effective due time; selections freeze when a newer attempt supersedes them or the window closes. Staff (instructor or TA) may override at any time with the same audit trail.
- Page numbers are validated against the attempt file's recorded `page_count`; duplicates are collapsed, order preserved.
- Selection is display metadata only: it frames the grading workspace's default view for that question and is shown to graders, but every page of the PDF remains reachable and no scoring, review, statistics, or export path reads it.

## Rationale

Keying selections to the immutable attempt (not the logical submission or the grading result) matches the versioning model: each resubmission re-selects, old attempts keep their own selections as history, and graders always see the selection that belonged to the PDF they are grading. Auditing every change preserves the "instructor can override" requirement without allowing silent rewrites.

## Consequences and tradeoffs

- Two writers (learner until deadline, staff anytime) require the same revision/locking discipline as other shared mutable state; the audit table makes conflicts visible rather than silent.
- Selection correctness is advisory: a wrong selection can slow grading but cannot corrupt scores, which is why no verification gate is placed on it.
- Page regions, cross-question page reuse rules, and selection templates across attempts are deferred.
