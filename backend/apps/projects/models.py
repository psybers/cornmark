"""Code-project domain models (P15-01, PLAN.md §3 "Code projects").

M5 course-scoped Python projects: staff (instructors *and* TAs — the
deliberate TA broadening recorded in ADR 0038's scope) configure a
``CodeProject`` linked to an existing ``lms.Assignment`` (LMS
assignment; CornMark never creates assignments). ``ProjectTest`` and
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
from typing import ClassVar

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
    # Projects link to an *existing* LMS assignment (PLAN.md §3); the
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
    # Late submissions (ADR 0117): only meaningful with a due date.
    allow_late_submissions = models.BooleanField(
        default=False,
        help_text=(
            "Accept attempts past the effective due until "
            "late_cutoff_at (or indefinitely when unset); the attempt's "
            "receipt time drives late_penalty."
        ),
    )
    late_cutoff_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Optional absolute last-acceptance instant for late work; "
            "must be later than the effective due. Null = no cutoff."
        ),
    )
    late_penalty = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Validated late-submission penalty config (ADR 0117): "
            "preset or custom kind/unit/amount/base/cap/grace. Empty "
            "or {'preset': 'none'} = no penalty."
        ),
    )
    # Regrade-request window override: null days inherits the course
    # default live; ``unlimited`` removes the deadline and ``0`` days
    # disables new learner requests.
    regrade_request_window_days = models.PositiveIntegerField(null=True, blank=True)
    regrade_request_window_unlimited = models.BooleanField(default=False)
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
    allow_student_dependencies = models.BooleanField(
        default=False,
        help_text=(
            "When false, learners cannot specify additional dependencies "
            "(form field or manifest member in the upload); only the "
            "instructor-required packages are installed."
        ),
    )
    description = models.TextField(
        blank=True,
        default="",
        help_text=(
            "Markdown project description shown to students at the top of "
            "the project page once published; editable like the other live settings."
        ),
    )
    group_submissions = models.BooleanField(
        default=False,
        help_text=(
            "Allow learners to form project groups; a group submission is "
            "shared by all members and attempt limits/cooldowns apply per group."
        ),
    )
    group_max_size = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Maximum members per group (including the submitting learner); "
            "required (>= 2) while group_submissions is enabled."
        ),
    )
    # Programming language of the project (``apps.projects.languages``
    # registry). Changeable via project update only while the project has
    # no submissions (ADR 0105): published ``ProjectVersion`` snapshots
    # and retained attempts keep the language they were authored against.
    language = models.CharField(max_length=32, default="python")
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
    # P17-02: monotonic counter bumped by every results-relevant mutation
    # (publish/unpublish, attempt run persistence, regrade runs, manual
    # score saves). Review approvals and export batches bind it so any
    # score/selection change invalidates them — the code-project analog
    # of ``Assignment.grading_revision``.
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
                name="codeproject_due_after_open",
            ),
            models.CheckConstraint(
                condition=Q(late_cutoff_at__isnull=True)
                | Q(due_at__isnull=True)
                | Q(late_cutoff_at__gt=models.F("due_at")),
                name="codeproject_late_cutoff_after_due",
            ),
            models.CheckConstraint(
                condition=Q(group_submissions=False)
                | (Q(group_max_size__isnull=False) & Q(group_max_size__gte=2)),
                name="codeproject_group_size_when_enabled",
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
    # ADR 0044: operational metadata about the version's prebuilt
    # environment image — NOT part of the immutable configuration
    # snapshot. Shape: {"status": built|failed, "image": tag,
    # "resolved_requirements": freeze text, "error": str, "built_at": iso}.
    # Empty until the env-build job (or a lazy attempt-triggered build)
    # records an outcome.
    environment = models.JSONField(default=dict, blank=True)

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
    per-test ``revealed_fields`` list governs which details students
    see for a ``visible`` test (hidden tests always expose only a
    positional "Hidden N" label, points, and pass/fail); unrevealed
    detail must never reach student responses (PLAN.md §3, ADR 0046).
    Deep case/matcher validation is the P15-02 authoring slice; this
    model stores the full field set it will validate.
    """

    class Kind(models.TextChoices):
        UNIT_TEST = "unit_test", _("Unit test")
        CLI = "cli", _("CLI")
        FUNCTION = "function", _("Function")

    class Visibility(models.TextChoices):
        VISIBLE = "visible", _("Visible to students")
        HIDDEN = "hidden", _("Hidden from students")

    # Detail fields a visible test may reveal to students, per kind
    # (ADR 0046). ``output``/``source`` are unit-test groupings; cli and
    # function expose granular per-field toggles. Validated at authoring
    # and again when filtering student documents.
    REVEALED_FIELDS: ClassVar[dict[str, tuple[str, ...]]] = {
        Kind.UNIT_TEST: ("output", "source"),
        Kind.CLI: (
            "arguments",
            "stdin",
            "stdout",
            "stderr",
            "exit_code",
            "expected_stdout",
            "expected_stderr",
            "expected_exit_code",
        ),
        Kind.FUNCTION: (
            "arguments",
            "expected",
            "actual",
            "stdout",
            "stderr",
            "expected_stdout",
            "expected_stderr",
        ),
    }

    project = models.ForeignKey(CodeProject, on_delete=models.CASCADE, related_name="tests")
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    points = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        help_text="Points awarded when the test passes; counts toward the LMS total.",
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
    revealed_fields = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Detail fields revealed to students for a visible test; "
            "validated against REVEALED_FIELDS[kind] at authoring time."
        ),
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


