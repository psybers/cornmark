# ADR 0144: Time-limited soft grading claims

- Status: Accepted; matrix claimant visibility amended by [0145](0145-matrix-soft-claim-claimant-visibility.md); completion release amended by [0147](0147-completed-question-claim-release.md).
- Source: User-approved staff UX issue 5 remediation: a grader working a
  question should hold a time-limited soft claim, and another grader using
  next-ungraded should be sent to different unclaimed ungraded work.
- Affected phases: 7-8 (grading workspace, status matrix, and advisory
  navigation).
- Supersedes: None.
- Superseded by: None.

## Context and problem

PLAN.md previously treated automatic work claiming as deferred and required
next-ungraded to remain advisory without reserving work. In multi-grader
courses, that leaves a coordination gap: two graders who press next-ungraded
close together can be sent to the same ungraded submission/question cell,
wasting effort and producing avoidable revision conflicts. The user approved
a narrower change: soft, expiring claims that steer assignment of new work
without becoming grading locks.

## Options considered

- **Keep purely advisory next-ungraded.** No new persistence or expiry
  behavior, but the collision remains whenever graders start work close
  together.
- **Exclusive hard locks.** One claimant blocks others from opening or saving
  the cell. This maximally prevents collisions but can strand work when a
  browser closes, requires release/override semantics, and conflicts with the
  plan's advisory/no-locking coordination model.
- **Time-limited soft claims (chosen).** Persist a short lease per
  user/version/question, renew it while that cell is open in the grading
  workspace, and use other graders' unexpired claims only to skip cells in
  next-ungraded. Direct navigation and result saves remain unrestricted.

## Decision

A `GradingClaim` row exists per `(user, submission version, question)`. The
grading workspace acquires or renews it through the course-scoped API when a
cell is open, then renews it once per minute. A claim expires five minutes
after its last renewal. Claims are scoped to gradable active versions and
scored leaf questions applicable to that version.

Matrix/head-of-queue next-ungraded first prefers unfinished cells with
unexpired claims held by the requester, so interrupted work can be resumed
rather than abandoned. This resume priority applies even when another grader
also holds a soft claim on the same cell: because claims are advisory rather
than locks, completing already-started work takes precedence over
redistributing it. It then uses the ordinary queue scan and skips ungraded
cells with unexpired claims held only by users other than the requester.
Its response reports the number of ungraded cells skipped for that reason.

The workspace passes its current version so the cyclic search starts after
that queue position. Workspace searches deliberately do not use the resume
priority pass; they preserve forward movement through never-started work,
while the requester's own unfinished claims remain eligible in ordinary
cyclic order and can be reached on wrap. This prevents stale claims behind
the current cell from causing ping-pong navigation.

Claims are deliberately soft. Multiple users may hold claims on the same cell
if they navigate there directly. Claims never authorize, block, or serialize
result writes; the existing result revision compare-and-swap and conflict UI
remain the integrity mechanism. Claim ownership is not exposed through the
next-ungraded response — only an aggregate skipped-cell count is exposed.

## Rationale

This addresses the common accidental collision without introducing lockup or
override workflows. A five-minute expiry bounds stale claims after a crash or
closed tab, while the one-minute heartbeat gives several missed renewals of
margin in an active foreground workspace. Because claims are advisory, a
stale or incorrect claim cannot corrupt grades or prevent legitimate manual
coordination among staff.

## Consequences and tradeoffs

- Grading writes remain governed by result revisions and append-only audit;
  soft claims add no new write authority and must not be treated as locks.
- Expired rows are retained but inactive. Rows are bounded by
  user/version/question combinations because renewal updates the same row.
- Claim renewal adds small periodic write traffic per active grading cell.
- A grader who leaves a cell may still indirectly steer others away for up to
  five minutes; this is intentional staleness bounded by the lease. The same
  lease intentionally makes their own unfinished claimed cell the preferred
  resume target during that interval.
- If every remaining ungraded cell is claimed, next-ungraded reports
  exhaustion plus the aggregate claimed-ungraded count rather than implying
  grading is complete.
- Course access checks are the same course-scoped authorization used by the
  grading APIs. Cross-course/version/question mismatches and ineligible work
  are rejected.
- PLAN.md's former deferral of automatic work claiming and the Phase 8
  advisory wording are amended for this narrow soft-claim mechanism only;
  hard locking, live collaborative editing, WebSockets, and automatic export
  remain deferred.

## Amendment note (ADR 0147)

[ADR 0147](0147-completed-question-claim-release.md) narrows the lease lifecycle: once every applicable answer for a scored leaf question is graded, that question's claims are released rather than retained until expiry, and renewal returns no claim. The five-minute expiry remains the cleanup mechanism for unfinished work after a workspace closes or crashes.
