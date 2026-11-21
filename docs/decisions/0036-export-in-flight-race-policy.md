# ADR 0036: Export in-flight race policy

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 ("recheck before each remote write and block remaining writes if a new batch or identity correction invalidates eligibility") and Phase 9; issue #52 (P09-03); ARCHITECTURE.md open-decision row "Export races".
- Affected phases: 9 (review/export).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Pre-write checks alone cannot guarantee remote consistency: while an
export request is in flight, grading results, attempt state, identity
matches, or the LMS destination can change. ARCHITECTURE.md requires
rechecking authorization, revisions, and assignment-wide match
completion before each remote write and blocking remaining writes on
invalidation, but left the in-flight policy undecided. P09-04
implements the export job and needs a concrete rule.

## Options considered

- **Single pre-flight check:** verify once, then write all items —
  rejected; a mutation midway would let later items write stale
  totals.
- **Per-item recheck, stop-on-invalidation:** before every remote
  write, reload current state and verify the job's bound revision,
  approval, destination, and the item's snapshot total still match;
  on any mismatch, stop and mark remaining items `not_sent`.
  **Chosen** — it is the strongest policy implementable without
  provider-side transactions, and matches PLAN.md's wording directly.
- **Per-item write with remote revision tokens:** rejected — Canvas
  grade passback has no compare-and-swap primitive to lean on, so a
  token would add complexity without real protection.

## Decision

1. The export job writes per-student items sequentially (bounded
   worker concurrency; no parallel remote writes for one export).
2. Before **each** remote write the worker re-verifies, from fresh
   database state: the requesting instructor is still authorized, the
   export's bound `grading_revision`/approval/destination still match
   current state, assignment-wide blockers are still empty, and the
   item's total still equals the approved snapshot total.
3. Any failed check stops the export: remaining items are marked
   `not_sent`, already-`accepted` items keep their recorded outcomes,
   and the job reports partial completion. There is no rollback of
   accepted writes (impossible locally) and no silent continuation.
4. A single in-flight write cannot be recalled: if local state changes
   while that one request is outstanding, the write stands as
   `accepted` (or `uncertain` per ADR 0035) and the divergence is
   corrected by the next approved export — never by rewriting history.

## Rationale

Sequential per-item writes keep the reconciliation surface small
(each item's outcome is independent) and make "block remaining writes"
implementable as a simple stop condition. Re-reading state per item —
rather than trusting the job payload — is required because workers
must load current database state anyway (ARCHITECTURE.md job
lifecycle). Accepting that one in-flight write may land stale is the
honest bound of what pre-write checks can guarantee; the next export
repairs it through the normal approval path.

## Consequences and tradeoffs

- Workers must treat the export payload as a snapshot hint and
  re-derive eligibility per item; tests must cover mid-export
  invalidation (P09-05).
- Large rosters export serially per assignment — acceptable for
  Phase 9 scope; concurrency can be revisited if measurements demand
  it (Phase 10 workload gate).
- A remote write accepted against a just-invalidated revision is a
  known, bounded divergence repaired by re-export, not prevented.
- Affects P09-04 (job/item model), P09-05 (invalidation + retry UI),
  and Phase 9 gate evidence.
