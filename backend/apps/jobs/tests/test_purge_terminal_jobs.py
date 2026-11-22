"""Terminal-job retention purge command (apps/jobs)."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.jobs.models import Job, JobItem


def _job(status: str, finished_days_ago: float | None, key: str) -> Job:
    job = Job.objects.create(kind="test.kind", dedup_key=key, status=status)
    if finished_days_ago is not None:
        Job.objects.filter(pk=job.pk).update(
            finished_at=timezone.now() - timedelta(days=finished_days_ago)
        )
        job.refresh_from_db()
    return job


@pytest.mark.django_db
def test_purge_removes_only_old_terminal_jobs() -> None:
    old_terminal = _job(Job.Status.SUCCEEDED, 10, "old-ok")
    JobItem.objects.create(job=old_terminal, key="i1", position=0)
    recent_terminal = _job(Job.Status.FAILED, 1, "recent-fail")
    old_pending = _job(Job.Status.PENDING, None, "old-pending")
    old_running = _job(Job.Status.RUNNING, None, "old-running")
    # finished_at set but status still active must never be eligible.
    Job.objects.filter(pk=old_running.pk).update(finished_at=timezone.now() - timedelta(days=30))

    # Dry run deletes nothing.
    call_command("purge_terminal_jobs", older_than_days=7)
    assert Job.objects.filter(pk=old_terminal.pk).exists()

    call_command("purge_terminal_jobs", older_than_days=7, commit=True)

    assert not Job.objects.filter(pk=old_terminal.pk).exists()
    assert not JobItem.objects.filter(job_id=old_terminal.pk).exists()
    for kept in (recent_terminal, old_pending, old_running):
        assert Job.objects.filter(pk=kept.pk).exists()


@pytest.mark.django_db
def test_purge_respects_cutoff_boundary() -> None:
    # Finished 7.2 days ago: inside a 7-day window but outside 7.5 days.
    edge = _job(Job.Status.CANCELLED, 7.2, "edge")
    call_command("purge_terminal_jobs", older_than_days=7.5, commit=True)
    assert Job.objects.filter(pk=edge.pk).exists()
    call_command("purge_terminal_jobs", older_than_days=7, commit=True)
    assert not Job.objects.filter(pk=edge.pk).exists()
