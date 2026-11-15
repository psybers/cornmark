# ADR 0009: Celery workers with RabbitMQ

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: User decision to use Celery with RabbitMQ, reflected in [PLAN.md](../../PLAN.md) sections 2, 6, and 8.
- Affected phases: 0, 2–3, 9–10; testing grows with the corresponding features.
- Supersedes: None.
- Superseded by: None.
- Related: [ADR 0008: deployment](0008-deployment.md); Docker Compose remains the hosting choice.

## Context and problem

PDF splitting/rendering, identity OCR, LMS imports/downloads, and exports need asynchronous execution, bounded resource usage, observable progress, and recovery after interruption.

## Options considered

- Build a custom PostgreSQL execution queue and management-command worker.
- Use Celery with a supported broker, keeping application job records in PostgreSQL. RabbitMQ and Redis were discussed as broker options; the user selected RabbitMQ. No comparative broker benchmark was performed.

## Decision

Use Celery workers with RabbitMQ as the broker. Use PostgreSQL Job/JobItem records as the authoritative source for application progress, outcomes, attempts, cancellation, and audit. No separate Celery result backend is selected or required for these application records.

Publish task messages only after commit, with dispatch intent persisted alongside job creation and a recovery path for missed/failed publication. Choose/document the exact recovery mechanism during Phase 2. Post-commit dispatch does not make database and broker operations atomic.

Use bounded idempotent tasks with database guards against duplicate/concurrent effects. Route heavy PDF/OCR work separately from routine sync/export work. Send internal record IDs, not files, identity text, or credentials, in task messages. Workers load current state/private files and enforce applicable authorization, cancellation, and export-eligibility checks.

Deploy RabbitMQ and Celery worker processes in Docker Compose alongside Django, PostgreSQL, and private file storage. Configure durable queue/message delivery, publisher confirmation, acknowledgment/redelivery, retries, worker-loss recovery, concurrency, time/resource limits, and graceful shutdown explicitly; verify failure behavior rather than assuming defaults meet the plan.

## Rationale

The user selected Celery/RabbitMQ for the expensive background workload. This uses an established task framework rather than implementing custom queue-execution infrastructure, while retaining domain-specific job tracking and integrity rules in Django/PostgreSQL.

## Consequences and tradeoffs

- RabbitMQ adds an operational service, private credentials, persistent broker data, monitoring/recovery responsibilities, and broker failure scenarios.
- Celery does not guarantee exactly-once application or external effects. Idempotency, duplicate guards, uncertain Canvas-write reconciliation, and audit remain application responsibilities.
- Cancellation is cooperative between units; forceful termination cannot undo side effects. Task time limits do not replace PDF/OCR process resource limits or network timeouts.
- PostgreSQL records must permit recovery when job creation commits but publication fails. Broker persistence alone cannot close that gap.
- No custom PostgreSQL message-claim/lease worker is required. Application-level processing guards and interrupted-work recovery remain necessary; their implementation must not become a second competing execution queue.
- A real RabbitMQ/Celery smoke task belongs in Phase 0. Phase 2 requires integration evidence for commit visibility, dispatch failure, redelivery/duplicates, retries, cancellation, and worker/broker restart. Eager execution alone is insufficient.
- The plan, architecture, development, testing, agent instructions, and ADR index are updated together. Compatible versions and detailed routing/recovery settings remain implementation decisions; Celery Beat, Redis, external monitoring packages, and a separate result backend are not selected by this ADR.

## References

- [Celery tasks: retries, idempotency, and acknowledgment](https://docs.celeryq.dev/en/stable/userguide/tasks.html)
- [Celery Django integration and post-commit dispatch](https://docs.celeryq.dev/en/stable/django/first-steps-with-django.html)
- [Celery broker documentation](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/index.html)
