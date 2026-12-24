"""Custom user model.

Login identity is a normalized unique email. Course roles live in course
membership (added in later phases), never on this model.
"""

from typing import Any, ClassVar

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.accounts.managers import UserManager, normalize_email_address


class User(AbstractUser):
    username = models.CharField(
        _("username"),
        max_length=150,
        blank=True,
        help_text=_("Optional; email is the login identifier."),
    )
    email = models.EmailField(_("email address"), unique=True)
    keyboard_shortcuts_enabled = models.BooleanField(
        default=True,
        help_text=_(
            "Whether single-character keyboard shortcuts (z, comma, period, "
            "rubric digits) are active for this user (WCAG 2.1.4 turn-off mechanism)."
        ),
    )

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: ClassVar[list[str]] = []

    objects: ClassVar[UserManager] = UserManager()  # type: ignore[assignment]

    class Meta(AbstractUser.Meta):
        ordering = ("email",)
        verbose_name = "user"
        verbose_name_plural = "users"

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.email = normalize_email_address(self.email)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.email


class PasswordResetRequest(models.Model):
    """Recoverable intent to deliver one password-reset email.

    The public endpoint creates this row for known and unknown addresses
    alike, so response timing does not depend on SMTP delivery or account
    existence. Unknown addresses store no email and no user link; existing
    accounts are re-resolved and rechecked as active inside the worker. The
    Celery message carries only this row's ID (ADR 0009), while the row
    retains the public app origin needed to build the externally visible
    reset link. ``dispatch_pending`` is the recoverable publication intent;
    the task-fenced processing lease, retry backoff, terminal failure/success
    state, and terminal-row retention timestamps let the sweeper recover crashes
    and bounded SMTP failures while rate-limiting publication retries and
    preventing unbounded table growth.
    """

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="password_reset_requests",
    )
    app_origin = models.CharField(max_length=300)
    dispatch_pending = models.BooleanField(default=True)
    last_dispatch_at = models.DateTimeField(null=True, blank=True)
    processing_started_at = models.DateTimeField(null=True, blank=True)
    processing_task_id = models.CharField(max_length=128, blank=True, default="")
    send_attempts = models.PositiveIntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    email_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    failed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("created_at", "id")
        indexes = (
            models.Index(
                fields=("dispatch_pending", "processed_at", "failed_at", "created_at"),
                name="acct_pwreset_dispatch_idx",
            ),
            models.Index(
                fields=("user", "email_sent_at"),
                name="acct_pwreset_sent_idx",
            ),
        )

    def __str__(self) -> str:
        return f"password reset request {self.pk}"


