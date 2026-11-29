# ADR 0081: Quiz attempts, autosave, and private file answers

- Status: Accepted.
- Source: PLAN.md Phase 27 / M8 quiz requirements; issue #353 (P27-01).
- Affected phases: Phase 27 (student quiz-taking), Phase 28 (grading/release reads these rows).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Published quizzes need a learner-facing attempt model: one attempt per
roster-linked approved learner per quiz, per-leaf responses that
autosave until the effective deadline, a server-side freeze, and
private file-upload answers — all without leaking expected answers,
correctness, points, or scores before grade release.

## Options considered

- **Attempt per `(quiz, enrollment)` vs. per submission version** —
  per-attempt versioning was rejected: PLAN.md specifies a single
  attempt editable until the deadline, matching how learners expect a
  quiz form to behave.
- **Autosave granularity** — whole-attempt PUT vs. per-question PUT.
  Per-question CAS on `QuizResponse.revision` was chosen so concurrent
  tabs/devices conflict per answer rather than clobbering the whole
  form, and so file answers can use a separate multipart path.
- **File storage** — reuse the private `default_store` object store
  (same boundary as quiz images and PDF submissions) vs. DB blobs.
  Private store chosen; bytes are served only through authenticated
  routes.
- **Unsubmitted-after-due attempts** — auto-submit vs. leave
  `in_progress` frozen. Left frozen: staff review in Phase 28 sees
  partial work, and the window (not a cron) owns the freeze.

## Decision

- `QuizAttempt` — unique `(quiz, enrollment)`; states
  `in_progress`/`submitted`; `submitted_at` set on submit.
- `QuizResponse` — unique `(attempt, question)`; JSON `payload`
  validated per question type (text, decimal-string numeric, bool,
  option-id list, match map); `file_*` columns for `file_upload`
  answers whose bytes live in `default_store` under
  `quiz-answer-files/...` keys; per-response `revision` CAS counter.
- Window enforcement: attempt creation requires published + past
  effective open; every write re-checks the effective due under row
  locks (`select_for_update` on attempt + quiz); submitted attempts
  reject all writes. `Quiz.results_revision` bumps on every attempt
  lifecycle/write so downstream consumers (Phase 28 grading currency)
  observe changes.
- Publish/unpublish lock: `unpublish_quiz` is rejected once any
  attempt exists — the published question tree is the attempt
  contract.
- Learner payloads strip `expected`, `points`, and option
  `is_correct`; matching items are split into unpaired left/right
  lists so keys are not derivable. Staff attempt views expose
  payloads/files but no score fields (none exist yet).

## Rationale

Mirrors the code-project attempt/grade-release boundaries already in
the codebase (roster-linked enrollment identity, CAS writes, private
file store, no score leakage pre-release) and keeps grading a pure
Phase-28 read over immutable-enough response rows.

## Consequences and tradeoffs

- One attempt per learner means retakes require a future explicit
  reset flow (not in scope).
- Deadline freeze is enforced at write time; an attempt left
  `in_progress` past due is frozen but still reviewable — Phase 28
  must treat it as submittable-for-grading or define finalization.
- File answers are capped at 10 MiB with extension + magic-byte
  checks; no virus scanning (same posture as other private uploads).
- `results_revision` bumps on every autosave — acceptable write
  amplification for quiz-sized data; revisit if profiling disagrees.
