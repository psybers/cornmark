"""Celery tasks for account credential maintenance."""

from celery import shared_task


@shared_task(bind=True, name="accounts.send_password_reset")  # type: ignore[untyped-decorator]
def send_password_reset(self: object, reset_request_id: int) -> bool:
    """Deliver a persisted password-reset request (ID-only message)."""
    from apps.accounts import services

    task_id = getattr(getattr(self, "request", None), "id", None)
    return services.process_password_reset_request(reset_request_id, processing_task_id=task_id)


@shared_task(name="accounts.sweep_password_reset_dispatches")  # type: ignore[untyped-decorator]
def sweep_password_reset_dispatches() -> int:
    """Republish reset-delivery intents missed during broker failure."""
    from apps.accounts import services

    return services.sweep_password_reset_dispatches()
