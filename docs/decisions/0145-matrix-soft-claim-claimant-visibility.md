# ADR 0145: Matrix soft-claim claimant visibility

- Status: Accepted.
- Source: User request for the grading matrix to show who is actively grading
  a particular question after soft claims were introduced.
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
holds a claim on a visible submission/question cell.

## Options considered

- **Keep claimant ownership hidden in the matrix.** This preserves the minimal
  contract but does not provide the requested coordination evidence.
- **Expose claimant emails on matrix cells.** Course staff already use a
  course-scoped staff-only matrix and already see grader emails in grading
  progress/result metadata. Claimant emails identify staff coordination state,
  not learner identity.
- **Expose only a generic occupied indicator.** This avoids naming staff but
  cannot answer the practical coordination question of whom to contact before
  deliberately opening the same cell.

## Decision

The staff grading-matrix response includes `active_claimant_emails` on each
row. The field maps scored-leaf question ids to the normalized email addresses
of course staff with unexpired `GradingClaim` rows for that row's displayed
submission version. Only claims relevant to the returned matrix page and leaf
columns are queried or serialized.

Matrix cells render visible “Claimed by …” text for each active claimant and
include that context in the grading link's accessible name. Multiple claimants
may appear because claims remain soft and direct navigation is unrestricted.

This is a visibility amendment to ADR 0144, not a locking or live-presence
system. The next-ungraded response remains aggregate-only, claims still never
authorize/block/serialize writes, and no WebSocket or collaborative editing
channel is added. Claimant information is as current as the matrix response;
it is not represented as exact real-time presence.

## Rationale

Visible ownership makes the existing coordination mechanism understandable and
actionable: staff can see who recently opened a cell before choosing manual
work, while next-ungraded continues to make the authoritative fresh claim
check at navigation time. Email is the established staff identifier in this
API and avoids introducing a parallel display-name model.

Restricting the data to the existing course-scoped staff matrix preserves the
authorization boundary. Because claimant emails are staff metadata rather than
student identity data, exposing them does not weaken anonymous grading of
learner submissions.

## Consequences and tradeoffs

- Matrix responses disclose staff claimant emails only to users already
  authorized for that course's staff grading matrix.
- Claim visibility is lease-based and can reflect a recently closed workspace
  for up to the claim expiry; UI copy must therefore describe a soft claim,
  not guaranteed present activity.
- The matrix response is a snapshot. It can be refreshed by reloading matrix
  data, but this decision does not add polling requirements or real-time
  collaboration infrastructure.
- The additional query is bounded to the current page's displayed versions and
  assignment leaf questions.
- Result revision conflicts remain the integrity mechanism when graders
  deliberately choose the same cell.
