"""Course and course-membership models.

Course roles (instructor/TA) live only on ``CourseMember`` — never on the
user account or Django staff/superuser flags (PLAN.md, ARCHITECTURE.md).
External LMS identity and the designated sync connection arrive with the
LMS adapter in Phase 2.
"""

import hashlib
import re
import secrets

from django.db import models, transaction
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User
from apps.lms.crypto import encrypt_token


class Course(models.Model):
    class Term(models.TextChoices):
        SPRING = "spring", _("Spring")
        SUMMER = "summer", _("Summer")
        FALL = "fall", _("Fall")
        WINTER = "winter", _("Winter")

    class RubricDefaultScoringMode(models.TextChoices):
        ADDITIVE = "additive", _("Additive")
        DEDUCTIVE = "deductive", _("Deductive")
        MANUAL = "manual", _("Manual")

    class StaffActionPolicy(models.TextChoices):
        INSTRUCTORS_ONLY = "instructors_only", _("Instructors only")
        ALL_STAFF = "all_staff", _("All staff")

    name = models.CharField(max_length=255)
    # External provider identity and designated sync connection (PLAN.md §3).
    # Null for manually created courses; populated by LMS sync/demo seed.
    # PROTECT: deleting a connection must never cascade-delete imported
    # courses and their grading data; the API refuses with 409 instead.
    lms_connection = models.ForeignKey(
        "lms.LmsConnection",
        on_delete=models.PROTECT,
        related_name="courses",
        null=True,
        blank=True,
    )
    external_course_id = models.CharField(max_length=255, null=True, blank=True)
    # Denormalized provider/institution identity for cross-connection
    # deduplication (PLAN.md: deduplicate provider courses within the
    # configured institution). ``lms_institution`` is the connection's
    # normalized base URL — the institution identity within a
    # one-institution deployment. ``lms_connection`` remains the
    # *designated* sync connection and is never silently replaced by
    # another instructor's connection.
    lms_provider = models.CharField(max_length=32, null=True, blank=True)
    lms_institution = models.CharField(max_length=2048, null=True, blank=True)
    # Provider course timezone (IANA name) cached at sync; LMS displays
    # assignment availability dates in this zone, so the UI uses it to
    # prefill project open/due times.
    lms_time_zone = models.CharField(max_length=64, null=True, blank=True)
    # Last successful LMS metadata/roster sync; last_sync_error holds
    # sanitized partial-failure detail (empty when clean). Powers the
    # stale/sync-state indicators in cached navigation (P02-03).
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_error = models.TextField(blank=True, default="")
    # Last successful course-level roster sync specifically (P02-04);
    # last_sync_at covers metadata syncs generally.
    last_roster_sync_at = models.DateTimeField(null=True, blank=True)
    # Course settings (course settings page): instructor-owned overrides
    # layered over provider-supplied defaults. ``*_override`` NULL means
    # "use the LMS default"; ``lms_*`` fields are rewritten by metadata
    # sync and never by the settings API. ``name`` itself is the LMS
    # name — the display name falls back to it.
    name_override = models.CharField(max_length=255, null=True, blank=True)
    description_override = models.TextField(null=True, blank=True)
    term_override = models.CharField(max_length=10, choices=Term.choices, null=True, blank=True)
    year_override = models.PositiveSmallIntegerField(null=True, blank=True)
    lms_description = models.TextField(blank=True, default="")
    lms_term = models.CharField(max_length=10, choices=Term.choices, blank=True, default="")
    lms_year = models.PositiveSmallIntegerField(null=True, blank=True)
    # CornMark-owned toggle (not LMS-synced, not an override): when on,
    # staff-facing surfaces show each enrollment's random ``anon_id``
    # instead of the student's name; learner views always show the real
    # name (ADR 0065).
    anonymous_grading = models.BooleanField(default=False)
    # CornMark-owned defaults applied to newly created leaf questions;
    # existing questions keep their own rubric configuration.
    rubric_default_scoring_mode = models.CharField(
        max_length=10,
        choices=RubricDefaultScoringMode.choices,
        default=RubricDefaultScoringMode.ADDITIVE,
    )
    rubric_default_allow_negative = models.BooleanField(default=False)
    rubric_default_allow_over_max = models.BooleanField(default=False)
    # Course-wide default for who may author grading setup (outlines and
    # rubrics). Assignments inherit this value unless they set their own
    # override.
    grading_setup_edit_policy = models.CharField(
        max_length=20,
        choices=(
            ("instructors_only", _("Instructors only")),
            ("all_staff", _("All staff")),
        ),
        default="instructors_only",
    )
    # Course-wide staff-action policies (ADR 0136). Instructors always may
    # act; ``all_staff`` also delegates the action to course TAs. Policy
    # writes themselves remain instructor-only. Grade release/export and
    # learner-roster updates default to all staff by product decision;
    # extensions default to instructors only.
    grade_release_policy = models.CharField(
        max_length=20,
        choices=StaffActionPolicy.choices,
        default=StaffActionPolicy.ALL_STAFF,
    )
    grade_export_policy = models.CharField(
        max_length=20,
        choices=StaffActionPolicy.choices,
        default=StaffActionPolicy.ALL_STAFF,
    )
    extension_management_policy = models.CharField(
        max_length=20,
        choices=StaffActionPolicy.choices,
        default=StaffActionPolicy.INSTRUCTORS_ONLY,
    )
    roster_update_policy = models.CharField(
        max_length=20,
        choices=StaffActionPolicy.choices,
        default=StaffActionPolicy.ALL_STAFF,
    )
    # Course-wide default window for learner regrade requests, counted in
    # whole days after grade release. ``0`` disables new requests;
    # ``regrade_request_window_unlimited`` removes the deadline. Per-
    # assessment overrides inherit this value while unset.
    regrade_request_window_days = models.PositiveIntegerField(default=14)
    regrade_request_window_unlimited = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name",)
        constraints = (
            models.UniqueConstraint(
                fields=("lms_connection", "external_course_id"),
                condition=models.Q(external_course_id__isnull=False),
                name="unique_course_external_id",
            ),
            models.UniqueConstraint(
                fields=("lms_provider", "lms_institution", "external_course_id"),
                condition=models.Q(external_course_id__isnull=False, lms_provider__isnull=False),
                name="unique_course_institution_external_id",
            ),
        )

    @property
    def display_name(self) -> str:
        """Effective course name: instructor override or the LMS name."""
        return self.name_override or self.name

    @property
    def description(self) -> str:
        """Effective description: override, else the LMS-provided text."""
        if self.description_override is not None:
            return self.description_override
        return self.lms_description

    @property
    def term(self) -> str | None:
        """Effective term (``Term`` value) or ``None`` when unset."""
        return self.term_override or self.lms_term or None

    @property
    def year(self) -> int | None:
        """Effective academic year or ``None`` when unset."""
        if self.year_override is not None:
            return self.year_override
        return self.lms_year

    def __str__(self) -> str:
        return self.display_name


