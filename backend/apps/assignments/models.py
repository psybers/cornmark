"""Assignment outline model (P04-01, PLAN.md §3).

A self-referencing ``Question`` tree forms the assignment's draft
outline: any node may parent others, leaves carry the gradable point
maximum, and parent totals are always derived from descendant leaves —
never stored or edited independently (PLAN.md §3 invariant 1).

The tree hangs directly off ``lms.Assignment`` as the mutable draft.
``OutlinePublication`` records the minimal publish/unpublish guard
added for the Phase 4 gate; immutable published configuration
revisions are still a Phase 5 concern (P05-03, ADR 0025/0026). Scoring
mode, rubric items, and bounds policy are P05-01 scope and are
intentionally absent here.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.lms.models import Assignment


class OutlinePublication(models.Model):
    """Record that an instructor published the assignment's grading setup.

    Minimal Phase-4 publication guard added to satisfy the P04-GATE
    "an LMS-total mismatch cannot be published" criterion: publishing
    validates the whole outline (leaf structure, per-leaf points, and
    exact LMS-total agreement) and locks draft edits until the setup is
    unpublished. Immutable published configuration revisions, rubric and
    manual-score readiness checks, and grading-aware unpublish rules are
    P05-03/P05-01/P06 scope (ADR 0026).
    """

    assignment = models.OneToOneField(
        Assignment, on_delete=models.CASCADE, related_name="outline_publication"
    )
    published_at = models.DateTimeField()
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    def __str__(self) -> str:
        return f"Published outline for {self.assignment_id} at {self.published_at}"


class Question(models.Model):
    """One node in an assignment's outline tree.

    ``parent=None`` marks a top-level node. ``position`` orders siblings
    and is unique per sibling group (top-level groups included); the
    service layer keeps positions dense and renumbers on structural
    edits. ``points`` is meaningful only on leaves — the service clears
    it when a node gains children and rejects points on parents.
    """

    assignment = models.ForeignKey(
        Assignment, on_delete=models.CASCADE, related_name="outline_questions"
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
    )
    title = models.CharField(max_length=200)
    points = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Leaf maximum points; null on parents and unscored leaves.",
    )
    scoring_mode = models.CharField(
        max_length=10,
        choices=(
            ("additive", "Additive"),
            ("deductive", "Deductive"),
            ("manual", "Manual"),
        ),
        default="additive",
        help_text="Leaf scoring mode (PLAN.md §3 invariant 4); meaningful on leaves only.",
    )
    manual_base = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Manual-mode base score; required iff scoring_mode is manual.",
    )
    allow_negative = models.BooleanField(
        default=False,
        help_text="Relax the lower score bound for this leaf (PLAN.md §3 invariant 6).",
    )
    allow_over_max = models.BooleanField(
        default=False,
        help_text="Relax the leaf-maximum upper bound for this leaf.",
    )
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            # Unique per sibling group, top-level included (NULL parents
            # need their own partial constraint). Non-deferrable, so the
            # service renumbers via park-then-assign inside the
            # assignment row lock (apps.assignments.services).
            models.UniqueConstraint(
                fields=("assignment", "position"),
                condition=Q(parent__isnull=True),
                name="uniq_outline_top_position",
            ),
            models.UniqueConstraint(
                fields=("assignment", "parent", "position"),
                condition=Q(parent__isnull=False),
                name="uniq_outline_child_position",
            ),
        )
        indexes = (models.Index(fields=("assignment", "parent", "position")),)

    def __str__(self) -> str:
        return f"{self.title} ({self.assignment_id})"


class RubricEntry(models.Model):
    """One node in a leaf question's rubric layout (P05-01, PLAN.md §3).

    Top-level entries (``parent=None``) form the leaf's ordered rubric
    blocks: standalone ``item`` leaves interleaved with ``group``
    containers. A group's children are always items — groups organize
    but never score, and nesting is capped at one level. ``points`` is
    a signed Decimal meaningful only on items; its sign must match the
    question's ``scoring_mode`` (additive → nonnegative awards,
    deductive → nonpositive penalties). Manual-mode leaves carry no
    entries at all.
    """

    class Kind(models.TextChoices):
        ITEM = "item", "Item"
        GROUP = "group", "Group"

    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="rubric_entries")
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    points = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Signed item value; null on groups. Sign follows scoring_mode.",
    )
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            # Same dense-per-sibling-group pattern as Question; the
            # service renumbers via park-then-assign under the
            # assignment row lock.
            models.UniqueConstraint(
                fields=("question", "position"),
                condition=Q(parent__isnull=True),
                name="uniq_rubric_top_position",
            ),
            models.UniqueConstraint(
                fields=("question", "parent", "position"),
                condition=Q(parent__isnull=False),
                name="uniq_rubric_child_position",
            ),
        )
        indexes = (models.Index(fields=("question", "parent", "position")),)

    def __str__(self) -> str:
        return f"{self.get_kind_display()}: {self.title}"
