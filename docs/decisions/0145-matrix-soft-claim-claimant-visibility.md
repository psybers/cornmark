# ADR 0145: Matrix soft-claim claimant visibility

- Status: Accepted; completion filtering amended by [0147](0147-completed-question-claim-release.md).
- Source: User request for the grading matrix to show who is actively grading
  a particular question after soft claims were introduced, refined by the
  follow-up request to place the markers on question columns using “currently
  grading” wording.
- Affected phases: 7-8 (grading workspace, status matrix, and advisory
  navigation).
- Supersedes: None.
- Superseded by: None.

## Context and problem

[ADR 0144](0144-time-limited-soft-grading-claims.md) added expiring soft
claims so next-ungraded can steer graders away from work another grader
recently opened. That decision intentionally keeps claims advisory and exposes
only an aggregate skipped-cell count through next-ungraded. It did not give a
grader looking at the matrix any direct way to see which coworker currently
holds a claim somewhere within a question's grading queue.

## Options considered

- **Keep claimant ownership hidden in the matrix.** This preserves the minimal
  contract but does not provide the requested coordination evidence.
- **Expose claimant display names on matrix question columns.** Course staff
  already use a course-scoped staff-only matrix and already see grader identity
  in roster, grading progress, and result metadata. Claimant names identify
  staff coordination state, not learner identity.
- **Expose only a generic occupied indicator.** This avoids naming staff but
  cannot answer the practical coordination question of whom to contact before
  deliberately opening the same cell.

## Decision

The staff grading-matrix response includes top-level `active_claimant_names`.
The field maps scored-leaf question ids to the display names of course staff
with unexpired `GradingClaim` rows on currently gradable versions for that
question. Display names are the user's first and last name, falling back to
their email only when no name is set. Claims are deduplicated per
grader/question, aggregated across the assignment rather than narrowed by
matrix pagination or row filters, and serialized without identifying the
specific submission cell.

Matrix question-column headers render visible “<name> currently grading” text
for each active claimant. Multiple claimants may appear because claims remain
soft and direct navigation is unrestricted.

This is a visibility amendment to ADR 0144, not a locking or live-presence
system. The next-ungraded response remains aggregate-only, claims still never
authorize/block/serialize writes, and no WebSocket or collaborative editing
channel is added. Claimant information is as current as the matrix response;
it is not represented as exact real-time presence.

## Rationale

Visible ownership makes the existing coordination mechanism understandable and
actionable: staff can see who recently opened work in a question before
choosing manual work, while next-ungraded continues to make the authoritative
fresh claim check at navigation time. First/last names are the established
staff-facing display identity in course roster and account settings, while the
email fallback keeps the marker non-empty for staff who have not set a name.

Restricting the data to the existing course-scoped staff matrix preserves the
authorization boundary. Because claimant names are staff metadata rather than
student identity data, exposing them does not weaken anonymous grading of
learner submissions.

## Consequences and tradeoffs

- Matrix responses disclose staff claimant display names only to users already
  authorized for that course's staff grading matrix.
- Claim visibility is lease-based and can reflect a recently closed workspace
  for up to the claim expiry; UI copy must therefore describe a soft claim,
  not guaranteed present activity.
- The matrix response is a snapshot. It can be refreshed by reloading matrix
  data, but this decision does not add polling requirements or real-time
  collaboration infrastructure.
- The additional query is bounded to currently gradable versions and
  assignment leaf questions, independent of the returned matrix page.
- Result revision conflicts remain the integrity mechanism when graders
  deliberately choose the same cell.

## Amendment note (ADR 0147)

[ADR 0147](0147-completed-question-claim-release.md) narrows the marker population: question columns omit claimant markers once every applicable answer for that question is graded, even if a raced or pre-existing unexpired claim row remains. The staff-only visibility boundary and advisory snapshot semantics are unchanged.
