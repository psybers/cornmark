# ADR 0147: Acknowledge job broker triggers on receipt

- Status: Accepted.
- Source: Production report of an answer-grouping run making no progress
  behind a saturated heavy queue; investigation found RabbitMQ closing
  the heavy worker channel with a 1,800,000 ms delivery-acknowledgement
  timeout while a long multi-item page-warming job was otherwise healthy.
  Amends the broker acknowledgement and worker-loss recovery portions of
  [ADR 0017](0017-job-dispatch-and-recovery.md) and the assumptions
  recorded in [ADR 0054](0054-shorter-job-item-claim-lease.md).
- Affected phases: 2+ (all PostgreSQL-backed application jobs), 3+
  (heavy PDF/OCR/page-rendering jobs), 5+ (runner jobs).
- Supersedes: None (amends ADR 0017's wrapper acknowledgement mechanism;
  ADR 0017 otherwise remains in force).
- Superseded by: None.

## Context and problem

CornMark represents background work as durable PostgreSQL rows: one
`Job`, many bounded `JobItem`s, per-item claims, heartbeat renewal,
attempt counts, cancellation state, and final outcomes. RabbitMQ receives
only an ID-only trigger such as `jobs.run_job_heavy(job_id)`; it has no
knowledge of individual job items.

ADR 0017 configured those wrapper tasks with `acks_late=True` and
`reject_on_worker_lost=True`. Consequently RabbitMQ held one
unacknowledged delivery open for the entire job. Individual items could
heartbeat for hours in PostgreSQL and remain healthy, but the broker
still measured the whole job as one delivery. RabbitMQ's consumer
acknowledgement timeout therefore imposed an unintended finite bound on
the total duration of every multi-item job. When a long heavy job crossed
that bound, RabbitMQ closed the consumer channel; the worker process or
container could still appear alive while the queue had no consumers, so
later jobs accumulated without progress.

This failure mode is structural, not specific to one job kind. Raising
the timeout would only move the limit: scan volume, page count, OCR cost,
or grouping cost can always make a legitimate job exceed any finite
whole-job timeout.

## Options considered

- **Keep whole-job late acknowledgement.** Rejected: it conflicts with
  the existing item-heartbeat design and reintroduces a hidden maximum
  job duration at broker level.
- **Raise RabbitMQ's consumer acknowledgement timeout.** Rejected as a
  sole fix: it treats the incident as a capacity-tuning issue even though
  jobs have no principled maximum total duration. A larger timeout would
  still eventually kill a sufficiently long heavy job.
- **Publish one broker message per `JobItem`.** Rejected for this fix:
  it is a much larger scheduling redesign. It would need new ordering,
  completion-detection, cancellation, grouping-serialization,
  deduplication, and queue-backlog behavior. The existing database job
  framework already implements those controls at job/item granularity.
- **Acknowledge job-wrapper broker messages on receipt and use
  PostgreSQL-backed recovery (chosen).** The broker message is only a
  trigger. Durable rows, item leases, idempotent handlers, in-job retry,
  and the beat sweeper provide the application-level recovery semantics.

## Decision

`jobs.run_job`, `jobs.run_job_heavy`, and `jobs.run_job_runner` are
explicitly configured with `acks_late=False` and
`reject_on_worker_lost=False`. Once RabbitMQ delivers a job trigger to a
worker, that broker delivery is acknowledged; it is not held open while
the job's items execute. The global late-ack defaults remain appropriate
for non-job Celery tasks unless those tasks make a separate documented
choice.

This acknowledgement contract requires an asynchronous Celery execution
pool. The reference workers use Celery's default prefork pool; the
real-broker tests use a one-concurrency threads pool. Do not run job
workers with `--pool=solo`: solo executes the task on the consumer event
loop, so even an early-ack acknowledgement cannot be flushed until the
blocking task returns. “Receipt” here means Celery pool acceptance before
job code runs, not the literal socket frame; a crash in the narrow
pre-acknowledgement window can still produce a harmless broker duplicate.

Durability and recovery for application jobs are owned by PostgreSQL:

- `dispatch_pending` plus the beat sweeper still recover commit/publish
  failures and lost initial publication.
- Item claims, heartbeat renewal, terminal-item skips, attempt counts,
  cancellation checks, and the atomic finalization lock remain the
  authoritative execution model.
- `self.retry` inside `run_job` remains in-job scheduling for unfinished
  work with a countdown; it is not broker redelivery of the original
  trigger.
- `sweep_dispatch` also republishes a running job when no running item
  has a fresh heartbeat for longer than the item claim lease. Pending
  rows alone are not evidence of live execution.
- The sweeper additionally covers interrupted finalization and related
  no-open-claim states: when a running job has no running item and its
  newest item update/start/creation is older than the lease, it is
  republished so a worker can resume unfinished items or finalize the
  already-terminal items. This closes the narrow crash window after the
  final item completes but before the parent job reaches a terminal
  state, including degenerate zero-item jobs.

Application delivery remains at-least-once through duplicated or
republished triggers; handlers must remain idempotent per item.
Exactly-once execution is still not claimed.

## Rationale

This aligns the broker contract with the architecture already chosen in
ADR 0017: RabbitMQ notifies a worker that durable work exists, while
PostgreSQL records and recovers the work. Item heartbeats already permit
arbitrarily long handlers; early acknowledgement removes the accidental
whole-job time limit without weakening item-level recovery semantics.
The sweeper hardening is required because broker worker-loss redelivery
is no longer available as a fallback for crashes before dispatch starts,
between items, or during finalization.

## Consequences and tradeoffs

- A long job can no longer exhaust RabbitMQ's delivery-acknowledgement
  timeout merely because all of its items take longer than the timeout in
  aggregate.
- Worker-loss recovery is no longer immediate broker redelivery. A crash
  during an item is detected through the claim heartbeat/lease and the
  next in-job retry or sweep; the existing lease bound (four minutes,
  per ADR 0054) plus sweep/scheduling latency applies. This delay was
  already the designed stale-claim recovery path.
- Broker redelivery can no longer rescue a job whose worker dies before
  it writes any heartbeat. The expanded sweeper cases therefore become
  load-bearing and are covered by unit and real-broker integration tests.
- Liveness is inferred only from fresh `RUNNING` item heartbeats.
  Terminal and pending item timestamps may describe completed or queued
  work, but they do not prove that a worker is still executing.
- Duplicate execution remains possible in edge cases (for example a
  heartbeat stall followed by a sweeper republication). Existing row
  locks, fresh-claim skipping, terminal-item skipping, and handler
  idempotency remain mandatory defenses.
- Non-job tasks — including password-reset delivery and notification
  outbox delivery — continue under their own task/global acknowledgement
  policies; this ADR does not change their delivery fencing.
- Operations documentation must not describe worker-loss redelivery as
  the primary recovery path for job wrappers, and job workers must not be
  run under the solo pool. Recovery verification uses real RabbitMQ/
  Celery worker tests that kill workers, expire claims, invoke the
  sweeper, and confirm exactly-once persisted effects.
