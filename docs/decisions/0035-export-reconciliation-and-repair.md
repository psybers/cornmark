# ADR 0035: Export outcome reconciliation and wrong-student repair

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (export rules) and Phase 9; issue #52 (P09-03); user decisions recorded in the P09-03 PR discussion (corrective re-export for wrong-student repair; CornMark-approved totals authoritative over remote edits).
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
  flag `remote_conflict`; (b) treat CornMark-approved totals as
  authoritative and let the next export overwrite remote values.
  **Chosen: (b)** per user decision — simpler, and consistent with
  "CornMark owns the grade until explicitly exported"; the tradeoff
  (manual Canvas-side edits between exports are not preserved) is
  accepted and documented here.

## Decision

1. **Per-student outcomes.** The export job persists one outcome per
   student item: `pending`, `sent`, `accepted`, `failed`,
   `uncertain`, `not_sent`, `stale_target`. Only `failed` items are
   retryable, and only after the failure is definite.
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
   The stale-target case needs an explicit rule, because a
   corrective re-export only writes *currently eligible* totals and
   PLAN.md prohibits silently zeroing missing work:
   - Export outcomes must persist the Canvas target identity
     (user + grade item) alongside each `accepted` write, so a
     later export can detect that a previously written target is no
     longer bound to an eligible submission.
   - A previously `accepted` target that is **still eligible** is
     repaired automatically: the corrective export writes that
     student's current approved total over the stale value
     (CornMark-wins, decision 3).
   - A previously `accepted` target that is **no longer eligible**
     (identity reassigned away, submission excluded, roster removal)
     is never silently zeroed — and "retract" never means writing a
     literal 0. A posted 0 is a real score, not a retraction: it
     would mark missing/excluded work as scored zero, violating
     PLAN.md's prohibition on zeroing missing work and conflicting
     with P09-04's eligibility rules. Instead the export marks the
     item `stale_target` in its outcomes and surfaces it to the
     instructor, who must explicitly choose per item:
     - **retract** — remove the CornMark-posted grade through a
       provider grade-clear capability, restoring "no
       CornMark-posted grade" (the correct remote state for a target
       with no eligible submission). This is an audited repair
       outcome through the same passback path. Retract is only
       offered when the provider adapter reports grade-clear
       support; where it does not, the item resolves via **leave**.
     - **leave** — keep the remote value; instructor fixes Canvas
       manually.
     Unresolved `stale_target` items block the export from
     reporting complete, exactly like `uncertain` items.
   - Retract/leave decisions are ordinary audited per-student
     outcomes — they appear in export history like any other write,
     require the same instructor authorization, and are never
     implied by approval alone.

## Rationale

Read-back reconciliation is the only way to distinguish "definitely
not written" from "possibly written" without provider exactly-once
guarantees, and it is implementable against the fake adapter for
tests. Corrective re-export keeps one audited write path and one
instructor consent point; a bespoke repair channel would duplicate
eligibility checks and audit. CornMark-wins matches the product model
(CornMark is authoritative until export) and avoids building conflict
UX for an edge case the plan does not require.

## Consequences and tradeoffs

- The fake LMS adapter must support score read-back for
  reconciliation tests and grade-clear for retract tests; the
  `LMSAdapter` protocol currently exposes only `update_grade`, so
  P09-04 must add a clear-grade capability (Canvas: remove the
  posted grade/override via the submissions API; capability-gated
  per provider). Live Canvas clear semantics remain a
  release-verification item (PLAN.md Phase 9 gate).
- `uncertain` and unresolved `stale_target` items block export
  completion until reconciled/decided — instructors get an explicit
  stuck state rather than silent risk or silent zeroing.
- Remote manual edits are overwritten on the next export; this is a
  documented limitation, not a bug.
- Accepted remote writes are never rolled back automatically;
  repair is always a new explicit export.
- Affects P09-04 (export job + outcomes), P09-05 (retry/reconcile
  UI), and the Phase 9 gate evidence in TESTING.md#reviewexport.
