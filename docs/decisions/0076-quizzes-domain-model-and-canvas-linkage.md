# ADR 0076: Quizzes — domain model, Canvas linkage, and metadata sync prompts

- Status: Accepted (product decisions confirmed by the user; implemented and verified through Phase 29 — see `docs/PROGRESS.md` P25-01 through P29-GATE).
- Source: PLAN.md §1 (M8), §3 "Quizzes", Phases 25–29.
- Affected phases: 25–29 (M8 acceptance gates).
- Supersedes: None.
- Superseded by: None.
- Amended by: [ADR 0136](0136-course-staff-action-policies.md) — quiz LMS export mutations follow the course grade-export policy rather than a uniform instructor-only rule; review approval remains instructor-only.

## Context and problem

CornMark needed a course workflow where instructors author online quizzes of typed questions and approved learners answer them in an online form, with automatic grading where expected answers are configured, staff review for the rest, instructor-controlled grade release, and Canvas grade passback. Open questions: which existing models the feature reuses versus forks, how the quiz relates to a Canvas assignment (Canvas "Quizzes" is a separate provider feature with no reliable question-content API), how Canvas metadata changes surface to staff, and which learner-access rules apply.

## Options considered

- **`Quiz` OneToOne profile on `lms.Assignment`, same pattern as `CodeProject`/`PdfAssignment`.** Chosen: reuses course authorization, the assignment row's synced `unlock_at`/`due_at`/`points_possible`, and the existing `update_grade` passback path; one profile per assignment is enforced by the same cross-feature guards.
- **A standalone `Quiz` root with its own points/dates unrelated to `lms.Assignment`.** Rejected: duplicates schedule/points state that Canvas already owns and syncs, and loses the passback target.
- **Import Canvas quiz/question content.** Rejected by the user: the linked Canvas object is a normal assignment; only assignment metadata syncs. Question authoring lives entirely in CornMark.
- **Reuse `ProjectSyncPrompt` for quiz metadata changes.** Rejected: the model is `project`-scoped with project-specific apply semantics; generalizing it would touch the shipped M5 tables/APIs for marginal deduplication. A quiz-scoped `QuizSyncPrompt` mirroring ADR 0075 was chosen (Phase 25-02).
- **Sync-prompt "accept" copies the provider value into the override field.** Rejected for quizzes: `open_at`/`due_at` are *overrides* (null inherits Canvas), so copying the provider value would pin a stale snapshot and re-prompt on every subsequent Canvas change. Accept instead **clears the override** (sets the field to null), making the effective window track Canvas again; the provider-value snapshot still governs re-open semantics exactly as ADR 0075. `points_possible` prompts are warning-only (quiz points live on leaf questions validated at publish).
- **Learner access:** reuse the M5 self-registration/join-request model (ADR 0038/0045). Confirmed by the user — students must log in to take a quiz, and approved join requests already link logins to roster enrollments safely.

## Decision

- `Quiz` is a OneToOne profile on `lms.Assignment` within a course, carrying `open_at`/`due_at` overrides (null = inherit Canvas `unlock_at`/`due_at`), a Markdown `description`, a `state` (draft/published), and `revision`/`results_revision` counters. An `lms.Assignment` used by an exam, code project, PDF assignment, or quiz cannot carry a second profile; every profile-claiming path (exam template creation and copy, code-project creation, PDF-assignment creation, quiz creation) checks the others.
- Quizzes never read or write Canvas quiz/question content; course metadata sync refreshes the assignment row and quiz display fields use the effective synced/override values.
- `QuizSyncPrompt` (Phase 25-02) mirrors ADR 0075: one pending prompt per `(quiz, field)` for `open_at`/`due_at`/`points_possible` changes on quiz-linked assignments; accept clears the schedule override ("match Canvas"), dismiss records the decision, and a later provider change re-opens the prompt only when the value differs from the last surfaced/decided snapshot.
- Question trees, attempts, responses, grading, release, images, and export are separate later-phase concerns (ADRs in Phases 26–28); this ADR fixes only the profile/linkage/sync boundary.

## Rationale

The profile pattern is the repository's established answer to "CornMark feature layered on a Canvas assignment" (ADR 0073 precedent) and preserves every existing invariant: course-scoped authorization, Decimal points, revision-checked mutations, and instructor-only export. Keeping question content CornMark-side avoids depending on provider quiz APIs that do not expose it reliably.

## Consequences and tradeoffs

- Cross-feature guards now span four profile models (`ExamTemplate`, `CodeProject`, `PdfAssignment`, `Quiz`) plus outline/submission signals; each profile-claiming path must update the others' `_assignment_in_use`/existence checks. Quiz creation enforces the full matrix in P25-01; the exam/code/PDF paths gained quiz checks, while pre-existing asymmetries among the older profiles (e.g. project/template creation not rejecting every signal) are unchanged legacy behavior tracked for a future cleanup.
- Schedule overrides mean a quiz can diverge from Canvas dates; sync prompts only matter while an override is set — an unset override already tracks Canvas, so no prompt is needed. Documented here so Phase 25-02 does not re-derive it.
- `Quiz.state`/`published` semantics are placeholders until Phase 26 publish validation (leaf-point total must equal `points_possible`); nothing can publish an empty quiz.
- Learner surfaces are deferred to Phase 27; until then quiz endpoints are staff-only (course membership required).
- Deferred: quiz images storage visibility (Phase 26 ADR), auto-grading/matching semantics (Phase 28 ADR), export reconciliation details (Phase 29).
