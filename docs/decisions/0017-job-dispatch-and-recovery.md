# ADR 0017: Durable job tracking and recoverable dispatch

- Status: Accepted; job-wrapper broker acknowledgement and worker-loss recovery amended by [0148](0148-job-trigger-broker-acknowledgement.md).
- Source: [PLAN.md](../../PLAN.md) §3/§4 and Phase 2; [ARCHITECTURE.md](../../ARCHITECTURE.md) job lifecycle and Celery/RabbitMQ boundaries; issue [#14 (P02-02)](https://github.com/psybers/cornmark/issues/14); [ADR 0009](0009-celery-rabbitmq.md).
- Affected phases: 2 (roster/submission sync, export); 3+ (PDF/OCR heavy queue).
- Supersedes: None.
- Superseded by: None; acknowledgement semantics amended by [0148](0148-job-trigger-broker-acknowledgement.md).

## Context and problem

PLAN.md requires Celery/RabbitMQ for bulk work with PostgreSQL-backed application job/progress records as authoritative, post-commit publication, recoverable dispatch intent, duplicate/concurrent-execution guards, cooperative cancellation between work units, and ID-only task messages. The DB commit and broker publish are not atomic, so a crash between them must not lose work. Exactly-once delivery cannot be assumed; uncertain provider writes must not be blindly retried.

## Options considered

- **Celery result backend as job state** — rejected: results are ephemeral, not course-scoped, and cannot express progress/cancellation/audit the API needs.
- **Transactional outbox table + separate publisher** — considered; a dedicated publisher service is extra infrastructure. The persisted `dispatch_pending` flag on `Job` plus a beat sweeper achieves the same recoverable-dispatch guarantee with one fewer moving part.
- **Celery beat sweeper for missed dispatch** — chosen (confirmed with the requester): `jobs.sweep_dispatch` runs every 30s and republishes `pending` jobs whose `dispatch_pending` intent is older than a 60s grace period.
- **Synchronous publish inside the request transaction** — rejected: a publish before commit can deliver a job whose row rolls back; `transaction.on_commit` is used instead.
- **Retry decorators on job tasks** — rejected for P02-02: domain handlers decide per-item retry semantics; Celery `autoretry` on the whole job would re-run completed units (safe due to guards, but wasteful and hides failure policy in the wrong layer).

## Decision

- `Job`/`JobItem` rows are authoritative. `Job.status` ∈ pending/running/succeeded/failed/cancelled; `JobItem` is the bounded, idempotent work unit processed in `position` order.
- Creation publishes `jobs.run_job.delay(job_id)` via `transaction.on_commit`; failure leaves `dispatch_pending=True` and the beat sweeper republishes. Messages carry only the job ID.
- A partial unique constraint on `(dedup_key)` where status is active prevents duplicate active jobs per kind+course; `create_job` returns the existing active job instead of erroring (idempotent create).
- `run_job` is `acks_late` + `reject_on_worker_lost` (at-least-once). The worker clears `dispatch_pending`, transitions pending→running under `select_for_update`, then processes items: per-item `select_for_update` claim, terminal-status skip, attempt counting, sanitized error capture, and progress updates. Redelivery after success is a no-op; redelivery mid-job resumes at unfinished items.
- Item execution uses a durable claim lease (`JobItem.claimed_at`, 15-minute lease) renewed by a per-item heartbeat thread (`CLAIM_RENEW_INTERVAL` = lease/3) while the handler runs: the claim is taken under a row lock and released before the handler runs (no transaction is held across handler/network calls), and the heartbeat keeps it fresh for arbitrarily long handlers — the lease bounds dead-worker detection, not handler duration. A duplicate delivery skips items with a fresh claim — only one worker executes a side effect at a time — while a claim older than the lease is presumed worker loss and is reclaimed by redelivery; if the worker process dies the heartbeat dies with it, so the claim still expires. Job completion is deferred while any item remains non-terminal, so a duplicate delivery cannot mark the job finished prematurely; the claiming worker's delivery (or a post-loss redelivery) completes it. `_run_job_body` reports unfinished work and `run_job` reschedules itself (`self.retry`, 60s countdown, unbounded — bounded in practice by the lease) rather than acking-and-forgetting, so an immediate post-loss redelivery does not strand the job; once the claim goes stale a later delivery reclaims it. The beat sweeper additionally republishes `running` jobs whose non-terminal items show no activity for longer than the lease, covering redelivery messages lost to broker failure. Handlers must still be idempotent per item as defense-in-depth (e.g., a heartbeat stall exceeding the full lease), but normal long-running handlers are protected by renewal.
- Cancellation is cooperative: the API sets status `cancelled`; the worker checks between items, marks remaining pending items `skipped`, and leaves the in-flight item to finish. Authorization is likewise rechecked between items: a user-requested job aborts (`failed`, sanitized reason) if `requested_by` loses instructor membership in the course — covering removal and demotion — while system-created jobs (`requested_by` unset) are exempt. No transaction is held across handler (network) calls — handlers own their own transaction boundaries.
- Errors stored on jobs/items are sanitized before persistence and API return (`sanitize_error`): exception class name plus message with URL query strings, fragments, and user-info stripped, Bearer/Basic authorization schemes masked, and credential-looking key/value pairs redacted, truncated to 500 chars. Raw provider exception text is never trusted — it can carry tokens, signed URLs, or payloads.
- Routing: `jobs.*` → `sync` queue; worker prefetch=1; a `heavy` queue is reserved for Phase 3 PDF/OCR with its own bounded worker. No concrete domain kind ships in P02-02 — `apps/jobs/registry.py` is the extension point; a DEBUG-only `jobs.selftest` kind exercises the pipeline.
- API is course-scoped: any member may list/read; create/cancel require instructor role; non-members get 404.

## Amendment: job-trigger acknowledgement

[ADR 0148](0148-job-trigger-broker-acknowledgement.md) supersedes the
whole-job wrapper acknowledgement mechanism described above for
`jobs.run_job`, `jobs.run_job_heavy`, and `jobs.run_job_runner`: those
broker triggers are acknowledged when Celery constructs their consumer
request (before ETA/pool queuing), and worker-loss recovery is owned by
PostgreSQL rows, item leases, in-job retries, and an expanded throttled
sweeper. ADR 0148 also requires process-level separation between
job-trigger pools and ordinary late-acked tasks in the reference
deployment: `sync`/`heavy`/`runner` remain the job-routing queues, but
ordinary account/beat/notification work uses `celery` and standalone
page-text extraction uses `extract`. The durable job/item model,
publish-after-commit intent, guards, idempotency requirements,
cancellation, authorization, logical routing, and sanitization decisions
in this ADR otherwise remain in force.

## Consequences and tradeoffs

- At-least-once semantics are explicit: handlers must be idempotent per item; exactly-once is not claimed. Worker loss mid-item redelivers the message; already-succeeded items are skipped.
- The sweeper adds up to ~90s worst-case dispatch latency after a publish failure — acceptable for sync/export work.
- `dedup_key` uniqueness is per active job only; a new job of the same kind may be created once the prior one is terminal.
- Beat is a single scheduler; Compose runs one `beat` service. For multi-instance deployments a dedicated beat leader would be needed — deferred to deployment decisions.
- Job API exposes status/progress/errors only; no payloads, files, or provider data.
