"""Celery tasks for notifications."""

from celery import shared_task


@shared_task(name="notifications.sweep_open_windows")  # type: ignore[untyped-decorator]
def sweep_open_windows() -> dict[str, int]:
    """Email learners whose quizzes/assignments/projects just opened."""
    from apps.notifications import services

    return services.sweep_open_windows()


@shared_task(bind=True, name="notifications.deliver_outbox_email")  # type: ignore[untyped-decorator]
def deliver_outbox_email(self: object, outbox_id: int) -> bool:
    """Deliver a durable email intent (the broker message contains only its ID)."""
    from apps.notifications import services

    task_id = getattr(getattr(self, "request", None), "id", None)
    return services.process_outbox_email(outbox_id, processing_task_id=task_id)


@shared_task(name="notifications.sweep_outbox_dispatches")  # type: ignore[untyped-decorator]
def sweep_outbox_dispatches() -> int:
    """Republish notification intents missed during broker/worker failure."""
    from apps.notifications import services

    return services.sweep_outbox_dispatches()


@shared_task(name="notifications.sweep_deadline_reminders")  # type: ignore[untyped-decorator]
def sweep_deadline_reminders() -> dict[str, int]:
    """Queue opt-in reminders for deadlines entering the lead window."""
    from apps.notifications import deadlines

    return deadlines.sweep_deadline_reminders()


@shared_task(name="notifications.send_due_digests")  # type: ignore[untyped-decorator]
def send_due_digests() -> dict[str, int]:
    """Queue daily/weekly deadline digests for opted-in learners."""
    from apps.notifications import deadlines

    return deadlines.send_due_digests()
