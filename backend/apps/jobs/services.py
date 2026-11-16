"""Job lifecycle services (P02-02).

Creation is idempotent per (kind, course) while a job is active;
dispatch is published only after the creating transaction commits and
``dispatch_pending`` remains the durable intent the sweeper recovers.
Cancellation is cooperative: the API flips status and workers check
between JobItems.
"""

import logging

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course
from apps.jobs.models import Job
from apps.jobs.registry import registered_kinds
from config.exceptions import ConflictError

logger = logging.getLogger(__name__)

MAX_ERROR_LEN = 500


def sanitize_error(exc: BaseException) -> str:
    """Truncate an exception for storage; provider errors here carry no
    secrets by contract (tokens/credential URLs never appear)."""
    return str(exc)[:MAX_ERROR_LEN]


def create_job(*, course: Course, kind: str, actor: User | None) -> tuple[Job, bool]:
    """Create a job (or return the active duplicate). Returns (job, created)."""
    if kind not in registered_kinds():
        raise exceptions.ValidationError({"kind": "Unknown job kind."})
    dedup_key = f"{kind}:{course.pk}"
    try:
        with transaction.atomic():
            job = Job.objects.create(
                course=course, kind=kind, dedup_key=dedup_key, requested_by=actor
            )
    except IntegrityError:
        existing = (
            Job.objects.filter(dedup_key=dedup_key, status__in=Job.ACTIVE_STATUSES)
            .order_by("-created_at")
            .first()
        )
        if existing is not None:
            return existing, False
        raise
    transaction.on_commit(lambda: _publish(job.pk))
    return job, True


def _publish(job_id: int) -> None:
    """Best-effort publish; failure leaves dispatch_pending for the sweeper."""
    from apps.jobs.tasks import run_job

    try:
        run_job.delay(job_id)
    except Exception:
        logger.exception("Job %s dispatch publish failed; sweeper will retry", job_id)


def request_cancel(job: Job) -> Job:
    """Mark a non-terminal job cancelled; workers stop between items."""
    updated = Job.objects.filter(pk=job.pk, status__in=Job.ACTIVE_STATUSES).update(
        status=Job.Status.CANCELLED, finished_at=timezone.now()
    )
    if not updated:
        raise ConflictError("This job has already finished.")
    job.refresh_from_db()
    return job