_TERM_NAME_RE = re.compile(r"\b(spring|summer|fall|autumn|winter)\b", re.IGNORECASE)
_YEAR_NAME_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")
_TERM_ALIASES = {"autumn": Course.Term.FALL}


def parse_term_name(term_name: str | None) -> tuple[str, int | None]:
    """Best-effort parse of a provider term label into ``(term, year)``.

    Provider term names are free text (LMS enrollment terms are
    institution-defined, e.g. "Fall 2025" or "2026 Spring"). Returns
    ``("", None)`` when no recognizable season appears; the year is the
    first ``19xx``/``20xx`` match (academic-year labels like "2025-2026"
    resolve to 2025) and stays ``None`` when absent.
    """
    if not term_name:
        return "", None
    season_match = _TERM_NAME_RE.search(term_name)
    term = ""
    if season_match:
        season = season_match.group(1).lower()
        term = _TERM_ALIASES.get(season, season)
    year_match = _YEAR_NAME_RE.search(term_name)
    year = int(year_match.group(1)) if year_match else None
    return term, year


class CourseMember(models.Model):
    class Role(models.TextChoices):
        INSTRUCTOR = "instructor", _("Instructor")
        TA = "ta", _("Teaching assistant")

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="course_memberships")
    role = models.CharField(max_length=20, choices=Role.choices)
    # Course-scoped institutional identifier captured when staff are added
    # manually (ADR 0130). It is not global account identity and is never
    # synchronized back to a provider.
    sis_user_id = models.CharField(max_length=255, null=True, blank=True)
    # True for membership grants explicitly entered through course roster/
    # member management rather than provider sync or an LTI launch.
    manually_added = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("user__email",)
        constraints = (
            models.UniqueConstraint(fields=("course", "user"), name="unique_course_member"),
        )

    def __str__(self) -> str:
        return f"{self.user.email} ({self.role}) in {self.course.name}"