class ProjectGroup(models.Model):
    """One learner-formed submission group within a code project.

    Groups are per-project (ADR 0064): a learner may belong to a different
    group in each project. Membership lives in ``ProjectGroupMember`` and
    may change at any time — attempts keep their pinned ``group``
    reference, so a group's attempt history (and its per-group attempt
    limits) follows the group, not the current roster. Groups are never
    hard-deleted once attempts reference them; emptying the last member
    leaves the row so those attempts stay attributed.
    """

    project = models.ForeignKey(
        CodeProject, on_delete=models.CASCADE, related_name="submission_groups"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"group {self.pk} ({self.project_id})"


class ProjectGroupMember(models.Model):
    """One roster enrollment's membership in a ``ProjectGroup``.

    ``project`` is denormalized from ``group.project`` so the
    ``(project, enrollment)`` uniqueness — a learner belongs to at most
    one group per project — is a plain database constraint; services
    always set it from the group's project. Members are roster
    ``Enrollment`` rows, not login users: learners without an approved
    registration may be added but cannot sign in to see group work.
    """

    group = models.ForeignKey(ProjectGroup, on_delete=models.CASCADE, related_name="members")
    project = models.ForeignKey(
        CodeProject, on_delete=models.CASCADE, related_name="group_memberships"
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.CASCADE, related_name="project_group_memberships"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(fields=("group", "enrollment"), name="uniq_group_member"),
            models.UniqueConstraint(
                fields=("project", "enrollment"), name="uniq_project_group_member"
            ),
        )
        indexes = (models.Index(fields=("project", "enrollment")),)

    def __str__(self) -> str:
        return f"{self.enrollment_id} in group {self.group_id}"


class ProjectExtension(models.Model):
    """One instructor-managed extension for a code-project submission scope.

    Extensions target the same scopes attempt limits/cooldowns use
    (ADR 0064): a roster ``Enrollment`` for individual submissions, or a
    ``ProjectGroup`` for grouped submissions. ``extra_attempts`` adds to
    the project's attempt limit for that scope; ``extended_due_at`` is an
    absolute deadline override — the later of the project ``due_at`` and
    this value wins, so an extension can never shorten the project
    schedule. At least one grant must be present; exactly one target must
    be set (ADR 0069).
    """

    class TargetKind(models.TextChoices):
        STUDENT = "student", _("Student")
        GROUP = "group", _("Group")

    project = models.ForeignKey(CodeProject, on_delete=models.CASCADE, related_name="extensions")
    enrollment = models.ForeignKey(
        "lms.Enrollment",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="project_extensions",
    )
    group = models.ForeignKey(
        ProjectGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="extensions",
    )
    extra_attempts = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Additional attempts granted to this submission scope.",
    )
    extended_due_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Absolute deadline override for this submission scope.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("project_id", "id")
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(enrollment__isnull=False, group__isnull=True)
                    | Q(enrollment__isnull=True, group__isnull=False)
                ),
                name="projectextension_one_target",
            ),
            models.CheckConstraint(
                condition=(
                    Q(extra_attempts__isnull=False, extra_attempts__gt=0)
                    | Q(extended_due_at__isnull=False)
                ),
                name="projectextension_has_grant",
            ),
            models.CheckConstraint(
                condition=Q(extra_attempts__isnull=True) | Q(extra_attempts__gt=0),
                name="projectextension_attempts_positive",
            ),
            models.UniqueConstraint(
                fields=("project", "enrollment"),
                condition=Q(enrollment__isnull=False),
                name="uniq_project_extension_enrollment",
            ),
            models.UniqueConstraint(
                fields=("project", "group"),
                condition=Q(group__isnull=False),
                name="uniq_project_extension_group",
            ),
        )
        indexes = (models.Index(fields=("project", "enrollment")),)

    @property
    def target_kind(self) -> str:
        return self.TargetKind.GROUP if self.group_id is not None else self.TargetKind.STUDENT

    def __str__(self) -> str:
        target = (
            f"group {self.group_id}"
            if self.group_id is not None
            else f"enrollment {self.enrollment_id}"
        )
        return f"extension {self.pk} for {target} ({self.project_id})"


