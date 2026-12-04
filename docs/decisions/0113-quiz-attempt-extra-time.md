# ADR 0113: Per-attempt extra time on timed quizzes

- Status: Accepted
- Source: User feature request — staff can grant a specific learner extra
  time on a quiz that has a time limit; the grant is per-attempt, extends
  the deadline, may run past the due date, and re-opens a submitted
  attempt with extension-minutes-only.
- Affected phases: M8 quizzes (Phase 27 attempt lifecycle); extends
  ADR 0112 within the existing quiz profile — no PLAN.md gate changes.
- Supersedes: None.
- Superseded by: None.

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
  accumulates every grant; `QuizAttempt.reopened_at` records the last
  re-open instant (null until a submitted attempt is re-opened).
- `attempts.attempt_deadline` returns, for timed quizzes:
  - `reopened_at + extra_time_minutes` when `reopened_at` is set —
    extension minutes only, and it may exceed the due date;
  - otherwise `min(started_at + time_limit_minutes, effective due)
    + extra_time_minutes` — the extension is added **after** the due
    clamp, so it alone may push the deadline past the due date.
- `attempts.grant_extra_time` adds minutes under the attempt+quiz row
  locks; on a `submitted` attempt it also sets `state=in_progress`,
  clears `submitted_at`, and stamps `reopened_at`. Untimed quizzes
  reject grants (409). `POST .../attempts/<id>/extra-time/` is
  staff-only (instructor or TA, course membership) and returns the
  staff attempt document.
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

- Repeated grants accumulate: a second grant on a reopened attempt
  re-bases the window to `new reopened_at + total extra`, so the
  learner gets the full accumulated extension again — generous but
  staff-controlled and simple to reason about.
- A reopened attempt's earlier grades remain until resubmission
  recomputes them; release gating already hides scores while the
  attempt is `in_progress`.
- Export eligibility is unchanged: only `submitted` attempts export,
  so a reopened attempt drops out until the learner resubmits.
- Clearing the quiz's `time_limit_minutes` later leaves reopened
  attempts without a deadline (untimed semantics) — acceptable since
  the limit is a quiz-level setting.
- Grants are bounded at `MAX_EXTRA_TIME_MINUTES` (10 080 = one week)
  per grant and cannot be revoked or reduced — a mistaken grant is
  corrected by granting the difference only via support tooling, not
  the API. Grant/reopen events are not separately audited beyond the
  attempt row and `results_revision` bump.
- The learner client learns about a mid-quiz grant on its next
  attempt-document refresh: autosave responses and a 30-second poll
  while the countdown runs. A grant landing in the final seconds
  before the old deadline can still be beaten by the client-side
  auto-submit; the server then treats it as a normal submit and staff
  can grant again to re-open.
