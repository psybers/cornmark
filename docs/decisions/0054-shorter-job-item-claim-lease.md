# ADR 0054: Shorter job-item claim lease for faster worker-loss recovery

- Status: Accepted; references to worker-loss broker redelivery are amended by [0148](0148-job-trigger-broker-acknowledgement.md).
- Source: User report — an answer-grouping run appeared stuck at
  71/72 answers after a Docker Compose restart; investigation showed
  it was only waiting out the 15-minute claim lease recorded in
  [ADR 0017](0017-job-dispatch-and-recovery.md). Amends the lease
  duration choice in ADR 0017; all other ADR 0017 mechanisms are
  unchanged.
- Affected phases: 2 (job infrastructure), all phases with
  worker-executed jobs.
- Supersedes: None (amends ADR 0017's lease duration only).
- Superseded by: None; redelivery assumptions amended by [0148](0148-job-trigger-broker-acknowledgement.md).

## Context and problem

ADR 0017 set `JobItem` claim lease to 15 minutes: a `RUNNING` item
whose `claimed_at` is younger than the lease is presumed owned by a
live worker and skipped by duplicate deliveries; older claims are
treated as worker loss and reclaimed. A heartbeat thread renews the
claim every `CLAIM_RENEW_INTERVAL` (lease/3) while the handler runs,
so the lease bounds dead-worker detection, not handler duration.

Observed in practice: after `docker compose restart`, the in-flight
item's claim stays "fresh" until the lease expires, so the run sits at
N-1/N answers for up to ~15–16 minutes even though the redelivery
chain and beat sweeper are healthy. For a single-developer reference
deployment restarted routinely, that reads as a hung run.

## Options considered

- **Keep 15 minutes.** Maximally conservative against reclaiming a
  live worker's item, but recovery from an ordinary restart takes a
  quarter-hour — the reported symptom.
- **Shorten the lease (chosen: 4 minutes).** Dead-worker detection
  drops to ~4 minutes plus up to one 60s reschedule interval. The
  heartbeat still renews at lease/3 (~80s), giving ~3 missed renewals
  of margin before a live claim can expire.
- **Worker-liveness tracking** (e.g. per-worker heartbeat rows to
  distinguish dead claims instantly). Rejected as disproportionate:
  it adds a new failure domain for a delay that is already bounded
  and rare.

## Decision

`ITEM_CLAIM_LEASE` is 4 minutes (`CLAIM_RENEW_INTERVAL` stays
lease/3 ≈ 80s). Duplicate-delivery skipping, stale-claim reclaim,
`reject_on_worker_lost` redelivery, the 60s in-flight retry, and the
30s beat sweep are unchanged; only the staleness bound moved.

A related correctness fix landed with this change: `_run_job_body`'s
final non-terminal check and job completion now run atomically under
the job row lock (`select_for_update`), the same lock every
`enqueue_*` item-adding path already takes. Previously a pending item
committed between the check and `_finish` could be orphaned on a
`succeeded` job — a permanent stuck run.

## Rationale

Handlers are contractually idempotent (at-least-once delivery;
domain persists guard exactly-once, e.g. grouping's
`processed_answers` increments only on first recognition creation
under the run row lock). A premature reclaim therefore risks duplicate
CPU work, never double-counted outcomes — the lease's only real cost
is wasted work, so a shorter bound is cheap insurance. The heartbeat
makes legitimate long-running handlers (PDF/OCR) safe regardless of
handler duration.

## Consequences and tradeoffs

- Worker-loss/restart recovery for stuck items drops from ~15–16
  minutes to ~4–5 minutes.
- A live worker whose heartbeat is delayed beyond ~4 minutes (e.g.
  severe DB stall) could see its item reclaimed and executed twice;
  handlers must remain idempotent — they already are by contract.
- Heartbeat DB writes per running item rise slightly (every ~80s vs
  ~5min); negligible.
- The atomic finish removes a narrow orphaned-pending-item race for
  all job kinds; verified by
  `test_finish_serializes_against_concurrent_item_enqueue`.
- ADR 0017's "15-minute lease" wording is historical; this record is
  the current value.

## Amendment: recovery path

[ADR 0148](0148-job-trigger-broker-acknowledgement.md) later changed
job-wrapper broker acknowledgement, so the references above to
`reject_on_worker_lost` redelivery describe the pre-0148 design. The
four-minute lease and heartbeat duration decision remains current; under
ADR 0148 the lease and expanded sweeper are the primary worker-loss
recovery mechanism rather than a complement to broker redelivery.