class CodeAttempt(models.Model):
    """One immutable accepted (or terminally failed) student submission.

    P16-02 (PLAN.md §3 "Code projects"): the intake service validates the
    upload, stores the canonical source archive in private storage, and
    pins the attempt to the ``ProjectVersion`` active at acceptance —
    later publishes never change what an attempt runs against (Phase 17
    regrades retained attempts explicitly).

    ``state`` lifecycle: ``pending`` (accepted, execution dispatched or
    in flight) → ``completed`` (runner returned per-test results, stored
    as ``TestRun`` rows) or ``failed`` (terminal, ``failure_kind`` set).
    ``cancelled`` covers attempts abandoned before execution completed
    (job cancellation, learner access revoked mid-flight).

    Attempts that consume the student's attempt limit/cooldown are every
    state *except* ``cancelled``, ``failed`` with a non-consuming
    ``failure_kind`` (refunded ``infrastructure``/``dependency_resolution``
    and deterministic ``compile_error`` — see ``NON_CONSUMING_FAILURE_KINDS``),
    and attempts flagged ``consumes_attempt=False`` — those failures never
    consume attempts (PLAN.md §3, extended to dependency resolution and
    compilation by product decision), and a staff retry of such a failure keeps the
    refund permanently so the instructor's action never affects the
    learner's remaining attempts. ``submission_key`` is the client's
    idempotency key: replaying it returns the original attempt instead
    of creating a duplicate.
    """

    class State(models.TextChoices):
        PENDING = "pending", _("Pending")
        COMPLETED = "completed", _("Completed")
        FAILED = "failed", _("Failed")
        CANCELLED = "cancelled", _("Cancelled")

    class FailureKind(models.TextChoices):
        INVALID_SOURCE = "invalid_source", _("Invalid source")
        DEPENDENCY_RESOLUTION = "dependency_resolution", _("Dependency resolution")
        COMPILE_ERROR = "compile_error", _("Compilation error")
        STUDENT_RUNTIME = "student_runtime", _("Student runtime")
        INFRASTRUCTURE = "infrastructure", _("Infrastructure")

    project = models.ForeignKey(CodeProject, on_delete=models.CASCADE, related_name="attempts")
    # The learner's roster enrollment backing the approved registration
    # (ADR 0038); ``submitted_by`` is the login that uploaded. For a group
    # submission this is the *submitting* member's enrollment — the group
    # (``group`` below) is the shared submission identity.
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.CASCADE, related_name="code_attempts"
    )
    group = models.ForeignKey(
        ProjectGroup,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="attempts",
        help_text=(
            "Submission group this attempt belongs to; null for individual "
            "submissions. Attempt limits/cooldown/numbering are per group "
            "when set (ADR 0064)."
        ),
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="code_attempts",
    )
    project_version = models.ForeignKey(
        ProjectVersion,
        on_delete=models.PROTECT,
        related_name="attempts",
        help_text="Immutable published snapshot this attempt runs against.",
    )
    attempt_number = models.PositiveIntegerField(
        help_text=(
            "Submission ordinal within the attempt's scope — per "
            "(project, enrollment) for individual attempts, per "
            "(project, group) for group attempts — assigned under the "
            "project lock."
        )
    )
    submission_key = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="Client idempotency key; blank disables key deduplication.",
    )
    # Canonical ZIP of the validated submission (single .py files are
    # wrapped) in private storage; blank when intake rejected the content.
    archive_object_key = models.CharField(max_length=512, blank=True, default="")
    archive_checksum = models.CharField(max_length=64, blank=True, default="")
    archive_size = models.PositiveIntegerField(default=0)
    # Normalized student requirements.txt lines (blank when absent);
    # instructor-mandated packages are merged from the pinned snapshot.
    requirements_text = models.TextField(blank=True, default="")
    state = models.CharField(max_length=20, choices=State.choices, default=State.PENDING)
    failure_kind = models.CharField(
        max_length=32, choices=FailureKind.choices, null=True, blank=True
    )
    failure_detail = models.TextField(
        blank=True, default="", help_text="Sanitized, bounded failure explanation."
    )
    # ``pip freeze`` output reported by the runner for reproducibility.
    resolved_requirements = models.TextField(blank=True, default="")
    consumes_attempt = models.BooleanField(
        default=True,
        help_text=(
            "Whether this attempt counts toward the learner's attempt "
            "limit/cooldown. Staff retry of a refunded failure clears "
            "this so the retry never consumes an attempt in any state."
        ),
    )
    job = models.ForeignKey(
        "jobs.Job",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Durable execution job; null for intake-rejected attempts.",
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # ADR 0118: staff on-behalf submissions are flagged for learner/staff
    # display; ``late_penalty_exempt`` waives the ADR 0117 penalty for
    # this attempt while the receipt timestamp stays truthful.
    submitted_on_behalf = models.BooleanField(default=False)
    late_penalty_exempt = models.BooleanField(default=False)

    class Meta:
        ordering = ("-submitted_at", "-id")
        constraints = (
            # Attempt ordinals are scoped: individual attempts number per
            # (project, enrollment); group attempts number per
            # (project, group) so every member sees one shared sequence.
            models.UniqueConstraint(
                fields=("project", "enrollment", "attempt_number"),
                condition=Q(group__isnull=True),
                name="uniq_attempt_number_solo",
            ),
            models.UniqueConstraint(
                fields=("project", "group", "attempt_number"),
                condition=Q(group__isnull=False),
                name="uniq_attempt_number_group",
            ),
            # Idempotent replays of the same client key return the
            # original attempt; blank keys never collide. Keys dedupe
            # within the submission scope — per enrollment for solo
            # attempts, per group for group attempts.
            models.UniqueConstraint(
                fields=("project", "enrollment", "submission_key"),
                condition=Q(group__isnull=True) & ~models.Q(submission_key=""),
                name="uniq_attempt_submission_key_solo",
            ),
            models.UniqueConstraint(
                fields=("project", "group", "submission_key"),
                condition=Q(group__isnull=False) & ~models.Q(submission_key=""),
                name="uniq_attempt_submission_key_group",
            ),
            # An in-flight (pending) attempt deduplicates byte-identical
            # resubmissions within its scope; completed/failed attempts
            # may be resubmitted.
            models.UniqueConstraint(
                fields=("project", "enrollment", "archive_checksum"),
                condition=Q(state="pending")
                & Q(group__isnull=True)
                & ~models.Q(archive_checksum=""),
                name="uniq_pending_attempt_checksum_solo",
            ),
            models.UniqueConstraint(
                fields=("project", "group", "archive_checksum"),
                condition=Q(state="pending")
                & Q(group__isnull=False)
                & ~models.Q(archive_checksum=""),
                name="uniq_pending_attempt_checksum_group",
            ),
        )
        indexes = (
            models.Index(fields=("project", "enrollment", "state")),
            models.Index(fields=("enrollment", "project")),
            models.Index(fields=("project", "group")),
        )

    def __str__(self) -> str:
        return f"attempt {self.attempt_number} ({self.project_id}/{self.enrollment_id})"


class TestRun(models.Model):
    """One published test's outcome for one attempt under one version.

    Written once per attempt when the runner returns (P16-02); Phase 17
    regrade runs append new rows pinned to the new ``ProjectVersion``.
    ``details`` holds the bounded per-test result (status, exit code,
    truncated output, per-case outcomes); oversized payloads are
    offloaded to private storage and referenced by ``output_object_key``.
    """

    __test__ = False  # not a pytest test class

    class Status(models.TextChoices):
        PASSED = "passed", _("Passed")
        FAILED = "failed", _("Failed")
        ERROR = "error", _("Error")

    attempt = models.ForeignKey(CodeAttempt, on_delete=models.CASCADE, related_name="runs")
    project_version = models.ForeignKey(
        ProjectVersion, on_delete=models.PROTECT, related_name="test_runs"
    )
    # Snapshot test id (string form of the draft ProjectTest pk).
    test_ref = models.CharField(max_length=64)
    name = models.CharField(max_length=200, blank=True, default="")
    kind = models.CharField(max_length=20, blank=True, default="")
    points = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices)
    score = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text="Points awarded: full points on pass, zero otherwise.",
    )
    details = models.JSONField(
        default=dict, blank=True, help_text="Bounded per-test result from the runner."
    )
    output_object_key = models.CharField(
        max_length=512,
        blank=True,
        default="",
        help_text="Private-storage key when details exceeded the inline bound.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(
                fields=("attempt", "project_version", "test_ref"),
                name="uniq_test_run_per_attempt_version_test",
            ),
        )

    def __str__(self) -> str:
        return f"{self.name or self.test_ref} ({self.status})"


