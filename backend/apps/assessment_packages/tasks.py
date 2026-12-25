"""Scheduled retention cleanup for portable assessment packages."""

import contextlib

from celery import shared_task
from django.utils import timezone

from apps.assessment_packages.models import AssessmentPackageArtifact
from apps.jobs.models import Job
from apps.storage import default_store


@shared_task(name="assessment_packages.cleanup_artifacts")  # type: ignore[untyped-decorator]
def cleanup_expired_artifacts() -> int:
    """Delete expired generated/staged package bytes, preserving metadata rows."""
    count = 0
    expired = AssessmentPackageArtifact.objects.filter(
        expires_at__lt=timezone.now(),
    ).exclude(object_key="")
    for artifact in expired:
        if artifact.job_id and artifact.job and artifact.job.status in Job.ACTIVE_STATUSES:
            continue
        key = artifact.object_key
        artifact.object_key = ""
        artifact.save(update_fields=["object_key"])
        with contextlib.suppress(FileNotFoundError):
            default_store.delete(key)
        count += 1
    return count
