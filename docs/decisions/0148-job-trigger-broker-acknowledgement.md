# ADR 0148: Acknowledge job broker triggers on receipt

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

Simply changing the wrappers to Celery's ordinary `acks_late=False` is
not sufficient. Celery normally applies that acknowledgement only when
the execution pool accepts the request. With prefetch 1 and concurrency
1, RabbitMQ can deliver a second trigger while the first job occupies the
pool. That follower is decoded and reserved by the consumer but may wait
inside Celery, still unacknowledged, behind a multi-hour job. It would
still hit RabbitMQ's delivery-acknowledgement timeout. Celery countdown
retries add the same concern for messages waiting in the worker's ETA
timer.

The failure mode is structural, not specific to one job kind. Raising
the timeout would only move the limit: scan volume, page count, OCR cost,
or grouping cost can always make a legitimate job exceed any finite
whole-job timeout.

Early acknowledgement introduces a deployment coupling that must be
handled explicitly. Once a job trigger is acknowledged, RabbitMQ prefetch
no longer counts it, so the broker may deliver later messages into the
same busy worker. If ordinary late-acked tasks share that worker's pool,
one can sit reserved but unacknowledged behind a multi-hour job and close
the channel through the same acknowledgement timeout. Moving the trigger
to a differently named queue is insufficient when the same worker process
consumes both queues: isolation must be at worker-process/pool scope.

## Options considered

- **Keep whole-job late acknowledgement.** Rejected: it conflicts with
  the existing item-heartbeat design and reintroduces a hidden maximum
  job duration at broker level.
- **Raise RabbitMQ's consumer acknowledgement timeout.** Rejected as a
  sole fix: it treats the incident as a capacity-tuning issue even though
  jobs have no principled maximum total duration. A larger timeout would
  still eventually kill a sufficiently long heavy job.
- **Use ordinary `acks_late=False` alone.** Rejected as incomplete:
  acknowledgement at pool acceptance does not cover a trigger reserved
  behind an occupied worker or waiting in Celery's ETA timer.
- **Publish one broker message per `JobItem`.** Rejected for this fix:
  it is a much larger scheduling redesign. It would need new ordering,
  completion-detection, cancellation, grouping-serialization,
  deduplication, and queue-backlog behavior. The existing database job
  framework already implements those controls at job/item granularity.
- **Keep job wrappers and ordinary tasks on shared workers.** Rejected:
  an acknowledged multi-hour job can cause a later late-acked ordinary
  delivery in the same pool to wait past the broker acknowledgement
  timeout even when that ordinary task is itself short.
- **Acknowledge job-wrapper broker messages when Celery constructs their
  consumer request, and use PostgreSQL-backed recovery (chosen).** The
  broker message is only a trigger. Durable rows, item leases,
  idempotent handlers, in-job retry scheduling, and the beat sweeper
  provide the application-level recovery semantics.

## Decision

`jobs.run_job`, `jobs.run_job_heavy`, and `jobs.run_job_runner` use a
custom Celery request type, `AcknowledgeOnReceiptRequest`, together with
`acks_late=False` and `reject_on_worker_lost=False`. The request type
schedules broker acknowledgement immediately after Celery has decoded
and validated the message into a request. This is before ETA scheduling,
pool queuing, pool acceptance, or job execution. As a result:

- a trigger executing a multi-hour job is not held unacknowledged;
- a trigger reserved behind an occupied worker is not held
  unacknowledged while it waits in Celery;
- a countdown retry trigger waiting in Celery's ETA timer is likewise
  acknowledged on receipt;
- if the process or connection dies before the asynchronous
  acknowledgement flushes, RabbitMQ can still redeliver a harmless
  duplicate.

`Request.acknowledge` is idempotent, so the normal `acks_late=False`
acknowledgement at pool acceptance becomes a no-op after the custom
request has run. The global late-ack defaults remain appropriate for
non-job Celery tasks unless those tasks make a separate documented
choice.

This acknowledgement contract requires an asynchronous Celery execution
pool. The reference workers use Celery's default prefork pool; the
real-broker tests use a one-concurrency threads pool. Do not run job
workers with `--pool=solo`: solo executes the task on the consumer event
loop, so even an early scheduled acknowledgement cannot be flushed until
the blocking task returns.

The reference deployment also isolates job-trigger pools from ordinary
late-acked work. `sync`, `heavy`, and `runner` are job-only queues
consumed respectively by `job-worker`, `heavy-worker`, and
`runner-worker`; the existing `worker` consumes only ordinary `celery`
queue tasks, while standalone page-text extraction moves from `heavy` to
its own `extract` queue/worker. This preserves bounded late-ack semantics
for password resets, notifications, beat sweeps, and page-text extraction:
they cannot be reserved inside a process behind an acknowledged
multi-hour job trigger. Local all-in-one test workers may intentionally
consume several queues for convenience, but production-like deployments
must preserve this process-level separation.

Durability and recovery for application jobs are owned by PostgreSQL:

- `dispatch_pending` plus the beat sweeper still recover commit/publish
  failures and lost initial publication.
- Item claims, heartbeat renewal, terminal-item skips, attempt counts,
  cancellation checks, and the atomic finalization lock remain the
  authoritative execution model.