class CourseInvite(models.Model):
    """Reusable join code for a course's student onboarding.

    One invite per course (``OneToOne``). Lookups match on the SHA-256
    ``token_hash``; the raw token is additionally stored Fernet-encrypted
    in ``token_encrypted`` so instructors can re-display the current code
    (ADR 0059). ``active=False`` disables the code without deleting it,
    and ``approval_mode`` selects whether presenting the code queues a
    manual instructor decision or attempts the roster auto-match (ADR
    0038 amendment/ADR 0110: auto-approve requires exactly one active
    roster enrollment whose ``login_id``/``sis_user_id`` equals either
    the claimed email or the claimed student ID, otherwise the request
    falls back to the manual queue).
    """

    class ApprovalMode(models.TextChoices):
        MANUAL = "manual", _("Manual approval")
        AUTO = "auto", _("Auto-approve on roster match")

    course = models.OneToOneField(Course, on_delete=models.CASCADE, related_name="invite")
    token_hash = models.CharField(max_length=64, unique=True)
    token_encrypted = models.TextField(null=True, blank=True)
    active = models.BooleanField(default=True)
    approval_mode = models.CharField(
        max_length=20, choices=ApprovalMode.choices, default=ApprovalMode.MANUAL
    )
    created_at = models.DateTimeField(auto_now_add=True)

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def generate_token() -> str:
        return secrets.token_urlsafe(32)

    @classmethod
    def create_for_course(cls, *, course: Course, approval_mode: str) -> "tuple[CourseInvite, str]":
        """Create the course's invite and return ``(invite, raw_token)``."""
        token = cls.generate_token()
        invite = cls.objects.create(
            course=course,
            token_hash=cls.hash_token(token),
            token_encrypted=encrypt_token(token),
            approval_mode=approval_mode,
        )
        return invite, token

    @classmethod
    def rotate(cls, invite: "CourseInvite") -> str:
        """Replace the token, invalidating the old code; returns the new raw token."""
        token = cls.generate_token()
        with transaction.atomic():
            locked = cls.objects.select_for_update().get(pk=invite.pk)
            locked.token_hash = cls.hash_token(token)
            locked.token_encrypted = encrypt_token(token)
            locked.save(update_fields=["token_hash", "token_encrypted"])
        # Keep the passed instance consistent for the caller's response.
        invite.token_hash = locked.token_hash
        invite.token_encrypted = locked.token_encrypted
        return token

    @classmethod
    def lookup(cls, token: str) -> "CourseInvite | None":
        """Resolve a presented token to an active invite, else ``None``."""
        if not token:
            return None
        return (
            cls.objects.select_related("course")
            .filter(token_hash=cls.hash_token(token), active=True)
            .first()
        )

    def __str__(self) -> str:
        return f"invite for {self.course.name} ({'active' if self.active else 'disabled'})"


class CourseMemberRemoval(models.Model):
    """Tombstone recording an instructor's explicit membership removal.

    LMS sync must not silently re-grant access a instructor revoked —
    ``get_or_create``-style membership restoration would undermine
    instructor-managed course access (PLAN.md). The tombstone is cleared
    only when an instructor explicitly re-adds the user.
    """

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="member_removals")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="course_removals")
    removed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("course", "user"), name="unique_course_member_removal"),
        )

    def __str__(self) -> str:
        return f"{self.user.email} removed from {self.course.name}"


class CourseObserverGrant(models.Model):
    """Course-scoped delegated read access to learner-facing data (ADRs 0137/0143).

    Both manual and provider-backed grants carry explicit target enrollments.
    Provider-backed rows mirror a normalized LMS observer role's identity and
    lifecycle, but course instructors choose which students — if any — the
    observer may view. A grant never confers staff or student write authority;
    request-time authorization interprets it as read-only delegated context
    only.
    """

    class Source(models.TextChoices):
        MANUAL = "manual", _("Manual")
        PROVIDER = "provider", _("LMS provider")

    class State(models.TextChoices):
        ACTIVE = "active", _("Active")
        INACTIVE = "inactive", _("Inactive")

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="observer_grants")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="observer_grants")
    source = models.CharField(max_length=20, choices=Source.choices)
    state = models.CharField(max_length=20, choices=State.choices, default=State.ACTIVE)
    connection = models.ForeignKey(
        "lms.LmsConnection",
        on_delete=models.CASCADE,
        related_name="observer_grants",
        null=True,
        blank=True,
    )
    provider_user_id = models.CharField(max_length=255, blank=True, default="")
    provider_name = models.CharField(max_length=255, blank=True, default="")
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        related_name="created_observer_grants",
        null=True,
        blank=True,
    )
    last_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("user__email", "id")
        constraints = (
            # One manually managed grant per account/course. Provider rows
            # instead dedupe by provider identity below: two provider-side
            # identities can legitimately resolve to the same email login,
            # and both provenance rows must remain independently reversible.
            models.UniqueConstraint(
                fields=("course", "user"),
                condition=models.Q(source="manual"),
                name="unique_course_manual_observer",
            ),
            models.UniqueConstraint(
                fields=("course", "connection", "provider_user_id"),
                condition=models.Q(source="provider", provider_user_id__gt=""),
                name="unique_provider_course_observer",
            ),
        )

    def __str__(self) -> str:
        return f"{self.user.email} observes in {self.course.name}"


class CourseObserverTarget(models.Model):
    """One explicit student target of an observer grant."""

    grant = models.ForeignKey(CourseObserverGrant, on_delete=models.CASCADE, related_name="targets")
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.CASCADE, related_name="observer_targets"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("enrollment__student__name", "id")
        constraints = (
            models.UniqueConstraint(fields=("grant", "enrollment"), name="unique_observer_target"),
        )

    def __str__(self) -> str:
        return f"observer grant {self.grant_id} -> enrollment {self.enrollment_id}"


class CourseObserverEvent(models.Model):
    """Append-only lifecycle audit for observer grant changes."""

    class Action(models.TextChoices):
        CREATED = "created", _("Created")
        UPDATED = "updated", _("Updated")
        REVOKED = "revoked", _("Revoked")
        REACTIVATED = "reactivated", _("Reactivated")
        SYNCED = "synced", _("Synchronized")

    grant = models.ForeignKey(CourseObserverGrant, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(
        User, on_delete=models.SET_NULL, related_name="observer_events", null=True, blank=True
    )
    action = models.CharField(max_length=20, choices=Action.choices)
    target_enrollment_ids = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "id")
