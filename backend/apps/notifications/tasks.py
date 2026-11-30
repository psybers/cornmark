"""Celery tasks for notifications."""

from celery import shared_task


@shared_task(name="notifications.sweep_open_windows")  # type: ignore[untyped-decorator]
def sweep_open_windows() -> dict[str, int]:
    """Email learners whose quizzes/assignments/projects just opened."""
    from apps.notifications import services

    return services.sweep_open_windows()
