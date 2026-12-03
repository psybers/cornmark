# ADR 0085: Quiz regrade requests

- Status: Accepted. Amended 2026-12-02: any resolved request may be re-disputed, not only `denied` ones. Amended 2026-12-03: learner views carry the full per-question request history, not only the latest request; amended again 2026-12-03: history entries include the learner's own request reason.
- Source: PLAN.md M8 (quiz grading) and the exam regrade-request precedent (ADR 0071, Phase 19); user request for regrade requests on quizzes.
- Affected phases: Phase 28 follow-on (quiz grading/release); Phase 29 review/export UX.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Exams and code projects let learners dispute a grade per rubric item or
submission (ADR 0071 and the project equivalent), with staff resolving
upheld/adjusted/denied and an append-only event trail. Quizzes grade per leaf
question through `QuizAnswerGrade` (ADR 0083) but had no dispute path: once
release is permanent, a learner had no recourse and staff had no queue. Quiz
exports (Phase 29) also need the ADR 0072 stale-marking analogue so a grade
changed after an accepted Canvas write is visible for re-export.

## Options considered

- **Per-question dispute (chosen)**: mirrors the exam model — one request per
  `(attempt, question)` — because quiz grading is already per-question.
- **Whole-attempt dispute**: rejected — a quiz can have many independently
  graded items; a single dispute would force staff to re-review everything.
- **Reuse the exam `ExamRegradeRequest` models**: rejected — the target
  differs (exam pins a rubric `QuestionResult`; quiz pins a `QuizAnswerGrade`
  on a `QuizAttempt`) and the resolution write path differs (`set_manual_grade`
  CAS vs rubric re-score).
- **Auto-apply adjustments without staff review**: rejected — same as exams,
  every resolution is a human decision with a required note.

## Decision

- `QuizRegradeRequest` + `QuizRegradeRequestEvent` (apps/quizzes) mirror the
  exam pair: statuses pending/upheld/adjusted/denied, partial unique
  constraint allowing one open request per `(attempt, question)`, and a
  `previous` self-FK linking re-disputes after any resolution.
- Learners file via `POST /learner/courses/<id>/quizzes/<id>/regrade-requests/`
  only after the quiz's grades are released and their attempt is submitted;
  the target must be a leaf question with a decided grade (`graded` or
  `excluded` — `ungraded` has no score to contest). The attempt document
  carries per-question request histories — every request, oldest first,
  each with the learner's request reason, status, and student-visible
  resolution note; there are no notifications.
- Staff resolve via `POST .../quizzes/<id>/regrade-requests/<rid>/resolve/`
  with outcome `upheld`/`adjusted`/`denied`, a required note, and — for
  `adjusted` — grading fields (`points`/`comment`/`excluded`) plus
  `expected_revision`, the CAS token of the pinned grade (`0` when none
  exists). The adjusted write goes through `set_manual_grade`, preserving
  per-target audit (`QuizGradeEntry`), bounds, and revision checks; a stale
  token returns 409 and the detail endpoint re-reads the live grade.
- TA resolution rule mirrors exams: a TA may resolve only a request whose
  target grade they last saved; instructors resolve anything.
- Post-export staleness (ADR 0072 analogue): `QuizExportItem.needs_reexport`
  is set when an accepted item's attempt total diverges from its
  `intended_total` and cleared when it reconverges; batch list/detail expose
  `needs_reexport_count`. Grade writes already bump `quiz.results_revision`,
  which keeps pending export items honest via the existing recheck.

## Rationale

Per-question disputes match the quiz grading grain and keep staff review
scoped. Reusing `set_manual_grade` for adjustments preserves every Phase 28
invariant instead of adding a parallel write path, and the CAS token makes
concurrent grade edits fail loudly rather than silently overwrite. The
`needs_reexport` flag mirrors ADR 0072 so post-export corrections surface the
same way exams do.

## Consequences and tradeoffs

- Requests pin `(attempt, question)`; quiz attempts never supersede, so there
  is no "superseded" state like the exam document's — the detail endpoint
  always shows the live grade for context.
- `adjusted` with no grading fields is rejected; `points`/`comment`/`excluded`
  absent preserve current values so a partial adjustment cannot wipe data.
- `needs_reexport` is advisory marking, not a targeted re-export write —
  staff start a new batch, which snapshots current totals under the current
  `results_revision`.
- New staff endpoints: `GET/POST .../quizzes/<id>/regrade-requests/` list +
  detail + `resolve/`; new learner endpoint above. Contract artifacts and
  generated TypeScript types updated.
