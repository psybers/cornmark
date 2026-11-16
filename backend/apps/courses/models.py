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
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name",)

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
