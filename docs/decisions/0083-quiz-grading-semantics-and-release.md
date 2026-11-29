# ADR 0083: Quiz auto-grading semantics, manual overrides, and grade release

- Status: Accepted.
- Source: PLAN.md Phase 28 / M8 quiz requirements; issue #357 (P28-01).
- Affected phases: Phase 28 (grading UI, release), Phase 29 (Canvas export reads released totals).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 27 stores learner responses but assigns no scores. Phase 28 needs
a deterministic auto-grading engine for the question types that carry
an answer key, a manual-grading path for essay/file answers, an
append-only audit trail, and a release event after which learners may
see per-question scores — while pre-release surfaces must never leak
them.

## Options considered

- **Grading trigger** — grade on response save vs. only on submit.
  On-save (plus a full recompute inside `submit_attempt`) was chosen:
  staff see live auto-scores while reviewing, and submit remains the
  authoritative freeze+recompute point. Celery was rejected — scoring
  is pure Python over already-loaded rows.
- **Partial credit** — all-or-nothing vs. fractional for
  multiple-choice/ordering/matching. Fractional credit was chosen:
  `points * correct_fraction` quantized half-up to 2 decimals, with
  multiple-choice using `max(0, hits - misses) / total_correct` so a
  wrong pick cancels a right one and select-one degenerates to
  all-or-nothing. Short answer and numeric stay binary (match/miss).
- **Manual-grade stickiness** — recompute always vs. preserve manual.
  Manual grades are sticky: autosave/submit recomputation never
  overwrites `source="manual"` rows; staff must edit or clear
  explicitly, preventing a late autosave from silently discarding a
  staff judgment.
- **Missing vs. zero vs. excluded** — three distinct states on
  `QuizAnswerGrade`: `ungraded` (no score; never counts as zero and
  blocks "complete"), `graded` (points set, including a real 0.00 for
  unanswered auto-gradable questions), `excluded` (staff removed the
  question; leaves earned and possible totals).
- **Release model** — per-attempt release vs. course-wide permanent
  event. `QuizRelease` mirrors `ProjectRelease`: one row per quiz,
  permanent-open, idempotent POST; no unrelease path.

## Decision

- `apps/quizzes/grading.py` — pure `Decimal` scoring per type
  (short-answer normalize→accepted/regex `fullmatch`, numeric
  tolerance, T/F exact, MC/ordering/matching fractional). Returns
  `None` for manual-only types.
- `QuizAnswerGrade` — unique `(attempt, question)`; `state`,
  `points`, `max_points` snapshot, `source`, `comment`, `graded_by`,
  CAS `revision`.
- `QuizGradeEntry` — append-only audit (`before`/`after` snapshots),
  same discipline as `GradingResultEntry`.
- `set_manual_grade` — staff score/comment/exclude with
  `expected_revision` CAS, bounds-checked against leaf points. An
  absent `points` key preserves an existing graded score (comment-only
  edits cannot wipe it); explicit `null` clears to `ungraded`.
- `QuizRelease` + `POST/GET .../quizzes/<id>/release/` — staff-only,
  idempotent.
- Learner attempt document gains `released`, `grades`, and
  `grade_totals` — populated only when a `QuizRelease` row exists
  **and** the attempt is `submitted`; staff attempt documents always
  carry `grades`/`grade_totals`. The submitted-only gate prevents a
  live correctness oracle: an in-progress learner would otherwise see
  auto-scores refresh on every autosave after an early release.
- Auto-grading hooks: `save_response`, `save_response_file`,
  `clear_response_file`, and `submit_attempt` (full recompute).

## Consequences and tradeoffs

- Regex grading uses `re.fullmatch` on the normalized answer; the
  authored pattern was compile-validated at authoring time but Python
  `re` has no match timeout — pathological patterns could be slow.
  Bounded by the 20k-char answer cap; revisit if abuse appears.
- Fractional partial credit is a product choice recorded here; Phase
  29 export inherits these totals unchanged.
- Grade rows are created lazily on first recompute/manual write;
  `grade_totals` treats missing rows as ungraded leaves.
- `matching` left and right values are unique per question
  (`services.py` enforces both); correctness is per-pair.

## Verification

`apps/quizzes/tests/test_grading.py` (13 tests): per-type auto-score
unit coverage incl. partial credit, autosave/submit grade creation,
manual CAS + audit + sticky-manual, release gating (pre-release
payload contains no score fields), staff authz, and
ungraded/zero/excluded totals. Gate evidence in `docs/PROGRESS.md`
(P28-GATE).
