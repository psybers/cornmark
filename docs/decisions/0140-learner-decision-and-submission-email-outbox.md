# ADR 0140: Durable learner decision and submission emails

- Status: Accepted.
- Source: User-approved UX remediation for learner join outcomes and submission receipts; builds on [ADR 0095](0095-email-notifications.md) and the durable email-dispatch pattern in account password resets.
- Affected phases: Cross-cutting learner account access and submission workflows.
- Supersedes: None.
- Superseded by: None.

## Context and problem

First-course self-registration intentionally creates no login account before a course staff decision (ADR 0038). Learners therefore need clear expectations before approval and a private, reliable way to learn whether a join request was approved or rejected. Important learner submissions also need a plain-language receipt. Those receipts must not disclose answer content or grades, and repeated domain calls must not enqueue duplicate mail.

Existing event notifications use `transaction.on_commit` and synchronous best-effort SMTP delivery. That is appropriate for the existing low-impact event mail but does not provide a durable, recoverable intent for access decisions or submission receipts.

## Options considered

- **Reuse send-on-commit notification delivery:** this matches the existing lightweight notification path, but a process crash or mail-service outage can lose a decision or receipt after the domain transaction commits.
- **Convert every notification to durable asynchronous delivery:** this would give every existing event the stronger guarantee, but changes all notification timing and delivery semantics beyond this UX request.
- **Add a focused durable outbox for join decisions and submission receipts:** persist their email content, recipient, and unique event key in the same transaction as the domain transition, publish only the outbox ID through Celery, and recover missed dispatches with a periodic sweep.

## Decision

Use a dedicated `NotificationOutbox` for learner join-decision messages and learner submission receipts. Create the outbox row within the approval/rejection or accepted-submission transaction. A unique dedupe key makes replays idempotent. Dispatch occurs after commit; the Celery message contains only the outbox row ID. A database-backed processing lease, bounded retries, and periodic dispatch sweep recover publication failures and worker interruptions.

Approval/rejection mail is sent only after the relevant staff decision. It goes to the address supplied for that request, does not contain staff comments, and does not create accounts on rejection. Approval mail tells the learner how to sign in or use account recovery. Registration/join API responses remain uniform and anti-enumerating; no status lookup or login is enabled before approval.

Submission receipts cover accepted learner PDF uploads, quiz submissions (including timed auto-submit), and code-project submissions. They identify only the work item, confirm receipt, and direct the learner to CornMark for status. They contain no answer content, files, scores, or grades. Receipts are controlled by a new default-on learner preference.

## Rationale

The outbox makes decision/receipt intent atomic with the state change and recoverable without putting email addresses, names, work content, or other data on the broker. Keeping other established notifications unchanged avoids broadening this change while reusing the existing Celery/RabbitMQ and PostgreSQL patterns.

## Consequences and tradeoffs

- A committed decision or receipt has a durable, deduplicated delivery intent; mail-service failures retry up to five times with a five-minute backoff, and terminal outbox rows are purged after 90 days.
- SMTP cannot provide an exactly-once acknowledgement. If SMTP accepts a message and a worker dies before recording success, a recovery attempt can deliver it again; unique event keys prevent duplicate enqueue, not this final external-system ambiguity.
- Rejection mail goes to a self-asserted email address only after an authorized staff rejection, and deliberately contains no reason or registration details. Existing identity verification, roster-link, anti-enumeration, and no-user-before-approval safeguards are unchanged.
- The outbox stores plain-text recipient/content payloads in PostgreSQL until delivery/retention cleanup; logs contain only outbox IDs, never addresses or bodies.
- Focused tests cover transaction wiring, dedupe, payload privacy, worker retry, and dispatch recovery; broker delivery evidence is tracked separately in `docs/PROGRESS.md`.
- A learner can recover a rejected/revoked/cancelled link through an instructor-provided invite where the workflow permits it; inactive roster links direct the learner to course staff.
