"""Celery tasks for account credential maintenance."""

from celery import shared_task


@shared_task(name="accounts.send_password_reset")  # type: ignore[untyped-decorator]
def send_password_reset(reset_request_id: int) -> bool:
    """Deliver a persisted password-reset request (ID-only message)."""
    from apps.accounts import services

    return services.process_password_reset_request(reset_request_id)


@shared_task(name="accounts.sweep_password_reset_dispatches")  # type: ignore[untyped-decorator]
def sweep_password_reset_dispatches() -> int:
    """Republish reset-delivery intents missed during broker failure."""
    from apps.accounts import services

    return services.sweep_password_reset_dispatches()