class ProjectRelease(models.Model):
    """Course-wide release event for one project (P17-01, PLAN.md §3).

    Release is permanent-open: once a row exists, every student surface
    for the project may expose post-release results/feedback as they are
    produced, subject to per-test visibility rules. There is no unrelease
    path; a second release request returns the existing row.
    """

    project = models.OneToOneField(CodeProject, on_delete=models.CASCADE, related_name="release")
    released_at = models.DateTimeField()
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"release for {self.project_id}"


class ManualScore(models.Model):
    """One staff-entered score/comment for an attempt + manual criterion.

    Keyed by the criterion's ``stable_key`` (never the mutable draft
    row id) so scores survive criterion renames/reorders and can carry
    forward across published versions (P17-02 regrade). ``criterion_name``
    and ``max_points`` are snapshots taken at write time so student-facing
    documents stay meaningful if the criterion is later edited or
    deleted. A missing row — or a row with ``score=None`` — is *not*
    graded and never counts as zero: an attempt's manual total is
    incomplete until every criterion in the graded version has a score.
    """

    attempt = models.ForeignKey(CodeAttempt, on_delete=models.CASCADE, related_name="manual_scores")
    criterion_key = models.UUIDField(help_text="ManualCriterion.stable_key identity at write time.")
    criterion_name = models.CharField(max_length=200)
    max_points = models.DecimalField(max_digits=8, decimal_places=2)
    score = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Awarded points; null means comment-only/ungraded, never zero.",
    )
    comment = models.TextField(blank=True, default="")
    revision = models.PositiveIntegerField(default=0)
    graded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    last_grader = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    graded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(
                fields=("attempt", "criterion_key"), name="uniq_manual_score_per_criterion"
            ),
            models.CheckConstraint(
                condition=Q(score__isnull=True) | Q(score__gte=0),
                name="manualscore_score_nonneg",
            ),
        )

    def __str__(self) -> str:
        return f"{self.criterion_name} on attempt {self.attempt_id}"


