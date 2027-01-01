# ADR 0149: Bounded intra-job parallelism for answer grouping

- Status: Accepted.
- Source: Production answer-grouping timing investigation and the
  concurrency/recovery requirements in [PLAN.md](../../PLAN.md) §3 and
  Phase 12; builds on [ADR 0017](0017-job-dispatch-and-recovery.md),
  [ADR 0054](0054-shorter-job-item-claim-lease.md), and
  [ADR 0148](0148-job-trigger-broker-acknowledgement.md).
- Affected phases: 2 (job execution framework), 12+ (answer grouping).
- Supersedes: None.
- Superseded by: None.

## Context and problem

An answer-grouping run creates one durable `JobItem` per answer. Before
this decision, one accepted job delivery processed those items serially,
even when the answers were independent. The reference deployment also
runs the job-only heavy worker at Celery concurrency 1 so CPU-bound PDF
and OCR work cannot starve routine work. As a result, adding more heavy
worker capacity did not parallelize the items belonging to one run.

A production mark-region grouping run with 49 answers completed one item
about every 4.6 seconds (about 219 seconds of item-completion span).
That run did not perform handwriting recognition inference: its engine
was the multiple-choice mark-region pipeline. The cost is therefore not
just OCR model inference. Each item renders the student packet page,
re-renders the blank template page, estimates scan alignment, computes
student-ink enhancement, extracts the answer crop, assesses blankness,
and measures the configured option mark regions. These stages run in
fresh resource-limited render/OCR/mark subprocesses.

Crops are not pre-generated for a new run. Crop object keys are
deterministic once a crop exists, but `_evaluate_answer` performs the
scan-specific extraction and ink pipeline as part of the answer item.
A small synthetic letter-page measurement on a development host produced
the same order of cost: roughly 4.3 s for aligned ink crop extraction,
0.4 s for crop assessment, and 0.6 s for mark measurement. Most of the
extraction cost was per-student alignment and ink-mask computation, not
the repeated blank-template render (itself only hundredths of seconds),
so caching the rendered template alone would not solve the bottleneck.

PLAN.md requires bounded concurrency, idempotent bounded work units,
resource limits, cancellation between items, progress, and recovery.
ADR 0148 deliberately keeps RabbitMQ messages as ID-only job triggers and
makes PostgreSQL rows/claims/sweeping authoritative. Any speedup must
preserve those semantics rather than treating wall-clock latency as a
reason to weaken recovery or duplicate guards.

## Options considered

- **Assume answer crops are pre-generated.** Rejected as incorrect for
  new runs: the scan-specific crop, alignment, and ink variants are
  computed during item execution. Their deterministic storage keys help
  retention/lookup but do not make the first analysis cheap.
- **Cache only the rendered blank-template page.** Rejected as the main
  fix. It is a valid small optimization, but measurement showed template
  rendering is a minor part of item cost; scan alignment and ink
  enhancement dominate.
- **Raise the heavy worker's Celery concurrency.** Rejected as
  insufficient for one run: the broker delivers one job trigger, and the
  existing delivery loop owns the whole item sequence. Extra worker
  processes can execute other job triggers, but one trigger still walks
  its items serially. Relying on accidental sweeper/duplicate triggers to
  fill those processes would be uncontrolled and inconsistent with the
  captive-trigger tradeoffs recorded in ADR 0148.
- **Publish one broker message per `JobItem`.** Rejected for this
  change. It could be a sound future scheduling design, but it requires
  a much larger redesign of completion detection, cancellation, queue
  backlog, ordering, deduplication, and recovery. ADR 0148 already
  rejected that redesign for the broker acknowledgement fix.
- **Batch several answers into one render/OCR subprocess or optimize the
  alignment/ink algorithms.** Deferred, not rejected. These attacks CPU
  cost per answer rather than scheduling latency and need separate
  correctness and resource-bound analysis. They can be combined with
  this decision later.
- **Execute independent items concurrently inside the single durable job
  delivery, with a bounded per-kind opt-in (chosen).** PostgreSQL item
  claims and heartbeats remain authoritative; a small thread pool in the
  job worker only decides how many already-independent items are in
  flight at once.

## Decision

