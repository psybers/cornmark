"""Celery tasks for the core app."""

from celery import shared_task


@shared_task(name="core.smoke")  # type: ignore[untyped-decorator]
def smoke() -> dict[str, str]:
    """Harmless broker smoke task for the Phase 0 gate.

    Takes no arguments, touches no data, and returns a fixed payload so a
    real RabbitMQ/Celery round trip can be verified without side effects.
    """
    return {"status": "ok", "task": "core.smoke"}