- `self.retry` inside `run_job` remains in-job scheduling for unfinished
  work with a countdown. Because the custom request acknowledgement runs
  before Celery's ETA branch, these retry triggers do not recreate the
  broker timeout. If a worker dies before the ETA fires, the already
  acknowledged retry is lost and the sweeper/lease path is authoritative.
- `sweep_dispatch` republishes a running job when any running item has
  not heartbeated for longer than the item claim lease, even if a sibling
  item is still fresh. Duplicate deliveries may process disjoint items
  concurrently, so one live sibling must not mask an abandoned claim.
  Pending rows alone are not evidence of live execution either.
- In the no-open-claim case, the sweeper uses job start/creation and
  worker-generated non-pending item updates as liveness evidence. It
  deliberately ignores pending item creation/update timestamps: appending
  work to a job does not prove that a worker is alive and must not mask
  worker loss indefinitely.
- The sweeper covers interrupted finalization and related no-open-claim
  states: when a running job has no running item and its newest accepted
  liveness evidence is older than the lease, it is republished so a
  worker can resume unfinished items or finalize the already-terminal
  items. This closes the narrow crash window after the final item
  completes but before the parent job reaches a terminal state, including
  degenerate zero-item jobs.
- Finalization recomputes `completed_items` under the job row lock before
  writing the terminal job state. Item terminal status and progress are
  updated separately during normal execution; because interrupted
  finalization is now a supported recovery path, a recovered delivery
  must not preserve a stale progress count merely because it skips the
  already-terminal final item.
- Successful sweeper republications set `Job.recovery_published_at` and
  are throttled to the item-lease cadence. This bounds the rate at which
  repeated sweeps can accumulate duplicate triggers while an earlier
  trigger may still be queued or while a broker/worker outage persists.
  Publication failures are not stamped, so they are retried on the next
  sweep and cannot themselves create broker backlog.

Application delivery remains at-least-once through duplicated or
republished triggers; handlers must remain idempotent per item.
Exactly-once execution is still not claimed.

## Rationale

This aligns the broker contract with the architecture already chosen in
ADR 0017: RabbitMQ notifies a worker that durable work exists, while
PostgreSQL records and recovers the work. Item heartbeats already permit
arbitrarily long handlers; acknowledgement at consumer-request creation
removes the accidental whole-job and queued-follower time limits without
weakening item-level recovery semantics. The sweeper hardening is
required because broker worker-loss redelivery is no longer available as
a fallback for crashes before dispatch starts, between items, or during
finalization.

## Consequences and tradeoffs

- A long job can no longer exhaust RabbitMQ's delivery-acknowledgement
  timeout merely because all of its items take longer than the timeout in
  aggregate, and a queued follower trigger is not treated as an
  unacknowledged multi-hour delivery either.
- RabbitMQ prefetch counts unacknowledged deliveries. Because job
  triggers are acknowledged before pool queuing, `prefetch_multiplier=1`
  no longer prevents a busy worker from pulling additional acknowledged
  ID-only triggers into its in-memory consumer backlog. Those original
  deliveries are captive to that worker: they cannot be load-balanced to
  an idle worker and are not broker-requeued if the worker crashes. This
  is accepted because trigger messages contain only small record IDs,
  PostgreSQL remains authoritative, sweeper republication gives other
  workers an opportunity to perform the durable job, and row guards make
  the later captive delivery harmless. The cost is weaker broker-side
  load distribution plus bounded duplicate sweeper traffic; if future
  job volume makes the in-memory backlog material, the design should be
  revisited with explicit consumer flow control or per-item scheduling.
- Worker-loss recovery is no longer immediate broker redelivery. A crash
  during an item is detected through the claim heartbeat/lease and the
  next in-job retry or sweep; the existing lease bound (four minutes,
  per ADR 0054) plus sweep/scheduling latency applies. This delay was
  already the designed stale-claim recovery path.
- Broker redelivery can no longer rescue a job whose worker dies after
  acknowledgement but before it writes any heartbeat, nor an ETA retry
  whose worker dies before the timer fires. The expanded sweeper cases
  therefore become load-bearing and are covered by unit and real-broker
  integration tests.
- Sweeper recovery is intentionally not instantaneous. The per-job
  republication cooldown bounds duplicate-trigger amplification at the
  cost of up to one additional recovery cadence when a republished
  trigger is itself lost before execution.
- Duplicate execution remains possible in edge cases (for example a
  heartbeat stall followed by a sweeper republication). Existing row
  locks, fresh-claim skipping, terminal-item skipping, and handler
  idempotency remain mandatory defenses.
- Non-job tasks — including password-reset delivery, notification outbox
  delivery, beat sweeps, and page-text extraction — continue under their
  own task/global acknowledgement policies and keep broker redelivery.
  The required deployment cost is additional worker containers/processes:
  job-only `sync`/`heavy`/`runner` consumers must remain separate from
  ordinary `celery` and `extract` consumers. Operators must not “optimize”
  the reference deployment by merging those workers; doing so recreates
  the mixed-pool acknowledgement-timeout exposure.
- Operations documentation must not describe worker-loss redelivery as
  the primary recovery path for job wrappers, and job workers must not be
  run under the solo pool. Recovery verification uses real RabbitMQ/
  Celery worker tests that kill workers, expire claims, invoke the
  sweeper, and confirm exactly-once persisted effects. The real-broker
  regression suite also verifies that a follower trigger reserved behind
  an occupied one-concurrency worker is not broker-redelivered after a
  worker kill.
