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


class QuizSyncPrompt(models.Model):
    """A pending Canvas-metadata change awaiting a staff decision (ADR 0076).

    Course metadata sync compares each provider assignment against the
    stored ``lms.Assignment`` row; when a field that maps to a quiz
    setting changes, one prompt per ``(quiz, field)`` is surfaced on the
    course's quizzes page. ``provider_value`` snapshots the latest
    provider value last surfaced or decided — a later sync only re-opens
    a decided prompt when the provider value differs from that snapshot,
    so a dismissed change is not re-asked until Canvas changes again.

    ``open_at``/``due_at`` prompts are only created while the quiz has
    an override set: an unset override already inherits the Canvas value,
    so there is nothing to decide. Accepting clears the override
    ("match Canvas"); ``points_possible`` is a warning only — quiz points
    live on leaf questions validated at publish (Phase 26).
    """

    class Field(models.TextChoices):
        OPEN_AT = "open_at", "Open date"
        DUE_AT = "due_at", "Due date"
        POINTS_POSSIBLE = "points_possible", "Points"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DISMISSED = "dismissed", "Dismissed"

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="sync_prompts")
    field = models.CharField(max_length=20, choices=Field.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    # JSON-encoded provider values: ISO-8601 strings for datetimes,
    # decimal strings for points, null when the provider clears the value.
    provider_value = models.JSONField(null=True, blank=True)
    previous_provider_value = models.JSONField(null=True, blank=True)
    decided_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(fields=("quiz", "field"), name="uniq_quiz_sync_prompt_field"),
        )

    def __str__(self) -> str:
        return f"{self.field} sync prompt for quiz {self.quiz_id} ({self.status})"
