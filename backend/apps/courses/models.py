"""Course and course-membership models.

Course roles (instructor/TA) live only on ``CourseMember`` — never on the
user account or Django staff/superuser flags (PLAN.md, ARCHITECTURE.md).
External LMS identity and the designated sync connection arrive with the
LMS adapter in Phase 2.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User


class Course(models.Model):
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
    # Last successful LMS metadata/roster sync; last_sync_error holds
    # sanitized partial-failure detail (empty when clean). Powers the
    # stale/sync-state indicators in cached navigation (P02-03).
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_sync_error = models.TextField(blank=True, default="")
    # Last successful course-level roster sync specifically (P02-04);
    # last_sync_at covers metadata syncs generally.
    last_roster_sync_at = models.DateTimeField(null=True, blank=True)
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

    def __str__(self) -> str:
        return self.name


class CourseMember(models.Model):
    class Role(models.TextChoices):
        INSTRUCTOR = "instructor", _("Instructor")
        TA = "ta", _("Teaching assistant")

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="course_memberships")
    role = models.CharField(max_length=20, choices=Role.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("user__email",)
        constraints = (
            models.UniqueConstraint(fields=("course", "user"), name="unique_course_member"),
        )

    def __str__(self) -> str:
        return f"{self.user.email} ({self.role}) in {self.course.name}"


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
