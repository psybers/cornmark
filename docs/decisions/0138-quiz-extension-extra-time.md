# ADR 0138: Quiz extra time in learner extensions

- Status: Accepted.
- Source: User-directed rework of quiz accommodations: remove extra-time assignment from the quiz submissions page and manage it from the quiz extension form, analogously to code-project extra attempts; either extra time or an extended due date may be present.
- Affected phases: M8 quizzes (Phase 27 attempt lifecycle), course Extensions surface, quiz API contract.
- Supersedes: [ADR 0113](0113-quiz-attempt-extra-time.md).
- Superseded by: None.
- Amends: [ADR 0114](0114-assignment-due-date-extensions.md).

## Context and problem

ADR 0113 stored accumulated extra minutes directly on `QuizAttempt` and exposed a staff mutation on the submissions review surface. ADR 0114 later added per-learner quiz extensions, but only for due dates. This split accommodation management across two staff surfaces and meant an extension could not represent a timed-quiz accommodation unless an attempt already existed.

The user directed that quiz extra time instead belong to the quiz extension form. As with code-project extensions, each grant component is optional but the extension must contain at least one grant.

## Options considered

- **Keep attempt-scoped storage and mirror edits from the extension form.** Rejected: two mutable copies of the same accommodation can diverge and obscure which record is authoritative.
- **Move the total grant onto `QuizExtension` and derive attempt deadlines from it.** Selected: one per-learner record covers attempts that do not yet exist, matches the extension-management permission model, and follows the code-project pattern of optional grant components.
- **Keep the submissions-page endpoint as a compatibility alias.** Rejected: it would preserve the split management surface and bypass the course extension-management policy that governs the new form.

## Decision

- `QuizExtension.extra_time_minutes` is an optional positive whole-minute total. New or changed grants are bounded at 10,080 minutes, carrying forward the prior one-week adjustment bound. Because accumulated legacy totals could already exceed that per-adjustment bound, migration preserves them exactly; an overmaximum legacy total remains effective and does not block unrelated due-date edits, but editing the extra-time grant itself must bring it within the current bound. `QuizExtension.extended_due_at` is now optional as well. A database constraint requires extra time and/or an extended due date.
- Existing nonzero `QuizAttempt.extra_time_minutes` values migrate onto the matching `(quiz, enrollment)` extension, creating an extra-time-only extension when needed; the attempt column is then removed. `QuizAttempt` keeps only the reopen/resume lifecycle fields.
- Learner and staff attempt documents continue exposing `extra_time_minutes`, now resolved from the current extension. Deadline calculation is unchanged in shape: ordinary timed attempts receive `min(start + limit, extension-aware acceptance deadline) + extra time`; the extra-time tail may pass the due date for that attempt only.
- Creating an extra-time grant or increasing its total while the learner's attempt is submitted re-opens that attempt. The reopened clock still starts when the learner next opens it and provides extension minutes only. Decreases never re-open. Removing the entire grant while a reopened window is active closes the attempt again as submitted, preserving the original submission instant and recomputing grades.
- Extra-time changes are rejected once grades are released. Increasing a grant is rejected on untimed quizzes; decreasing or clearing a stale grant remains allowed after a quiz's time limit is cleared.
- Quiz extension create/update/delete remains controlled by the course extension-management policy (ADR 0136). The attempt-scoped `POST .../attempts/<id>/extra-time/` endpoint and submissions-page control are removed rather than aliased.

## Rationale

The extension is the natural per-learner accommodation record and exists independently of attempt creation. Making it authoritative preserves the reopen accommodations already established for timed quizzes while consolidating staff management and authorization in one workflow.

## Consequences and tradeoffs

- `extra_time_minutes` is now a total value edited in place, not a signed delta. Staff increase or reduce the total through the extension form; deleting the extension removes both grant components.
- Because extensions are unique per quiz learner, accommodations can exist before the learner starts. A grant present before a normal submission does not by itself reopen that submission; only a later increase does.
- Deleting an extra-time-only extension is the supported way to remove the final grant because extension rows may not be empty.
- Extension mutations take the target attempt lock before the quiz lock, preserving the attempt→quiz ordering used by attempt writers. Grant/reopen events still have no separate audit trail beyond the extension timestamps and `results_revision` bumps for attempt-state transitions, matching the prior tradeoff.
