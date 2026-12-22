# ADR 0113: Per-attempt extra time on timed quizzes

- Status: Accepted
- Source: User feature request — staff can grant a specific learner extra
  time on a quiz that has a time limit; the grant is per-attempt, extends
  the deadline, may run past the due date, and re-opens a submitted
  attempt with extension-minutes-only.
- Affected phases: M8 quizzes (Phase 27 attempt lifecycle); extends
  ADR 0112 within the existing quiz profile — no PLAN.md gate changes.
- Supersedes: None.
- Superseded by: [ADR 0138](0138-quiz-extension-extra-time.md).

## Context and problem

Timed quizzes (ADR 0112) give every learner the same
`time_limit_minutes` window. Accommodations need per-student relief:
a learner may need more time than the quiz allows, possibly after the
attempt closed or even after the quiz's due date passed. Requirements
that shape the design:

- Extra time is granted per attempt by staff, from the submissions
  review surface, in whole minutes.
- The student gets the original time limit **plus** the extension —
  the grant adds on top of the normal deadline.
- The extension may run past the effective due date for that attempt
  only; everyone else's freeze is unchanged.
- Granting to an in-progress attempt simply extends its deadline.
- Granting to a submitted attempt re-opens it; the learner then gets
  **the extension minutes only** — not a fresh full limit — counted
  from the reopen instant, and may revise the preserved responses.

## Options considered

1. **Store a per-attempt deadline override** set by staff. Simple, but
   loses the relationship to the quiz limit and makes repeated grants
   ambiguous (set vs. add), and cannot express "extension only" for a
   reopened attempt without a second field anyway.
2. **Accumulate `extra_time_minutes` + `reopened_at` on `QuizAttempt`**
   (chosen). The deadline stays derived — never stored — so quiz
   limit/due changes keep applying consistently, and one pair of fields
   covers both the in-progress extension and the reopened window.
3. **Per-attempt `Quiz` clone / separate quiz for accommodated
   learners.** Rejected: duplicates the whole question tree and breaks
   the one-attempt-per-quiz model.

## Decision

- `QuizAttempt.extra_time_minutes` (non-negative int, default 0)
  accumulates every grant net of revocations;
  `QuizAttempt.reopened_at` records the last re-open instant and
  `QuizAttempt.resumed_at` the learner's first contact after it (both
  null until a submitted attempt is re-opened / resumed).
- `attempts.attempt_deadline` returns, for timed quizzes:
  - `resumed_at + extra_time_minutes` once the learner has re-opened
    the attempt (`resumed_at` set), `None` before that — extension
    minutes only, and it may exceed the due date;
  - otherwise `min(started_at + time_limit_minutes, effective due)
    + extra_time_minutes` — the extension is added **after** the due
    clamp, so it alone may push the deadline past the due date.
- `attempts.adjust_extra_time` applies a signed minute adjustment
  under the attempt+quiz row locks; on a `submitted` attempt a
  **positive** adjustment also sets `state=in_progress`, stamps
  `reopened_at`, and resets `resumed_at` — `submitted_at` is preserved
  as the last submission time. Negative adjustments never re-open; they
  only reduce the stored total. Untimed quizzes reject positive
  adjustments (409) but still accept revokes so a stale grant stays
  remediable after the quiz's time limit is cleared, and all
  adjustments are rejected once grades are released (409) — a
  post-release re-open would have no deadline and no close path.
  `POST .../attempts/<id>/extra-time/` is staff-only (instructor or
  TA, course membership), accepts `minutes` in
  `[-MAX_EXTRA_TIME_MINUTES, MAX_EXTRA_TIME_MINUTES]` excluding zero,
  and returns the staff attempt document. Revoking down to zero on a
  re-opened attempt re-closes it as `submitted` (grades recomputed,
  original `submitted_at` kept); revoking more than was granted is a
  400.
- The reopened clock starts on the learner's next open, not the
  grant: `QuizAttempt.resumed_at` is stamped by the first learner
  attempt read (GET/POST attempt) or write (autosave/file/submit)
  after reopening, and `attempt_deadline` returns
  `resumed_at + extra_time_minutes` — extension minutes only. Before
  resume there is no deadline: the attempt stays open under the
  due-date freeze alone.
- Grade release (`grading.release_quiz`) closes every re-opened
  in-progress attempt via `attempts.close_reopened_attempts` — the
  backstop for attempts the learner never resumed (and any resumed
  window still running) so release never leaves quiz attempts open.
  Never-resumed attempts keep their original `submitted_at` (no new
  submission occurred); the close runs before the quiz row lock so the
  transaction preserves the attempt→quiz lock order used everywhere
  else, and grade entries carry the releasing actor.
- `_ensure_writable` and the learner document's `writable` flag let a
  timed attempt's deadline govern writability alone — the due-date
  freeze applies only when no deadline exists (untimed quizzes), so an
  extension legitimately keeps writes open past the due date.
- Auto-submit (beat sweep + lazy expiry) needs no changes: it already
  recomputes `attempt_deadline`, so extended and reopened deadlines
  are honored, including re-submitting a reopened attempt whose
  extension elapses.
- Learner and staff attempt documents expose `extra_time_minutes`;
  staff documents also expose `auto_submit_at` (the current deadline).

## Consequences and tradeoffs

- Grants are bounded at `MAX_EXTRA_TIME_MINUTES` (10 080 = one week)
  per adjustment and can be revoked with a negative adjustment;
  revoking the entire grant on a re-opened attempt re-closes it.
  Grant/revoke/re-open events are not separately audited beyond the
  attempt row and `results_revision` bump.
- A further positive grant on an already re-opened attempt extends the
  running window from the same `resumed_at` (`resumed_at + new total`)
  rather than re-basing the clock; only a grant on a `submitted`
  attempt re-opens and re-bases via a fresh `reopened_at`/`resumed_at`
  pair. This can be generous to the learner but is staff-controlled
  and simple to reason about.
- A re-opened attempt's earlier grades remain until resubmission
  recomputes them; release gating already hides scores while the
  attempt is `in_progress`.
- Export eligibility is unchanged: only `submitted` attempts export,
  so a re-opened attempt drops out until the learner resubmits.
- Clearing the quiz's `time_limit_minutes` later leaves re-opened
  attempts without a deadline (untimed semantics) — acceptable since
  the limit is a quiz-level setting; positive adjustments are then
  rejected while revokes remain allowed.
- Grants/revokes are frozen once `QuizRelease` exists, so a mistaken
  grant discovered after release is corrected through grade review
  rather than attempt re-opening.
- The learner client learns about a mid-quiz grant on its next
  attempt-document refresh: autosave responses and a 30-second poll
  while the countdown runs. A grant landing in the final seconds
  before the old deadline can still be beaten by the client-side
  auto-submit; the server then treats it as a normal submit and staff
  can grant again to re-open.
