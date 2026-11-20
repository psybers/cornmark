# ADR 0033: Audited identity correction after grading begins (P06-04)

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (identity correction, review/export invalidation) and Phase 6/9; issue #39 (P06-04); interactive implementation decisions recorded in this PR's discussion (score-transfer mechanism, collision scope, reassignment blocking, invalidation contract).
- Affected phases: 6 (grading engine), 7 (grading UI), 9 (review/export).
- Supersedes: None.
- Superseded by: None.

## Context and problem

PLAN.md §3 requires that after grading starts, ordinary packet
reassignment be blocked and identity changes go through a dedicated
instructor flow with an impact preview, preserved history, explicit
confirmation, and atomic review/export invalidation — "scores follow
the corrected packet," conflicting student work is blocked until
resolved, and provenance is preserved. P03-04's `confirm_packet`
already supported pre-grading overrides but had no grading-awareness,
no impact preview, and no result transfer: a reassignment would leave
`GradingResult` rows on the superseded version while the new version
started empty.

## Options considered

- **Score transfer:** (a) re-point `GradingResult.version` at the new
  version; (b) copy results onto the new version and keep the
  superseded version's rows as frozen history. Moving loses the
  per-version history boundary and makes the audit trail ambiguous
  about which attempt was graded; copying preserves both sides.
  **Chosen: (b)** — each result is duplicated with its inputs, status,
  computed score, selected items, grader metadata, and revision, plus
  a `GradingResultEntry` snapshot; the superseded version keeps its
  rows untouched.
- **Collision scope:** (a) reject only when the target already has a
  confirmed packet; (b) additionally reject when the target's active
  version carries any grading results unless the request explicitly
  acknowledges the overwrite. PLAN.md says conflicting active student
  submissions block "until explicitly resolved." **Chosen: (b)** —
  `acknowledge_target_work=true` is the recorded resolution; the
  target's prior version is left non-superseded but non-active.
- **Ordinary reassignment:** block enrollment *changes* in
  `confirm_packet` once `grading_started_at` is set; same-student
  re-confirm stays idempotent and exclude is unchanged (it removes
  work rather than reassigning identity). **Chosen: enrollment changes
  only.**
- **Invalidation contract:** (a) a correction-only marker; (b) a
  monotonic `Assignment.grading_revision` bumped by every
  grading-relevant mutation. PLAN.md's review model binds
  acknowledgment to "the current results revision" and invalidates on
  "any later score/attempt change." **Chosen: (b)** — the counter
  ships now so Phase 9 consumes a real contract.

## Decision

- `Assignment.grading_revision` (migration 0010) increments on every
  mutation that changes the active results set — result saves, attempt
  acknowledgment, submission exclusion/reinstatement, packet
  confirm/exclude match changes, and identity corrections — all inside
  the same transaction as the mutation under the assignment row lock.
  Phase 9 review acknowledgment binds to this value; idempotent
  no-op mutations do not bump.
- `confirm_packet` locks the assignment row before the packet and
  rejects enrollment changes with 409 once `grading_started_at` is
  set, pointing callers at the correction flow.
- `GET .../exam-packets/{id}/identity-correction/?enrollment_id=`
  returns a read-only impact preview: from/to identities, results that
  would transfer (counts + graded score total), target collision state
  (confirmed-packet clash, excluded submission, active result count /
  acknowledgement requirement), and blockers.
- `POST` on the same path applies the correction: requires
  `enrollment_id`, `expected_match_version` (CAS on `match_version`),
  and optional `acknowledge_target_work`. Under the assignment row
  lock it validates confirmed status, target eligibility, the
  confirmed-packet collision, excluded-target rejection, and the
  acknowledged-work rule; then supersedes the packet's versions on the
  source submission, creates the new version/file on the target,
  copies results + items + audit entries, appends an
  `identity_correction` `match_history` record (actor, previous
  enrollment, transferred count), and bumps `grading_revision` — all
  atomically.
- Lock order is assignment → packet → versions/submissions everywhere.
  Acknowledgment/exclusion now take the assignment row (the
  `grading_revision` update) *before* the submission lock, preserving
  that order; a PostgreSQL race test proves correction vs. grading
  save serializes with no lost or misplaced results.

## Rationale

Copying rather than moving keeps the superseded attempt's graded
history intact and auditable while the corrected attempt starts with
identical scores — matching "scores follow the corrected packet" and
"preserve history" simultaneously. Requiring the acknowledgement flag
makes the overwrite of a student's existing graded work an explicit,
recorded instructor decision rather than a side effect. The monotonic
revision gives Phase 9 a single value to bind review state to without
inventing a second invalidation mechanism later.

## Consequences

- After the first grading save, `confirm` can no longer move a packet;
  all identity changes are audited corrections with preview +
  confirmation.
- A corrected packet's results appear on the target student's active
  version immediately (no second acknowledgment step); the target's
  prior active version keeps its results as non-active history.
- Corrections to a target with a confirmed packet, an excluded
  submission, or unacknowledged graded work are rejected with 409 and
  structured detail.
- Phase 9 must treat any `grading_revision` change as review/export
  invalidation; the counter also bumps on ordinary saves, so review
  acknowledgment is meaningful only against a stable revision.
- Live browser evidence remains Phase 7+ scope; no UI ships here.

## Affected gates

Phase 6 gate (P06-GATE): adds the post-grading correction path,
collision rejection, and concurrent grading/correction proof. Phase 9
gate consumes `grading_revision` for review acknowledgment and export
eligibility rechecks.
