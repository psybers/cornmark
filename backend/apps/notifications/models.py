"""Notification preferences and delivery deduplication.

``NotificationPreference`` holds the per-user email toggles (all default
on); a missing row means every kind is enabled. ``NotificationDelivery``
is the at-most-once ledger for dedupe-keyed notifications — primarily
the open-window sweep, which re-scans an overlapping lookback window on
every beat and relies on the unique ``dedupe_key`` to avoid re-mailing.
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class NotificationPreference(models.Model):
    """Per-user email notification toggles; absent row = all enabled."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preferences",
    )
    staff_join_request = models.BooleanField(
        default=True, help_text=_("Email instructors when a student requests course access.")
    )
    staff_regrade_request = models.BooleanField(
        default=True, help_text=_("Email staff when a learner files a regrade request.")
    )
    staff_grade_release = models.BooleanField(
        default=True, help_text=_("Email staff when grades are released for an item.")
    )
    learner_assignment_open = models.BooleanField(
        default=True, help_text=_("Email learners when an assignment/quiz/project opens.")
    )
    learner_grade_release = models.BooleanField(
        default=True, help_text=_("Email learners when submitted work's grades are released.")
    )
    learner_regrade_request = models.BooleanField(
        default=True, help_text=_("Email learners when their regrade request is resolved.")
    )
    learner_submission_receipt = models.BooleanField(
        default=True, help_text=_("Email learners when a submission is received.")
    )
    learner_deadline_reminder = models.BooleanField(
        default=False,
        help_text=_(
            "Email learners ahead of upcoming deadlines for open work they "
            "have not completed. Opt-in (ADR 0141)."
        ),
    )
    learner_digest_frequency = models.CharField(
        max_length=10,
        choices=(
            ("off", _("Off")),
            ("daily", _("Daily")),
            ("weekly", _("Weekly")),
        ),
        default="off",
        help_text=_(
            "Digest of upcoming deadlines and needed actions across active "
            "courses; weekly sends on Monday. Opt-in (ADR 0141)."
        ),
    )

    class Meta:
        ordering = ("user__email",)

    def __str__(self) -> str:
        return f"notification preferences for {self.user.email}"


class NotificationDelivery(models.Model):
    """At-most-once claim row for a dedupe-keyed email notification.

    Created inside the notifying transaction; the row's existence is the
    claim. ``dedupe_key`` encodes kind + object + recipient + event
    discriminator (e.g. the effective open timestamp) so a repeated scan
    or retried call cannot double-send.
    """

    kind = models.CharField(max_length=50)
    dedupe_key = models.CharField(max_length=255, unique=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")

    def __str__(self) -> str:
        return f"{self.kind} -> {self.user_id} ({self.dedupe_key})"


class NotificationOutbox(models.Model):
    """Durable plain-text email intent, committed with its domain event.

    Celery messages contain only this row's ID. ``dispatch_pending`` and
    the processing lease allow the periodic sweep to recover broker
    publication failures and workers that disappear mid-delivery.
    """

    kind = models.CharField(max_length=50)
    dedupe_key = models.CharField(max_length=255, unique=True)
    recipient_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    recipient_email = models.EmailField(max_length=254)
    subject = models.CharField(max_length=255)
    body = models.TextField()
    # Structured worker-side re-check input for scheduled kinds (ADR 0141):
    # deadline reminders and digests are queued ahead of delivery, so the
    # delivery worker re-verifies eligibility (enrollment, preference,
    # unchanged deadline) from these IDs/values before sending. Null for
    # event-driven kinds whose content cannot go stale.
    context = models.JSONField(null=True, blank=True)
    dispatch_pending = models.BooleanField(default=True)
    last_dispatch_at = models.DateTimeField(null=True, blank=True)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    processing_task_id = models.CharField(max_length=128, blank=True, default="")
    send_attempts = models.PositiveIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    # Terminal without sending: the worker-side re-check found the intent
    # no longer eligible (preference turned off, enrollment ended, deadline
    # moved). Distinct from sent/failed so audits can tell suppression
    # apart from delivery outcomes.
    suppressed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "id")
        indexes = (
            models.Index(
                fields=("dispatch_pending", "sent_at", "failed_at", "created_at"),
                name="notif_outbox_dispatch_idx",
            ),
        )

    def __str__(self) -> str:
        return f"{self.kind} -> {self.recipient_email} ({self.dedupe_key})"
