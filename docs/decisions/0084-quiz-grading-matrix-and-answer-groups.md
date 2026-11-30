# ADR 0084: Quiz grading matrix and exact-match answer groups

- Status: Accepted.
- Source: PLAN.md M8 (quiz grading); user request for an exam-style quiz grading interface (matrix + per-question same-answer groups with reusable feedback); ADR 0083 grading semantics.
- Affected phases: Phase 28 follow-on (staff grading UI); Phase 29 review/export UX.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Exams grade through a submission matrix plus per-question answer groups produced by
scan OCR (`apps/grouping`, `docs/answer-grouping-contract.md`). Quizzes collect typed
responses (`QuizResponse.payload` JSON + optional file), so there is no OCR pipeline
and no fuzzy-match grouping. Staff still need the same workflow shape: a per-attempt
grading overview, a way to see which students gave the same answer to one question,
and a way to apply one grade/comment to that whole group without N individual edits.

## Options considered

- **Reuse the exam grouping pipeline**: rejected — it is scan/OCR-specific and expects
  rendered page regions; quiz responses have no pages.
- **Canonical exact-match keys per question type**: responses are normalized into a
  deterministic JSON key (MC option ids sorted; numeric values normalized;
  short-answer text strip/lowercase per the question's expected-answer flags;
  ordering/matching keyed by position/pair). File uploads can never be proven equal,
  so each becomes a singleton group; `None`/empty payloads form a "No answer" bucket.
- **Similarity/fuzzy grouping**: rejected — typed answers either match canonically or
  not; fuzzy matching would hide real differences and add unverifiable behavior.

## Decision

- `apps/quizzes/grading.py` gains `question_grading_groups()` (per-question groups
  of all quiz attempts — in-progress included, each member labelled with
  `attempt_state`; sorted by size descending, "No answer" last) and
  `apply_group_grade()` (bulk grade fan-out).
- `apply_group_grade` routes every target through the existing `set_manual_grade`
  path — same per-target transaction, CAS `expected_revision`, bounds validation,
  and `QuizGradeEntry` audit rows as the single-grade PUT. Per-target results report
  `saved`/`conflict`/`invalid`/`missing` so one stale attempt never aborts the batch.
  `excluded` is tri-state on the apply endpoint: omitted preserves each member's
  current exclusion (a shared comment/score cannot silently un-exclude); explicit
  `true`/`false` sets or clears it.
- Grouping is a review/grade-propagation aid only: it never auto-scores and carries
  no OCR or identity-matching semantics. The grading-matrix cell links to the
  per-question groups page, mirroring `GradingMatrixPage` → `AnswerGroupsPage`.

## Rationale

Exact-match canonical keys are deterministic, cheap, and honest about what "same
answer" means for typed payloads. Routing bulk apply through `set_manual_grade`
preserves every Phase 28 invariant (CAS, audit, bounds) instead of introducing a
parallel write path.

## Consequences and tradeoffs

- Group membership is exact-match only; near-duplicate answers (e.g. "mitosis" vs
  "Mitose") may split when normalization flags differ — acceptable for a review aid.
- Bulk apply is per-target CAS, so partial success is normal; the UI surfaces
  per-target statuses for refresh/retry rather than rolling back.
- New staff endpoints: `GET .../questions/<qid>/grading-groups/` and
  `POST .../questions/<qid>/grades/apply/` (staff = instructor or TA, membership-
  scoped like all quiz grading routes).
- Quiz page restructured into linked sections (Rubric / Submissions / Grading /
  Review & export) mirroring `PdfAssignmentPage`; release control and Canvas/CSV
  export live on the review page.