The job-kind registry gains an explicit `item_parallelism` option. The
default remains 1, preserving serial in-order execution for kinds whose
items are order-dependent or whose external writes must stay serialized.
A kind may opt in only when its items are independent and its handlers
are safe under concurrent execution as well as duplicate delivery.

The runner clamps every registration to a hard maximum of 8 concurrent
items. For opted-in kinds, one job delivery uses a bounded
`ThreadPoolExecutor` inside the worker process. The delivery still:

- claims each item through the existing PostgreSQL row lease;
- renews each item lease with its existing heartbeat thread;
- records per-item success, failure, or abort exactly as before;
- rechecks job cancellation and requester authorization before starting
  each additional item;
- lets already-started units finish cooperatively, then starts no more
  units after cancellation/revocation;
- derives terminal job status from persisted item states under the same
  finalization lock; and
- keeps broker messages as ID-only triggers acknowledged on receipt per
  ADR 0148.

Items are considered for claiming in position order, but an opted-in
kind must not depend on completion order or on one item finishing before
another starts. The visible completed counter counts terminal items and
is updated monotonically so concurrent completions cannot regress it.

Answer grouping opts in. Answers in one run are independent: each writes
a recognition row keyed by `(run, submission_version)`, and grouping's
existing run-row lock already serializes the exactly-once accounting and
machine-group recomputation against concurrent completions. The default
is `CORNMARK_GROUPING_ITEM_PARALLELISM=4`, operator-configurable down for
smaller hosts and clamped by the registry hard maximum. Every concurrent
item still invokes the same per-operation resource-limited sandbox
subprocesses; no sandbox memory/time bound is relaxed.

## Rationale

The dominant measured cost is CPU-bound per-student image analysis on a
host with many otherwise idle cores. Parallelizing independent answers
therefore reduces run wall-clock time close to the chosen bounded factor
until another bottleneck appears, without changing recognition,
comparison, grouping, permissions, or persisted outcome semantics.

Keeping the concurrency inside the durable job delivery is much smaller
and safer than per-item broker scheduling. It reuses the proven lease,
heartbeat, cancellation, redelivery, sweeper, idempotency, and
finalization machinery. A kind-specific opt-in avoids weakening the
ordering guarantees relied on by LMS sync/export and other job kinds.
The hard cap and environment default satisfy PLAN.md's bounded
concurrency requirement while letting operators align resource use with
their host.

## Consequences and tradeoffs

- A grouping run of independent answers should finish substantially
  faster on multi-core hosts. Queue wait behind other heavy jobs is not
  removed, and CPU cost per answer is unchanged; this is a latency/
  utilization improvement, not an algorithmic complexity improvement.
- Peak CPU and memory use multiply approximately by the configured
  parallelism. Each render/OCR/mark sandbox retains its own memory and
  wall-clock bound, but those bounds are per child rather than job-wide.
  The default of 4 is conservative for the reference host; operators on
  small hosts can lower it, and the hard maximum prevents unbounded
  subprocess fanout.
- Worker-thread database connections are independently managed and
  closed after each item. Parallel execution increases PostgreSQL
  connection usage modestly (item threads plus heartbeat threads), but
  the same hard cap bounds it.
- Machine-group recomputation remains serialized by the answer-group run
  row lock. If large classes make that lock or repeated repartitioning a
  bottleneck, deferring or batching recomputation requires a separate
  data-integrity design; it is not hidden inside item parallelism.
- Cancellation remains cooperative rather than immediate. Already
  running subprocesses may finish their current unit, as they could
  under serial execution; no additional item is started once the delivery
  observes cancellation or requester revocation.
- Exactly-once execution is still not claimed. Duplicate/redelivered
  work remains possible under worker loss or heartbeat stalls, so handler
  idempotency and row uniqueness remain mandatory. Parallelism is an
  additional concurrency source, not a replacement for those guards.
- Kinds that mutate shared external state in order — especially LMS
  writes — must keep `item_parallelism=1`. Future opt-ins need their own
  concurrency analysis and tests.
- Verification must include real PostgreSQL threaded execution proving
  overlap, cancellation behavior, existing serial regressions, grouping
  exactly-once persistence, and the real RabbitMQ/Celery grouping path.
