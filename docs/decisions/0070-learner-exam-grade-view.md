# ADR 0070: Learner exam grade view and course-wide grade release

- Status: Accepted (implemented).
- Source: User request — students should be able to view a graded exam once it is released: per-question grades, applied rubrics, and feedback, in a view similar to the grading workspace, linked from the learner coursework list.
- Affected phases: Learner surfaces (post-gate; extends ADR 0038 learner scope).
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0125](0125-matched-work-learner-exam-visibility.md) — learner exam visibility requires the caller's active matched work; the release and own-submission feedback decisions below otherwise stand. ADR 0124 briefly release-gated the list but is superseded.

## Context and problem

Learners can already list exams on their coursework page (`/api/v1/learner/courses/{id}/exams/`, ADR 0038 scope), but `grade_released` was derived from accepted Canvas `ExportItem`s and exam viewing was deferred — the card showed an inert "View exam" button. PLAN.md gives instructors per-question grading with rubric selections, adjustments, and comments, but no learner-facing surface exposes those results. Two decisions were needed: what "released" means for an exam, and what the learner may see.

## Options considered

- **Reuse Canvas export acceptance as the release signal** — rejected: export writes only totals to the LMS and requires a destination, approval, and a successful write; instructors may want learners to see detailed feedback without (or before) any LMS export, and export acceptance is per-student rather than a deliberate course-wide disclosure.
- **Tie release to review approval** — rejected: approval certifies the review state for export eligibility; grade release to learners is a separate disclosure decision that should not be implied by it.
- **New `ExamGradeRelease` row mirroring `ProjectRelease`** — selected: a one-to-one, permanent-open marker on the assignment, created by an explicit instructor action, matching the established project-release pattern.
- **Reuse the staff grading workspace endpoints for learners** — rejected: those endpoints expose roster-wide data (other students' names, queue, matrix) and staff-only mutations; a dedicated learner document returns only the caller's own version.

## Decision

- `grading.ExamGradeRelease` is a `OneToOneField` on `lms.Assignment` with `released_at`/`released_by`, mirroring `projects.ProjectRelease`. `GET/POST /api/v1/courses/{course}/assignments/{assignment}/grading/release/` exposes state and performs the release; POST is idempotent and there is no unrelease path. Any course member may release (same staff scope as project release); it never writes to the LMS.
- Learner exam list `grade_released` now reflects `ExamGradeRelease` existence rather than accepted export items.
- `GET /api/v1/learner/courses/{course}/exams/{assignment}/` returns the released grade document for the caller's own active acknowledged `SubmissionVersion`: exam name/points, per-leaf-question results (status, score, adjustment, comment, applied rubric entries with title/description/points/group), total, workspace fields (`files`, `question_regions`, `applicable_question_ids`, `packet_id`/`packet_page_count`), and `version` metadata. It 404s — like every learner surface — until release exists, for non-learners, for learners without active matched work (ADR 0125), and for non-exam-mapped assignments.
- `GET /api/v1/learner/courses/{course}/exams/{assignment}/files/{file_id}/` streams one `IMPORTED` file on the caller's own active version only, release- and matched-work-gated. Packet-backed versions support `?ink=enhance`; under course anonymous grading the identity regions are blacked out on every packet variant (ADR 0066), and an orphaned uploaded-exam packet link fails closed with 404.
- Learners whose matched submitted work has no acknowledged active version see `version: null`, no files, and every question ungraded; learners with no matched work cannot reach the document at all after ADR 0125. Excluded/missing submissions expose no results.
- Frontend: `LearnerExamPage` (`/learner/courses/:courseId/exams/:assignmentId`) renders a read-only split view modeled on the grading workspace — `PdfPane` with file picker, ink toggle, zoom-question framing, and region highlights on the left; per-question score/rubric/comment panel on the right. Released exam cards on the coursework page link to it; unreleased cards show no exam action. The Review page gains a "Learner grade release" block with the release button/state.

## Rationale

A dedicated release marker gives instructors an explicit, auditable, permanent disclosure control independent of the LMS export pipeline, matching how project grades already work. Scoping the learner document to the caller's own active version reuses the ADR 0038 no-existence-leak rule and avoids exposing roster data; reusing `version_workspace` fields lets the learner PDF view mirror the grading view without a second layout model.

## Consequences and tradeoffs

- New `ExamGradeRelease` model/migration (`grading` 0008), release service functions, learner detail/file endpoints, and contract additions (`LearnerExamDetail` et al., `GradeRelease`, release path, learner exam detail/file paths).
- Release is course-wide and irreversible by design; correcting a wrongly released grade requires a follow-up grading fix, not unrelease. Release does not require review approval or a configured LMS destination.
- Anonymous grading redaction applies to learner file downloads exactly as to staff downloads; learners never receive identity-region pixels.
- `grade_released` semantics changed from "export accepted" to "release row exists" — matched exams graded but not yet released correctly show as pending.
- Verification: backend pytest for release endpoint authz/idempotency and learner detail/file gating; Vitest for the coursework card link, learner exam page, and Review release control; OpenAPI/`schema.d.ts` regenerated.
