# ADR 0124: Release-gated learner exam list

- Status: Superseded by [ADR 0125](0125-matched-work-learner-exam-visibility.md).
- Source: User direction — learners should only see an exam in their coursework list after the exam's grades are released.
- Affected phases: Learner surfaces (post-gate; amends ADR 0038/0070 learner exam visibility).
- Supersedes: None.
- Superseded by: [ADR 0125](0125-matched-work-learner-exam-visibility.md).
- Amends: [ADR 0038](0038-student-identity-and-learner-access.md) and [ADR 0070](0070-learner-exam-grade-view.md) — the exam-list visibility portion only; grade release, detail, file, and regrade behavior are unchanged.

## Context and problem

ADR 0038 allowed approved learners to read minimal exam-mapped assignment summaries, and ADR 0070 used `ExamGradeRelease` to gate the detailed grade/PDF view. Before this change the coursework list showed unreleased exam cards under "Grades pending". That exposed the exam's existence, name, points, and due metadata before staff had deliberately disclosed results, unlike the detailed exam endpoints which already 404ed until release.

## Options considered

1. **Keep unreleased exam summaries visible** — rejected by user direction; metadata visibility is still exam visibility even when grades and files remain hidden.
2. **Add a separate exam draft/published lifecycle** — rejected: exams have no learner submission workflow to publish, and CornMark already has the explicit course-wide `ExamGradeRelease` disclosure boundary. A second visibility state would add staff work and ambiguity without protecting additional behavior.
3. **Filter the existing learner exam list by `ExamGradeRelease`** — selected.

## Decision

`GET /api/v1/learner/courses/{course}/exams/` returns an exam-mapped assignment only when its `grading.ExamGradeRelease` row exists. The existing exclusion of code-project-, PDF-assignment-, and quiz-mapped assignments is unchanged. The response retains `grade_released` for client compatibility; because the list is filtered, it is always true there.

The detailed learner exam and file endpoints remain independently release-gated and continue to 404 before release, for non-learners, and for non-exam-mapped assignments. Release remains course-wide, explicit, permanent, and independent of LMS export. After release, every approved learner in the course can see the exam entry even if they have no submitted work; the detail document still scopes files/results to the caller's own active submission version.

Staff assignment, exam-ingestion, grading, review, release, and export surfaces are unchanged.

## Rationale

This uses the existing deliberate disclosure event as the single learner-visibility boundary. It avoids inventing a parallel draft/published lifecycle for a workflow learners cannot act on before grading, while preserving the established no-existence-leak rule for unreleased learner surfaces.

## Consequences and tradeoffs

- Learners no longer receive advance notice of an exam through CornMark coursework; staff must rely on the LMS or course communication for exam logistics. CornMark exam entries appear only when feedback is ready.
- Because release is course-wide and irreversible, an incorrect release cannot be hidden again; correction remains a grading fix, not unrelease.
- The learner exam-list payload shape and OpenAPI schema are unchanged, but the visibility semantics and client grouping copy change.
- Verification: learner list tests must prove unreleased exam-mapped assignments are omitted, released exams appear, and code-project/PDF/quiz exclusions remain non-vacuous when a release row exists; frontend tests cover released-exam placement and copy.
