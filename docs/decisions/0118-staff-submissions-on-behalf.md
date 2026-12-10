# ADR 0118: Staff submissions on behalf of learners

- Status: Accepted.
- Source: User feature request (2026-12-06); extends ADR 0117 (late submissions and penalties) and the M5/M7 learner-submission surfaces.
- Affected phases: Post-Phase 29 enhancement across PDF assignments and code projects; touches review/export totals via the ADR 0117 penalty path.
- Supersedes: None.
- Superseded by: None; post-release scope clarified by [0122](0122-grade-release-closes-learner-submissions.md).

## Context and problem

Staff sometimes need to submit a PDF assignment or code project for a
student — e.g. the student emailed work that could not be uploaded, or
an accommodation requires staff to enter the submission. The submission
must behave like the student's own in every other respect (same
submission scope, attempt history, grading, review, and export), while
remaining visibly staff-originated to the learner and auditable to
staff. Because such submissions are often late, staff need the option
to waive the ADR 0117 late-submission penalty for that one submission.

## Options considered

- **Reuse the learner intake paths with an explicit staff actor and
  provenance flags** vs a parallel staff-only submission pipeline. A
  parallel path would fork scope resolution, idempotency, job dispatch,
  and grading semantics — exactly the invariants that must not drift.
  Chosen: reuse.
- **Record provenance on the attempt/version row** (`submitted_on_behalf`
  plus the acting `User`) vs inferring it from `submitted_by !=
  enrollment owner`. Enrollment→login links are indirect (approved join
  requests), so inference is fragile; an explicit flag is unambiguous
  and cheap. Chosen: explicit flags.
- **Per-submission penalty exemption flag** (`late_penalty_exempt`) vs
  silently clamping `submitted_at` to the due date. Falsifying the
  receipt timestamp corrupts the audit record and the "late" signal;
  an explicit exemption keeps `submitted_at` truthful while zeroing the
  penalty. Chosen: flag.

## Decision

- `lms.SubmissionVersion` gains `submitted_by` (nullable user FK),
  `submitted_on_behalf`, and `late_penalty_exempt` boolean fields.
  `projects.CodeAttempt` gains `submitted_on_behalf` and
  `late_penalty_exempt` (`submitted_by` already records the uploader).
- New staff endpoints accept a multipart upload plus `enrollment_id`
  and `apply_late_penalty`: PDF assignments at
  `courses/<id>/pdf-assignments/<id>/submissions/on-behalf/`, code
  projects at `courses/<id>/code-projects/<id>/submissions/on-behalf/`.
  Both require course membership (instructor or TA, matching the
  existing staff submission inspection permission) and a published,
  learner-visible profile.
- Submission scope resolves exactly as a learner upload would — a
  grouped student's submission lands on the group subject, attempt
  numbering/limits/cooldowns follow the same scope rules. The staff
  eligibility relaxations are the acceptance deadline and, as clarified
  by ADR 0122, the learner-facing post-release closure: staff may submit
  after the effective due/cutoff or release as an audited correction
  (the open date, attempt limit, and cooldown still apply).
  `apply_late_penalty=false` sets
  `late_penalty_exempt`, which zeroes the ADR 0117 penalty for that
  submission while leaving it marked late.
- Learner-facing documents expose `submitted_on_behalf` so the UI can
  show "submitted by course staff on your behalf"; staff documents also
  expose the acting staff member's name. The earned/adjusted score
  split, penalty display, review approval, and export paths are
  unchanged — an exempt submission simply carries no penalty.

## Rationale

Reusing the learner intake guarantees identical downstream behavior —
group scoping, idempotent replay, private storage, job dispatch for
project runs, and version immutability — while the flags preserve the
audit distinction the feature requires. Keeping the receipt timestamp
truthful matters because lateness itself is information staff and
learners should still see even when the penalty is waived.

## Consequences and tradeoffs

- Quizzes are deliberately out of scope: a quiz attempt is an
  interactive, timed session that cannot be meaningfully "submitted" by
  staff after the fact.
- Staff submissions consume the same attempt limit/cooldown as learner
  submissions; instructors can grant extensions (ADR 0114/0069) if a
  make-up submission would exceed them.
- `late_penalty_exempt` is per submission/version, so a later genuine
  learner resubmission is penalized normally.
- New migrations on `lms` and `projects`; API contract and generated
  types regenerated; staff submission pages and learner submission
  views gain the on-behalf UI/note.
