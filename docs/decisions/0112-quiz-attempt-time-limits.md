# ADR 0112: Quiz attempt time limits and auto-submit

- Status: Accepted
- Source: User feature request — optional per-quiz time limit (minutes) that auto-submits the learner's attempt, including when the learner navigates away; the limit never extends past the effective due date.
- Affected phases: M8 quizzes (Phase 27 attempt lifecycle); no PLAN.md gate changes — this adds a setting within the existing quiz profile.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Instructors want timed quizzes: a learner who starts gets N minutes, after
which the attempt submits itself. Requirements that shape the design:

- The clock starts only when the learner actually starts (the explicit
  "Start quiz" action that creates the `QuizAttempt`), not when they view
  the quiz.
- `start + limit` must not exceed the effective due date — a late start
  gets a proportionally shorter limit.
- Auto-submit must happen even if the learner closes the tab, so the
  server — not the browser — owns the deadline.
- The learner must see remaining time while taking the quiz.

## Options considered

1. **Per-attempt Celery `apply_async(eta=deadline)`** scheduled at attempt
   creation. Precise, but a scheduled message is lost if the broker or
   worker drops it before delivery, and re-scheduling is needed whenever
   the quiz's limit or due date changes after attempts exist.
2. **Periodic beat sweep** (chosen) that scans in-progress attempts on
   timed quizzes and submits those past their deadline, plus lazy expiry
   on learner-facing reads. Robust to missed runs and config changes —
   the deadline is always recomputed from current `time_limit_minutes`,
   `started_at`, and the effective window — at the cost of up to one sweep
   interval (~30 s) of submission latency.
3. **Client-side only** countdown calling submit. Rejected: does not
   satisfy "auto-submits anyway" when the learner navigates away.

## Decision

- `Quiz.time_limit_minutes` (nullable positive int) configures the limit;
  `QuizAttempt.started_at` records the start instant (attempt creation),
  with `created_at` as the fallback for rows predating the field.
- `attempts.attempt_deadline` computes `min(started_at + limit, effective
  due)`; `None` for untimed quizzes. Attempts cannot be created after the
  effective due time, so a late start can never produce an auto-submitted
  empty attempt.
- `quizzes.submit_expired_attempts` runs on Celery beat every 30 s and
  calls `attempts.auto_submit_attempt` (idempotent; it revalidates the
  deadline under the row locks so a mid-flight limit/due change cannot
  submit an attempt that is no longer expired). Learner attempt
  GET/POST/submit endpoints additionally call `expire_attempt_if_due` so
  a returning learner sees the closed attempt immediately.
- Autosave/file writes freeze at the deadline via `_ensure_writable`;
  the explicit submit endpoint treats a submit at/past the deadline as
  the auto-submit landing (`_ensure_submittable`), while untimed quizzes
  keep the existing due-date submit freeze.
- The learner attempt document exposes `started_at` and `auto_submit_at`;
  the quiz detail document exposes `time_limit_minutes`. The learner UI
  counts down to `auto_submit_at` and fires the normal submit path at
  zero.

## Consequences and tradeoffs

- Auto-submit latency is bounded by the 30 s sweep interval (plus lazy
  expiry on reads); the client-side countdown submits at the exact
  instant while the page is open.
- Untimed quizzes are unchanged: the due date still freezes answers
  without auto-submitting, preserving the "staff review partial work"
  rule.
- A timed quiz whose deadline clamps to the due date auto-submits at the
  due instant, slightly earlier than untimed quizzes would freeze.
- Changing `time_limit_minutes` or the schedule affects all in-progress
  attempts on next evaluation — acceptable because the limit is a quiz
  setting, not a per-attempt contract.
