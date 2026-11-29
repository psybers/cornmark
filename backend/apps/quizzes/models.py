"""Quiz domain models (P25-01, PLAN.md M8).

A ``Quiz`` is a thin profile on ``lms.Assignment`` — the same
linked-Canvas-assignment pattern as ``CodeProject`` and
``PdfAssignment`` — carrying the quiz-specific schedule overrides and
description. The Canvas side is always an ordinary assignment: quizzes
never import or create Canvas quiz/question content (PLAN.md §3,
ADR 0076).

Question trees, attempts, responses, grades, releases, and images
arrive in later phases (P26-P28).
"""

from datetime import datetime

from django.db import models
from django.db.models import Q


class Quiz(models.Model):
    """One quiz per linked LMS assignment, scoped to a course.

    ``open_at``/``due_at`` are *overrides*: null means inherit the
    Canvas assignment's cached ``unlock_at``/``due_at`` — the same
    effective-window rule as ``PdfAssignment``.

    ``revision`` is a monotonic counter bumped by every config
    mutation; API mutations may supply ``expected_revision`` for
    compare-and-swap conflict detection. ``results_revision`` is the
    grading-currency counter bumped by attempt/grade/release changes
    so review/export checks are not invalidated by routine config
    edits (same split as ``CodeProject.results_revision``).

    ``state`` gates learner visibility: only ``published`` quizzes are
    takeable. Publishing validates the question tree (leaf-point total
    equals the Canvas assignment's ``points_possible``) — that lands
    with question authoring in Phase 26; the field exists now so later
    phases do not reshape the profile.
    """

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE, related_name="quizzes")
    # Quizzes link to an *existing* Canvas assignment (PLAN.md §3); the
    # one-to-one also guarantees a single profile per LMS assignment.
    assignment = models.OneToOneField(
        "lms.Assignment",
        on_delete=models.CASCADE,
        related_name="quiz",
        help_text="Existing LMS assignment this quiz grades into; never created here.",
    )
    open_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Optional availability override; null inherits the Canvas "
            "assignment's unlock_at. Learners cannot start before the "
            "effective open."
        ),
    )
    due_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Optional deadline override; null inherits the Canvas "
            "assignment's due_at. Answer edits after the effective due "
            "are rejected; grading/release/export are never blocked."
        ),
    )
    description = models.TextField(
        blank=True,
        default="",
        help_text=("Markdown description shown to approved learners on the quiz page."),
    )
    state = models.CharField(
        max_length=20,
        choices=State.choices,
        default=State.DRAFT,
    )
    revision = models.PositiveIntegerField(default=0)
    results_revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.CheckConstraint(
                condition=Q(open_at__isnull=True)
                | Q(due_at__isnull=True)
                | Q(due_at__gt=models.F("open_at")),
                name="quiz_due_after_open",
            ),
        )

    def __str__(self) -> str:
        return f"{self.assignment.name} quiz ({self.course.name})"

    def effective_window(self) -> tuple[datetime | None, datetime | None]:
        """Resolved (open_at, due_at): override when set, else Canvas cache."""
        return (
            self.open_at if self.open_at is not None else self.assignment.unlock_at,
            self.due_at if self.due_at is not None else self.assignment.due_at,
        )
