"""Persisted application job records (PLAN.md §3, ADR 0009/0017).

PostgreSQL Job/JobItem rows are authoritative for progress, attempts,
cancellation, and outcomes; Celery/RabbitMQ only delivers execution.
``dispatch_pending`` is the recoverable-dispatch intent: it stays true
until a worker accepts the job for execution, so a sweeper task can
republish messages lost to broker/process failure. Broker acknowledgement
of the trigger occurs earlier and does not clear this intent (ADR 0148).
Messages carry record IDs only.
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Job(models.Model):
    """One unit of background work scoped to a course."""

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        RUNNING = "running", _("Running")
        SUCCEEDED = "succeeded", _("Succeeded")
        FAILED = "failed", _("Failed")
        CANCELLED = "cancelled", _("Cancelled")

    ACTIVE_STATUSES = (Status.PENDING, Status.RUNNING)
    TERMINAL_STATUSES = (Status.SUCCEEDED, Status.FAILED, Status.CANCELLED)

    # Null for connection-scoped jobs (e.g. LMS course discovery, P02-03);
    # course-scoped jobs always set it.
    course = models.ForeignKey(
        "courses.Course",
        on_delete=models.CASCADE,
        related_name="jobs",
        null=True,
        blank=True,
    )
    lms_connection = models.ForeignKey(
        "lms.LmsConnection",
        on_delete=models.CASCADE,
        related_name="jobs",
        null=True,
        blank=True,
    )
    # Registered handler key (apps/jobs/registry.py); domain issues
    # (P02-03+) register roster/submission kinds here.
    kind = models.CharField(max_length=64)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    # Idempotent-create key, e.g. "roster_sync:42". The partial unique
    # constraint below prevents two *active* jobs with the same key.
    dedup_key = models.CharField(max_length=255)
    # True until a worker accepts the dispatch for execution; the sweeper
    # republishes jobs still pending past a grace period. Broker
    # acknowledgement happens earlier and does not clear this intent.
    dispatch_pending = models.BooleanField(default=True)
    # Last successful sweeper-triggered republication. Normal post-commit
    # publication does not set this; the cooldown bounds how quickly the
    # sweeper can accumulate duplicate triggers while a broker/worker
    # outage or a long-running worker prevents prompt consumption.
    recovery_published_at = models.DateTimeField(null=True, blank=True)
    total_items = models.PositiveIntegerField(default=0)
    completed_items = models.PositiveIntegerField(default=0)
    # Sanitized job-level error (truncated, no secrets/URLs).
    error = models.TextField(blank=True, default="")
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="requested_jobs",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        constraints = (
            models.UniqueConstraint(
                fields=("dedup_key",),
                condition=models.Q(status__in=["pending", "running"]),
                name="unique_active_job_dedup_key",
            ),
        )

    def __str__(self) -> str:
        return f"{self.kind} job {self.pk} ({self.status})"


class JobItem(models.Model):
    """One bounded, idempotent unit of a job's work.

    Workers consider items in ``position`` order and check job
    cancellation between units. Most kinds execute serially; kinds that
    explicitly opt in to item parallelism may overlap independent units,
    so completion order is not a general contract. ``key`` deduplicates
    units within a job.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        RUNNING = "running", _("Running")
        SUCCEEDED = "succeeded", _("Succeeded")
        FAILED = "failed", _("Failed")
        SKIPPED = "skipped", _("Skipped")

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="items")
    key = models.CharField(max_length=255)
    position = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    # Execution lease: set when a worker claims the item. A duplicate
    # delivery skips items with a fresh claim; a claim older than the
    # lease is treated as worker loss and may be reclaimed.
    claimed_at = models.DateTimeField(null=True, blank=True)
    # Sanitized per-item error (truncated, no secrets/URLs).
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (models.UniqueConstraint(fields=("job", "key"), name="unique_job_item_key"),)

    def __str__(self) -> str:
        return f"{self.job.kind} item {self.key} ({self.status})"
