"""Celery request types for durable job trigger messages.

Job wrapper messages are only triggers for PostgreSQL-backed work. They
must be acknowledged when Celery creates their consumer request, before
the request can wait behind another task in the worker pool or in an ETA
timer; otherwise a queued trigger can still exceed RabbitMQ's
delivery-acknowledgement timeout (ADR 0148).
"""

from typing import Any

from celery.worker.request import Request


class AcknowledgeOnReceiptRequest(Request):  # type: ignore[misc]
    """Request that schedules broker acknowledgement after decoding.

    Celery constructs this object inside its normal task-message strategy
    after protocol decoding and validation, but before revoking/expiry
    checks, ETA scheduling, pool queuing, or execution. Acknowledging in
    the constructor therefore covers both immediate triggers and the ETA
    messages produced by Celery countdown retry. ``Request.acknowledge``
    is idempotent, so the later ``acks_late=False`` acknowledgement at
    pool acceptance is a no-op.

    The acknowledgement itself is Celery's normal asynchronous promise:
    if the process or connection dies before it flushes, RabbitMQ can
    redeliver a harmless duplicate. Once it does flush, PostgreSQL row
    guards, item leases, and the sweeper — not broker redelivery — own
    recovery.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.acknowledge()