class ManualScoreEntry(models.Model):
    """Append-only audit of one ManualScore save (mirrors GradingResultEntry)."""

    score = models.ForeignKey(ManualScore, on_delete=models.CASCADE, related_name="entries")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    revision = models.PositiveIntegerField()
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"manual score {self.score_id} rev {self.revision} by {self.actor_id}"


class SourceAnnotation(models.Model):
    """A staff text-range annotation on one immutable attempt's source file.

    ``file_path`` is the canonical ZIP member name inside the attempt's
    stored archive; ``start_offset``/``end_offset`` are character offsets
    into the member's UTF-8 decoded text (``end`` exclusive). The
    attempt archive is immutable, so the anchor cannot drift. Deletion is
    a soft delete (``deleted_at``) so the audit trail survives; students
    only ever see non-deleted annotations after course release.
    """

    class Action(models.TextChoices):
        CREATED = "created", _("Created")
        UPDATED = "updated", _("Updated")
        DELETED = "deleted", _("Deleted")

    attempt = models.ForeignKey(CodeAttempt, on_delete=models.CASCADE, related_name="annotations")
    file_path = models.CharField(max_length=500)
    start_offset = models.PositiveIntegerField()
    end_offset = models.PositiveIntegerField()
    body = models.TextField()
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    revision = models.PositiveIntegerField(default=0)
    deleted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("file_path", "start_offset", "id")
        constraints = (
            models.CheckConstraint(
                condition=Q(start_offset__lt=models.F("end_offset")),
                name="sourceannotation_valid_range",
            ),
        )
        indexes = (models.Index(fields=("attempt", "deleted_at")),)

    def __str__(self) -> str:
        return f"annotation on {self.file_path}:{self.start_offset}-{self.end_offset}"