class StudentRegistration(models.Model):
    """Self-registered student account request for course access (M5, ADR 0038).

    Created by the unauthenticated, CSRF-protected, throttled registration
    endpoint. The registrant's password is stored only as a Django password
    hash in ``password_hash`` — no ``User`` row exists until an instructor
    approves, so a pending registration can never authenticate. Approval
    happens per course through ``CourseJoinRequest``: each approved join
    request links the account to a specific course ``Enrollment`` chosen
    explicitly by the instructor (or by the roster auto-match rule on an
    auto-approve invite); the link is never inferred from the claimed
    email/name alone. One registration (one claimed email) may hold approved
    links in multiple courses, so a single account is reusable across
    courses. Rejected and revoked rows are retained for audit and do not
    block a fresh registration for the same email.

    ``status`` tracks the identity claim, not per-course access: it is
    ``approved`` while at least one course join is approved, returns to
    ``pending`` when approved links are gone but join requests remain
    open, and becomes ``revoked`` when the last approved link is revoked
    with nothing left pending.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")
        REVOKED = "revoked", _("Revoked")

    email = models.EmailField(_("email address"))
    name = models.CharField(_("claimed name"), max_length=255)
    # Optional self-asserted institutional student ID collected at
    # registration (ADR 0110). Pre-fills the per-course join field; the
    # join request carries its own snapshot for audit and matching.
    student_id = models.CharField(_("claimed student ID"), max_length=255, blank=True, default="")
    # Django password hash (``make_password``) copied onto the ``User`` at
    # first approval. Never serialized by the API, logged, or shown in admin.
    password_hash = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    # Set at first approval; SET_NULL preserves the audit record if the
    # user is ever deleted. Course access lives on ``CourseJoinRequest`` —
    # this link only identifies which login the claim resolved to.
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_registration",
    )
    # Latest instructor decision affecting this claim (approve/reject/
    # revoke); the full per-course history lives in the join requests and
    # ``StudentRegistrationEvent``.
    decided_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_registration_decisions",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "id")
        constraints = (
            # At most one open (pending or approved) registration per
            # normalized email; rejected/revoked rows may re-register.
            models.UniqueConstraint(
                fields=("email",),
                condition=models.Q(status__in=("pending", "approved")),
                name="unique_open_student_registration",
            ),
        )

    def save(self, *args: Any, **kwargs: Any) -> None:
        self.email = normalize_email_address(self.email)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.email} ({self.status})"


class CourseJoinRequest(models.Model):
    """A student's request to join one course's coursework.

    Per-course access decisions hang off the identity claim
    (``StudentRegistration``): instructors of each course approve, reject,
    or revoke independently, and an approved request carries the roster
    ``Enrollment`` the login is bound to. ``auto_approved`` marks links
    created by an auto-approve invite's roster match (ADR 0038 amendment);
    those still went through ``approve_join_request`` and carry the same
    audit events.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")
        REVOKED = "revoked", _("Revoked")
        # Withdrawn by the registrant before any instructor decision.
        CANCELLED = "cancelled", _("Cancelled")

    registration = models.ForeignKey(
        StudentRegistration, on_delete=models.CASCADE, related_name="join_requests"
    )
    course = models.ForeignKey(
        "courses.Course", on_delete=models.CASCADE, related_name="join_requests"
    )
    # Set at approval; SET_NULL preserves the audit record. ``state`` on the
    # enrollment still gates access at request time.
    enrollment = models.ForeignKey(
        "lms.Enrollment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="join_requests",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    auto_approved = models.BooleanField(default=False)
    # Self-asserted institutional student ID captured at join submission
    # (ADR 0110). Feeds the auto-approve roster match and is shown to the
    # approving instructor; on disconnected courses it becomes the
    # native roster student's ``sis_user_id`` exam-match evidence.
    student_id = models.CharField(max_length=255, blank=True, default="")
    # Latest instructor/system decision; the full history lives in
    # ``StudentRegistrationEvent`` rows pointing at this request.
    decided_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="join_request_decisions",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "id")
        constraints = (
            # At most one open (pending or approved) request per
            # registration+course; rejected/revoked rows may re-request.
            models.UniqueConstraint(
                fields=("registration", "course"),
                condition=models.Q(status__in=("pending", "approved")),
                name="unique_open_join_request",
            ),
            # One roster enrollment backs at most one approved login.
            models.UniqueConstraint(
                fields=("enrollment",),
                condition=models.Q(status="approved"),
                name="unique_approved_join_enrollment",
            ),
        )

    def __str__(self) -> str:
        return f"{self.registration.email} -> course {self.course_id} ({self.status})"


class StudentRegistrationEvent(models.Model):
    """Append-only audit of registration lifecycle transitions (ADR 0038).

    ``actor`` is null for the self-service submission event; instructor
    decisions record the acting user. ``enrollment`` records the roster
    link chosen at approval time.
    """

    class Action(models.TextChoices):
        SUBMITTED = "submitted", _("Submitted")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")
        REVOKED = "revoked", _("Revoked")
        CANCELLED = "cancelled", _("Cancelled")
        # Superadmin hand-edit via /admin (status transitions without a
        # dedicated lifecycle action, or field corrections); ``detail``
        # records what changed.
        EDITED = "edited", _("Edited")

    registration = models.ForeignKey(
        StudentRegistration, on_delete=models.CASCADE, related_name="events"
    )
    # Set for per-course join lifecycle events (approve/reject/revoke and
    # the join submission itself); null for registration-level events.
    join_request = models.ForeignKey(
        CourseJoinRequest,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    action = models.CharField(max_length=20, choices=Action.choices)
    actor = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Free-text note for EDITED events (e.g. "status pending->approved",
    # "fields: email, name"); empty for lifecycle actions.
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "id")

    def __str__(self) -> str:
        return f"{self.registration_id} {self.action} at {self.created_at}"
