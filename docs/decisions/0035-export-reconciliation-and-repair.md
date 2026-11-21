# ADR 0035: Export outcome reconciliation and wrong-student repair

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (export rules) and Phase 9; issue #52 (P09-03); user decisions recorded in the P09-03 PR discussion (corrective re-export for wrong-student repair; Gradely-approved totals authoritative over remote edits).
- Affected phases: 9 (review/export), 10 (release verification).
- Supersedes: None.
- Superseded by: None.

## Context and problem

PLAN.md requires per-student export outcomes, retry of failed items
only, and reconciliation before retrying writes whose provider
outcome is uncertain — local transactions cannot roll back remote
writes. ARCHITECTURE.md's open-decision register left two questions
unresolved: how to repair a wrong-student score already accepted by
the LMS, and how provider timeouts/ambiguous acceptance and remote
concurrent edits are handled. P09-04/05 implement the export job and
cannot proceed without these policies.

## Options considered

- **Uncertain outcomes:** (a) assume exactly-once and retry blindly —
  rejected by PLAN.md ("do not claim exactly-once … or blindly retry
  uncertain Canvas writes"); (b) mark the item `uncertain`, reconcile
  by reading the remote score back from the provider, and only then
  classify it accepted/failed for retry purposes. **Chosen: (b)**.
- **Wrong-student repair:** (a) manual LMS repair with a local
  reconciled marker; (b) corrective re-export — a new explicit
  instructor-approved export at the current grading revision writes
  the corrected totals through the same audited path. **Chosen: (b)**
  per user decision; it reuses the existing approval/invalidation
  machinery instead of inventing a second write channel.
- **Remote concurrent edits:** (a) detect remote drift and block or
  flag `remote_conflict`; (b) treat Gradely-approved totals as
  authoritative and let the next export overwrite remote values.
  **Chosen: (b)** per user decision — simpler, and consistent with
  "Gradely owns the grade until explicitly exported"; the tradeoff
  (manual Canvas-side edits between exports are not preserved) is
  accepted and documented here.

## Decision

1. **Per-student outcomes.** The export job persists one outcome per
   student item: `pending`, `sent`, `accepted`, `failed`,
   `uncertain`, `not_sent`. Only `failed` items are retryable, and
   only after the failure is definite.
2. **Ambiguous acceptance.** A provider timeout, connection reset, or
   5xx after the request may have been sent marks the item
   `uncertain` — never auto-retried. Reconciliation reads the remote
   score back and compares it to the intended total: match →
   `accepted`; definite absence/mismatch → `failed` (retryable);
   still unreadable → remains `uncertain` and blocks completion.
3. **Remote concurrent edits.** No drift detection or conflict
   blocking: the next approved export overwrites whatever the remote
   score currently is. Accepted limitation — Canvas-side manual edits
   made between exports are overwritten without warning.
4. **Wrong-student repair.** An identity correction already
   invalidates review approval and export eligibility (P06-04/P09-02).
   Repairing a score already accepted remotely for the wrong student
   uses a corrective re-export: the instructor re-approves at the
   current revision and explicitly triggers export again; per-student
   outcomes record what was written. There is no automatic rollback
   of accepted remote writes and no separate repair API.

## Rationale

Read-back reconciliation is the only way to distinguish "definitely
not written" from "possibly written" without provider exactly-once
guarantees, and it is implementable against the fake adapter for
tests. Corrective re-export keeps one audited write path and one
instructor consent point; a bespoke repair channel would duplicate
eligibility checks and audit. Gradely-wins matches the product model
(Gradely is authoritative until export) and avoids building conflict
UX for an edge case the plan does not require.

## Consequences and tradeoffs

- The fake LMS adapter must support score read-back for
  reconciliation tests; live Canvas read-back semantics remain a
  release-verification item (PLAN.md Phase 9 gate).
- `uncertain` items block export completion until reconciled —
  instructors get an explicit stuck state rather than silent risk.
- Remote manual edits are overwritten on the next export; this is a
  documented limitation, not a bug.
- Accepted remote writes are never rolled back automatically;
  repair is always a new explicit export.
- Affects P09-04 (export job + outcomes), P09-05 (retry/reconcile
  UI), and the Phase 9 gate evidence in TESTING.md#reviewexport.
