"""Code-project domain models (P15-01, PLAN.md §3 "Code projects").

M5 course-scoped Python projects: staff (instructors *and* TAs — the
deliberate TA broadening recorded in ADR 0038's scope) configure a
``CodeProject`` linked to an existing ``lms.Assignment`` (Canvas
assignment; Gradely never creates assignments). ``ProjectTest`` and
``ManualCriterion`` rows are the mutable draft configuration; publishing
appends an immutable ``ProjectVersion`` JSON snapshot — the same
draft/publish pattern as the outline's ``ConfigurationRevision``
(P05-03/ADR 0029), but republishing is always allowed because Phase 17
automatically regrades retained attempts under each new version.

Learners hold no ``CourseMember`` row (ADR 0038), so every staff
queryset here excludes them by construction; student-facing project
surfaces arrive in later phases and must re-check release state
server-side.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _


class CodeProject(models.Model):
    """One code project per linked LMS assignment, scoped to a course.

    ``state`` is the publish state: ``draft`` until the first successful
    publish, ``published`` while ``active_version`` is in force.
    ``revision`` is a monotonic counter bumped by every draft mutation
    and publish/unpublish; API mutations may supply
    ``expected_revision`` for compare-and-swap conflict detection.
    """

    class State(models.TextChoices):
        DRAFT = "draft", _("Draft")
        PUBLISHED = "published", _("Published")

    course = models.ForeignKey(
        "courses.Course", on_delete=models.CASCADE, related_name="code_projects"
    )
    # Projects link to an *existing* Canvas assignment (PLAN.md §3); the
    # one-to-one also guarantees a single project per LMS assignment.
    assignment = models.OneToOneField(
        "lms.Assignment",
        on_delete=models.CASCADE,
        related_name="code_project",
        help_text="Existing LMS assignment this project grades into; never created here.",
    )
    open_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Optional availability start; submissions before this are rejected.",
    )
    due_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Optional deadline; a submission accepted before it may finish after.",
    )
    attempt_limit = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Optional max accepted submissions per student; null = unlimited.",
    )
    cooldown = models.DurationField(
        null=True,
        blank=True,
        help_text="Optional minimum interval between a student's attempts.",
    )
    required_packages = models.JSONField(
        default=list,
        blank=True,
        help_text="Instructor-mandated package requirements every submission must satisfy.",
    )
    state = models.CharField(max_length=20, choices=State.choices, default=State.DRAFT)
    active_version = models.ForeignKey(
        "ProjectVersion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Immutable snapshot currently in force; null while draft/unpublished.",
    )
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.CheckConstraint(
                condition=Q(open_at__isnull=True)
                | Q(due_at__isnull=True)
                | Q(due_at__gt=models.F("open_at")),
                name="codeproject_due_after_open",
            ),
        )

    def __str__(self) -> str:
        return f"{self.assignment.name} project ({self.course.name})"


class ProjectVersion(models.Model):
    """Immutable published snapshot of a project's full configuration.

    ``snapshot`` is a self-contained JSON document: project
    configuration, every ``ProjectTest``, every ``ManualCriterion``
    (including stable criterion identities for score carry-forward),
    and the operator environment the version was published under.
    Rows are never updated or deleted by application code; ``checksum``
    is the SHA-256 of the canonical snapshot JSON for integrity
    verification. Phase 16 attempts pin a version; Phase 17 regrades and
    release rules build on it.
    """

    project = models.ForeignKey(CodeProject, on_delete=models.CASCADE, related_name="versions")
    version = models.PositiveIntegerField()
    snapshot = models.JSONField()
    checksum = models.CharField(max_length=64)
    published_at = models.DateTimeField()
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        ordering = ("-version",)
        constraints = (
            models.UniqueConstraint(fields=("project", "version"), name="uniq_project_version"),
        )

    def __str__(self) -> str:
        return f"{self.project_id} v{self.version}"


class ProjectTest(models.Model):
    """One draft test definition (mutable until snapshotted at publish).

    ``kind`` selects the authoring surface: ``unit_test`` carries pytest
    ``source``; ``cli`` and ``function`` carry structured ``cases``
    (literal arguments, expected outputs, matcher expressions). The
    per-test I/O visibility flags govern what students see after course
    release; hidden-test internals must never reach student responses
    (PLAN.md §3). Deep case/matcher validation is the P15-02 authoring
    slice; this model stores the full field set it will validate.
    """

    class Kind(models.TextChoices):
        UNIT_TEST = "unit_test", _("Unit test")
        CLI = "cli", _("CLI")
        FUNCTION = "function", _("Function")

    class Visibility(models.TextChoices):
        VISIBLE = "visible", _("Visible after release")
        HIDDEN = "hidden", _("Hidden after release")

    project = models.ForeignKey(CodeProject, on_delete=models.CASCADE, related_name="tests")
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    points = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        help_text="Points awarded when the test passes; counts toward the Canvas total.",
    )
    visibility = models.CharField(
        max_length=20, choices=Visibility.choices, default=Visibility.HIDDEN
    )
    timeout_seconds = models.PositiveIntegerField(
        default=60,
        help_text="Per-test wall-clock limit in seconds; operator caps apply.",
    )
    source = models.TextField(
        blank=True,
        help_text="Unit-test source (pytest module); unused for cli/function kinds.",
    )
    cases = models.JSONField(
        default=list,
        blank=True,
        help_text="Structured cli/function cases: literal args/expected outputs, matchers.",
    )
    target_function = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text=(
            "Function tests: name of the target function discovered across "
            "submitted files; unused for unit_test/cli kinds."
        ),
    )
    show_arguments = models.BooleanField(
        default=False,
        help_text="Function tests: reveal supplied arguments to students after release.",
    )
    show_expected = models.BooleanField(
        default=False,
        help_text="Function tests: reveal expected output/matcher details after release.",
    )
    show_actual = models.BooleanField(
        default=False,
        help_text="Function tests: reveal the student's actual result after release.",
    )
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.CheckConstraint(condition=Q(points__gte=0), name="projecttest_points_nonneg"),
            models.UniqueConstraint(
                fields=("project", "position"), name="uniq_project_test_position"
            ),
        )
        indexes = (models.Index(fields=("project", "position")),)

    def __str__(self) -> str:
        return f"{self.name} ({self.project_id})"


class ManualCriterion(models.Model):
    """One draft manual-grading criterion (name + max points).

    ``stable_key`` is a UUID assigned at creation and never changed by
    edits, so Phase 17 can tell which criteria are "unchanged" and carry
    per-attempt manual scores/comments forward across published
    versions. Deleting and recreating a criterion yields a new key and
    therefore counts as changed.
    """

    project = models.ForeignKey(
        CodeProject, on_delete=models.CASCADE, related_name="manual_criteria"
    )
    stable_key = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        help_text="Stable identity for score carry-forward across versions.",
    )
    name = models.CharField(max_length=200)
    max_points = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        help_text="Maximum points an instructor/TA can award for this criterion.",
    )
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.CheckConstraint(
                condition=Q(max_points__gt=0), name="manualcriterion_max_positive"
            ),
            models.UniqueConstraint(
                fields=("project", "position"), name="uniq_project_criterion_position"
            ),
        )
        indexes = (models.Index(fields=("project", "position")),)

    def __str__(self) -> str:
        return f"{self.name} ({self.project_id})"
