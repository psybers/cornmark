# ADR 0122: Grade release closes learner submission intake

- Status: Accepted.
- Source: User request — once instructors release grades for quizzes, PDF assignments, or code projects, students must not be able to resubmit.
- Affected phases: Post-Phase 29 learner submission surfaces for code projects (M5), direct-upload/fixed-length PDF assignments (M7/M9), and quizzes (M8); interacts with ADRs 0117 and 0118.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Before this decision, grade release controlled visibility of results but was not a submission boundary. A learner with time remaining under the ordinary due/late/extension window could still upload a newer PDF, submit another code-project attempt, or start/edit/submit a quiz after staff had released grades. Because PDF uploads use newest-attempt-wins semantics and code projects select countable attempts from the retained history, post-release learner writes could invalidate the meaning of the released grade or create work staff did not expect to grade.

The boundary needs to be server-authoritative and consistent across all three learner-submission domains. It also needs a clear relationship with the audited staff-on-behalf correction path in ADR 0118, which exists for work a student could not upload through the learner UI.

## Options considered

- **Close all post-release writes, including staff corrections.** Rejected: it would make ADR 0118 corrections unavailable exactly when a missing or mis-uploaded artifact is discovered during grading/release review, and quizzes already have no meaningful staff-on-behalf interactive attempt.
- **Close only learner self-service submission writes at course-wide release; preserve the audited staff correction path.** Chosen: this implements the student-facing invariant without creating a parallel exception mechanism or weakening provenance.
- **Close per learner only after that learner has a releasable attempt/result.** Rejected: release is already a course-wide event for these domains, and per-learner intake state would be surprising and difficult to explain or enforce consistently for learners without attempts.

## Decision

Once the course-wide release row exists for a quiz, PDF assignment, or code project, learner-initiated submission intake is closed regardless of the ordinary open/due/late/extension window:

- PDF assignments reject learner uploads with a conflict, report `can_upload=false`, freeze learner page-selection edits, and report the selections document read-only.
- Code projects reject new learner submissions with a conflict. Learner project payloads expose course-wide `grade_released` separately from the existing per-learner `released` visibility flag.
- Quizzes reject new attempt creation, answer/file writes, and explicit submission with a conflict; existing in-progress attempts are reported non-writable. Quiz payloads expose course-wide `grade_released` separately from the existing per-learner released-grade gate.
- Learner UI explains the closure instead of presenting an active submit/start control.

The ADR 0118 staff-on-behalf upload path for PDF assignments and code projects remains available after release as an audited correction path. It still records staff provenance and continues to obey the non-deadline eligibility constraints documented there. Staff/TA PDF page-selection correction remains available under the existing staff-selection authority; quizzes remain outside the staff-on-behalf scope because their attempts are interactive learner sessions.

## Rationale

Course-wide release is the point at which staff have chosen to expose outcome state to students. Allowing learner-controlled replacement work after that point would make the released result unstable and would blur the distinction between ordinary submission and correction. Enforcing the rule in the same intake/write services as deadlines, attempt limits, and late windows prevents UI bypasses and keeps group scoping, idempotency, storage, grading, review, and export behavior unchanged.

Keeping staff corrections separate preserves the operational recovery path without giving learners a self-service post-release write. Those corrections are explicit staff actions with provenance and audit visibility rather than student resubmission.

## Consequences and tradeoffs

- Release is permanent, so learner self-service closure is permanent even if an ordinary or extended submission window would otherwise remain open.
- Staff can still correct missing/mis-uploaded PDF or code-project work after release; that is intentional but requires staff judgment because it can alter the underlying attempt history after students have seen results. Any resulting grading/review/export invalidation follows the existing score-change rules.
- In-progress quiz attempts become read-only rather than accepting new learner submissions. Quiz release first finalizes re-opened extra-time attempts and already deadline-expired timed attempts. A timed attempt whose deadline is still future remains frozen; when that deadline arrives, the system sweep finalizes the pre-release response snapshot. That system transition is not new learner intake and cannot include post-release edits.
- Learner project payloads now distinguish course-wide release (`grade_released`) from “released results exist for this learner” (`released`); clients must not use the latter as an intake gate.
- PDF release, project release, and quiz attempt creation/write submission serialize on the same assessment row locks as learner intake, so a release and a learner write have a definite order rather than racing the release-row check.
- Verification requires regression coverage for learner rejection/read-only state and staff-correction availability in each affected domain, plus regenerated API artifacts for the new payload fields.
