# ADR 0139: Quiz linking on assignments with existing LMS submission rows

- Status: Accepted.
- Source: User-approved decision (instructor scenario: an LMS-synced assignment whose only content is synced `Submission` rows could not host a quiz — the opaque "already used by another CornMark feature" error blocked a legitimate workflow).
- Affected phases: M8 quizzes (quiz creation guard), assignment-in-use invariants shared with exams/PDF assignments/code projects.
- Supersedes: None.
- Superseded by: None.

## Context and problem

`apps.quizzes.services._assignment_in_use` blocks quiz creation when any of several conditions hold: exam ingestion mode (`uploaded_scans`/`student_uploads`), an exam template, outline questions, **any local `Submission` row** (`assignment.submissions.exists()`), a code project, a PDF assignment, or an existing quiz. PDF-assignment creation carries the same composite guard shape; exam and code-project creation never checked submissions directly (their protection is ingestion-mode/deletion-time based), and all three are unchanged by this decision.

The submissions condition is correct for exams, PDF assignments, and code projects: those features genuinely operate on the `Submission` model (packet confirmation creates submissions, grading/export flows read and write them), so pre-existing rows would collide with the feature's own submission lifecycle. Quizzes, however, use `QuizAttempt` as their submission model end-to-end: attempts, grading, review, and grade export are all keyed off attempts and enrollments, never off local `Submission` rows. LMS `Submission` rows synced onto the assignment (e.g. because the instructor collected some work through the LMS before adopting CornMark) are inert for quiz operation. The blanket guard therefore blocked a legitimate workflow: linking a quiz to an LMS assignment that has submission rows but no other CornMark feature.

## Options considered

1. **Keep the blanket guard unchanged.** Rejected: it over-blocks quizzes with an opaque error and no workaround short of creating a duplicate assignment in the LMS, fragmenting the gradebook.
2. **Remove the submissions condition for quizzes only (selected).** Exams, PDF assignments, and code projects keep the full guard unchanged.
3. **Remove the submissions condition everywhere.** Rejected: exams/PDF/projects genuinely interact with `Submission`; mixing pre-existing rows with their lifecycles risks exactly the conflicts the guard exists to prevent.
4. **Merge or migrate pre-existing submissions into quiz state.** Rejected: there is no meaningful mapping — LMS submission rows carry no answers mappable onto quiz attempts, and silently transforming grading data violates the conflict-never-silently-merged principle (ADR 0101, PLAN.md §3).

## Decision

- The `assignment.submissions.exists()` condition is removed from the **quiz** in-use guard only. All other quiz guard conditions (exam ingestion modes, exam template, outline questions, code project, PDF assignment, existing quiz) are unchanged.
- The guards in `apps.exams.services`, `apps.pdfassignments.services`, and `apps.projects.services` are **unchanged** — submissions still block those features.
- Pre-existing LMS `Submission` rows on a quiz-linked assignment remain inert and unaffected: they are not deleted, migrated, or reinterpreted. `QuizAttempt` remains the operative submission model for the quiz. LMS grade export writes quiz grades to the same external assignment as before, exactly as for any other quiz.
- Nothing about this decision weakens the conflict-never-silently-merged principle: no pre-existing data is overwritten or merged; the submissions are simply not part of the quiz domain.

## Rationale

The guard's purpose is to prevent two CornMark features from fighting over the same assignment-scoped data. Since quiz operation never reads or writes local `Submission` rows, the presence of those rows creates no conflict. The narrowing is the minimal change that unblocks the instructor workflow while preserving every real invariant.

## Consequences and tradeoffs

- **Asymmetry is intentional and documented** in the `_assignment_in_use` docstring: the four feature guards are no longer identical, and future changes must evaluate per-feature interaction with `Submission` rather than copying guards blindly.
- **LMS submission import ceases once a quiz is linked**: the sync pipeline excludes quiz-linked assignments from submission-import work entirely (`apps/lms/sync.py` — "Quiz-linked assignments (M8) collect answers through the quiz flow, never through LMS submission import"), re-checked under the same assignment row lock `create_quiz` takes, so the transition is race-free. Pre-existing rows remain in place, inert, but no new rows or missing-work reconciliation are imported while the quiz exists. This is the deliberate tradeoff of linking: the quiz becomes the collection mechanism for the assignment, and an instructor actively collecting work through the LMS should be aware that linking a quiz ends that synchronization.
- **Grade export** targets the same external LMS assignment as before; pre-existing LMS-side grades/comments are subject to the existing export reconciliation rules (ADR 0035/0036), unchanged.
- **No migration or data change** is required; existing quizzes and blocked assignments are unaffected retroactively except that quiz creation is now permitted where it was previously refused.
- **Verification**: backend tests cover quiz creation succeeding with pre-existing submission rows and confirm all other guard conditions (and the other three features' submission guards) still block.
