# ADR 0147: Completed-question grading-claim release

- Status: Accepted.
- Source: User request that grading-matrix “currently grading” markers clear once every answer for that question has been graded rather than waiting for the soft-claim lease to expire.
- Affected phases: 7-8 (grading workspace, status matrix, and advisory navigation).
- Supersedes: None (amends the claim lifecycle in [ADR 0144](0144-time-limited-soft-grading-claims.md) and marker semantics in [ADR 0145](0145-matrix-soft-claim-claimant-visibility.md)).
- Superseded by: None.

## Context and problem

ADR 0144 made soft claims expire five minutes after the last workspace heartbeat, and ADR 0145 surfaced unexpired claims on grading-matrix question columns. After a grader saves the final ungraded applicable answer for a question, those rows can remain active for several minutes even though there is no ungraded work left for them to coordinate. The matrix then incorrectly suggests that someone is still grading that question.

## Options considered

- **Keep expiry-only cleanup.** This preserves the original lease model but leaves the stale marker the user reported.
- **Clear only the matrix marker.** Filtering completed questions out of `active_claimant_names` fixes the visible symptom, but leaves unnecessary claim rows and permits a still-open workspace heartbeat to recreate them.
- **Release claims when the question becomes complete (chosen).** Treat claims as coordination state for unfinished applicable work: the final grading save discards the question's claims, renewal returns no claim once the question is complete, and the matrix ignores any stray/raced rows for completed questions.

## Decision

A question is complete for soft-claim purposes when every currently gradable active version to which that scored leaf applies has a persisted result with status `graded`. Missing, excluded, excused, superseded, and exam-version-inapplicable work follows the same grading-population rules as progress and next-ungraded; legacy `draft` rows do not count as graded.

When a result save makes a question complete, CornMark deletes that assignment/question's `GradingClaim` rows in the same transaction. The claim renewal endpoint returns `204 No Content` rather than creating or renewing a claim for an already complete question, and may also discard stale rows for that question. The grading matrix only includes claimant names for questions with remaining unfinished applicable work, so a raced or pre-existing row cannot make a completed question appear occupied.

This remains advisory coordination only. It does not lock direct navigation or grading writes, does not invalidate existing graded results, and does not add live presence or collaborative editing.

## Rationale

Claims have no distribution value once no applicable ungraded answer remains. Releasing them at completion makes the matrix truthful sooner while preserving the five-minute lease as the cleanup mechanism for interrupted work. The matrix filter is defense in depth because claim renewal is advisory and concurrent requests can race the final save.

## Consequences and tradeoffs

- Completion is evaluated over the assignment's current gradable active-version population, including exam-version applicability. That keeps claim cleanup consistent with progress and next-ungraded but adds a bounded assignment-scoped check to result saves and claim renewals.
- A grader may still open and edit an already graded cell; revision conflict protection is unchanged. The absence of a claim after question completion means only that there is no ungraded work to coordinate, not that review/editing is prohibited.
- Because claims are advisory and requests can race, the database is not treated as exact live presence. Matrix consumers must continue to treat claimant names as a snapshot.
- The claim API now has a successful empty response for completed questions. Clients that only renew in the background can ignore it; no user-facing error is produced for routine heartbeats.
- ADR 0144's expiry behavior remains necessary for unfinished work when a workspace closes or crashes. ADR 0145's staff-only visibility boundary is unchanged.