class SourceAnnotationEntry(models.Model):
    """Append-only audit of annotation create/edit/delete.

    ``before``/``after`` carry full row snapshots; ``after`` is null on
    delete. Rows are never updated or deleted by application code.
    """

    annotation = models.ForeignKey(
        SourceAnnotation, on_delete=models.CASCADE, related_name="entries"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    action = models.CharField(max_length=20, choices=SourceAnnotation.Action.choices)
    revision = models.PositiveIntegerField()
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"annotation {self.annotation_id} {self.action} rev {self.revision}"


class ProjectReviewApproval(models.Model):
    """Instructor acknowledgment of an exact project results state (P17-02).

    Mirrors ``grading.ReviewApproval``: binds ``results_revision`` plus a
    snapshot of the per-learner best-attempt selection, totals, and LMS
    destination reviewed at approval time. Every results-relevant
    mutation bumps ``CodeProject.results_revision`` and renders the
    approval stale; export eligibility must be re-established against
    the new revision (PLAN.md §3/Phase 17).
    """

    project = models.ForeignKey(
        CodeProject, on_delete=models.CASCADE, related_name="review_approvals"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    results_revision = models.PositiveIntegerField()
    # Published version number the selection was computed under.
    version = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")


class ProjectExportBatch(models.Model):
    """One explicit staff-approved code-project export run (P17-02, policy-gated per ADR 0136).

    Created only by instructor action against a *current* review
    approval; binds ``results_revision``, the published ``version``, LMS
    destination, and per-student targets at creation so the worker can
    re-verify them before every remote write (ADR 0035/0036 policies,
    same as ``grading.ExportBatch``).
    """

    project = models.ForeignKey(
        CodeProject, on_delete=models.CASCADE, related_name="export_batches"
    )
    approval = models.ForeignKey(
        ProjectReviewApproval, on_delete=models.SET_NULL, null=True, related_name="export_batches"
    )
    job = models.ForeignKey(
        "jobs.Job", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    results_revision = models.PositiveIntegerField()
    version = models.PositiveIntegerField()
    destination = models.JSONField(default=dict)
    reexport = models.BooleanField(
        default=False,
        help_text="Targeted re-export of only the learners marked stale "
        "by post-export regrade resolutions (ADR 0072).",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")


class ProjectExportItem(models.Model):
    """One approved learner total and its remote write outcome (P17-02).

    ``provider_user_id``/``intended_total`` are the immutable approved
    targets captured at batch creation — the worker never recomputes
    them, it only verifies current state still matches. Statuses mirror
    ``grading.ExportItem``: ``SENT`` records dispatch so a worker lost
    mid-request leaves an auditable ambiguous state reconciled to
    ``UNCERTAIN`` rather than blindly rewritten.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        SENT = "sent", _("Sent")
        ACCEPTED = "accepted", _("Accepted")
        FAILED = "failed", _("Failed")
        UNCERTAIN = "uncertain", _("Uncertain")
        NOT_SENT = "not_sent", _("Not sent")

    batch = models.ForeignKey(ProjectExportBatch, on_delete=models.CASCADE, related_name="items")
    attempt = models.ForeignKey(
        CodeAttempt, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    position = models.PositiveIntegerField(default=0)
    student_name = models.CharField(max_length=255)
    provider_user_id = models.CharField(max_length=255)
    intended_total = models.DecimalField(max_digits=8, decimal_places=2)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True, default="")
    needs_reexport = models.BooleanField(
        default=False,
        help_text="This accepted write is stale: a post-export regrade "
        "resolution changed the learner's total (ADR 0072).",
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("batch", "position"), name="uniq_project_export_item_position"
            ),
        )


class ProjectLanguageConfig(models.Model):
    """Superuser-managed availability of a code-project language.

    ``name`` must match a registered ``ProjectLanguage`` adapter
    (``apps.projects.languages``); the admin validates this so a row can
    never name a language with no implementation. ``enabled=False``
    hides the language from *new* project creation and from language
    changes on existing projects — projects already on it keep it and
    their pinned versions/attempts keep resolving it. ``label``
    overrides the registry's display label when set.
    """

    name = models.CharField(
        max_length=32,
        unique=True,
        help_text="Registry key, e.g. 'python'.",
    )
    label = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Display label override; blank uses the language adapter's label.",
    )
    enabled = models.BooleanField(
        default=True,
        help_text="Offer this language when creating new code projects.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)
        verbose_name = "project language"
        verbose_name_plural = "project languages"

    def __str__(self) -> str:
        return f"{self.name} ({'enabled' if self.enabled else 'disabled'})"


class ProjectRegradeRequest(models.Model):
    """Learner dispute of one automated test or manual criterion on a
    code-project attempt (Phase 19, ADR 0071).

    Targets are per-attempt items: ``target_kind`` selects an automated
    ``test`` (``target_ref`` = the version snapshot's ``test_ref``) or a
    ``criterion`` (``target_ref`` = the criterion ``stable_key``). The
    request pins the ``version`` whose results the learner saw at
    filing; staff resolve against current state — the project's active
    published version's results — or deny as moot. Group attempts share
    one request per item across all members (ADR 0064).

    Lifecycle ``pending → upheld | adjusted | denied``; at most one
    ``pending`` request per (attempt, target), enforced by a partial
    unique constraint; any resolved request may be re-disputed as a
    new request linked through ``previous``. Criterion ``adjusted``
    resolutions re-save the ``ManualScore`` through the audited
    ``upsert_manual_score`` path; test ``adjusted``/``upheld``
    resolutions require the forced re-execution machinery (P19-03) —
    there is never a manual override of automated scores.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        UPHELD = "upheld", _("Upheld")
        ADJUSTED = "adjusted", _("Adjusted")
        DENIED = "denied", _("Denied")

    class TargetKind(models.TextChoices):
        TEST = "test", _("Automated test")
        CRITERION = "criterion", _("Manual criterion")

    project = models.ForeignKey(
        CodeProject, on_delete=models.CASCADE, related_name="regrade_requests"
    )
    attempt = models.ForeignKey(
        CodeAttempt, on_delete=models.CASCADE, related_name="regrade_requests"
    )
    # The learner enrollment that filed (for group attempts any current
    # member may file on the shared attempt — ADR 0064).
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.CASCADE, related_name="project_regrade_requests"
    )
    filed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    version = models.ForeignKey(
        ProjectVersion,
        on_delete=models.PROTECT,
        related_name="regrade_requests",
        help_text="Results version the learner saw at filing.",
    )
    target_kind = models.CharField(max_length=20, choices=TargetKind.choices)
    # ``test_ref`` for tests, ``str(stable_key)`` for criteria — the same
    # opaque item identity the learner's results document exposes.
    target_ref = models.CharField(max_length=64)
    previous = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="redisputes",
    )
    reason = models.TextField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    resolution_note = models.TextField(blank=True, default="")
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    # Latest forced re-execution JobItem triggered by a ``reexecute``
    # resolution attempt (P19-03). Points at the most recent trigger so
    # staff see live progress and re-triggers are allowed once it is
    # terminal; ``null`` while a trigger waits on the env build.
    rerun_item = models.ForeignKey(
        "jobs.JobItem",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        constraints = (
            models.UniqueConstraint(
                fields=("attempt", "target_kind", "target_ref"),
                condition=Q(status="pending"),
                name="unique_open_project_regrade_request",
            ),
        )
        indexes = (
            models.Index(fields=("project", "status")),
            models.Index(fields=("attempt", "target_kind", "target_ref")),
        )

    def __str__(self) -> str:
        return f"project regrade request {self.pk} ({self.status})"


class ProjectRegradeRequestEvent(models.Model):
    """Append-only history entry for one project regrade request.

    ``filed`` records the learner's dispute (reason + target snapshot);
    ``rerun`` records a staff ``reexecute`` resolution attempt — the
    note, triggering actor, and a snapshot of every prior ``TestRun``
    outcome for the attempt under the version about to be re-run, so
    ``update_or_create`` persistence never silently loses them (P19-03);
    ``resolved`` records the staff outcome, note, and — for criterion
    ``adjusted`` resolutions — the manual-score before/after produced by
    the audited upsert path, or for test disputes the re-run's
    before/after disputed score. Rows are never updated or deleted.
    """

    class Kind(models.TextChoices):
        FILED = "filed", _("Filed")
        RESOLVED = "resolved", _("Resolved")
        RERUN = "rerun", _("Re-run requested")

    request = models.ForeignKey(
        ProjectRegradeRequest, on_delete=models.CASCADE, related_name="events"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.kind} on request {self.request_id}"


class ProjectSyncPrompt(models.Model):
    """A pending LMS-metadata change awaiting a staff decision (ADR 0075).

    Course metadata sync compares each provider assignment against the
    stored ``lms.Assignment`` row; when a field that maps to a code-project
    setting changes, one prompt per ``(project, field)`` is surfaced on the
    course's code-projects page. ``provider_value`` snapshots the latest
    provider value last surfaced or decided — a later sync only re-opens a
    decided prompt when the provider value differs from that snapshot, so a
    dismissed change is not re-asked until LMS changes again.

    ``open_at``/``due_at`` prompts offer an explicit "match the LMS" apply;
    ``points_possible`` is a warning only (LMS points drive the publish
    total check, which the instructor resolves on the project page).
    """

    class Field(models.TextChoices):
        OPEN_AT = "open_at", _("Open date")
        DUE_AT = "due_at", _("Due date")
        POINTS_POSSIBLE = "points_possible", _("Points")

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        ACCEPTED = "accepted", _("Accepted")
        DISMISSED = "dismissed", _("Dismissed")

    project = models.ForeignKey(CodeProject, on_delete=models.CASCADE, related_name="sync_prompts")
    field = models.CharField(max_length=20, choices=Field.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    # JSON-encoded provider values: ISO-8601 strings for datetimes,
    # decimal strings for points, null when the provider clears the value.
    provider_value = models.JSONField(null=True, blank=True)
    previous_provider_value = models.JSONField(null=True, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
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
            models.UniqueConstraint(
                fields=("project", "field"), name="uniq_project_sync_prompt_field"
            ),
        )

    def __str__(self) -> str:
        return f"{self.field} sync prompt for project {self.project_id} ({self.status})"
