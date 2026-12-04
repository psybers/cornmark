"""Direct-upload PDF assignment domain models (P20-01, PLAN.md M7).

A ``PdfAssignment`` is a thin profile on ``lms.Assignment`` — the same
linked-LMS-assignment pattern as ``CodeProject`` and ``Quiz`` —
carrying the assignment-specific settings PDF submissions need:
optional open/due overrides resolved against the LMS-cached window,
optional group submissions, a staff-authored description, and a
draft/published lifecycle that gates learner visibility (ADR 0098).
The outline/rubric configuration, grading, review, and export
machinery is reused unchanged from the exam pipeline (ADR 0073).

``PdfAssignmentGroup``/``PdfAssignmentGroupMember`` mirror the ADR 0064
code-project group rules scoped to this assignment (P20-02).
"""

from datetime import datetime

from django.db import models
from django.db.models import Q


class PdfAssignment(models.Model):
    """One PDF assignment per linked LMS assignment, scoped to a course.

    ``open_at``/``due_at`` are *overrides*: null means inherit the
    LMS assignment's cached ``unlock_at``/``due_at``. There is no
    way to express "no window" when the LMS supplies one — clearing an
    override returns to the provider value.

    ``revision`` is a monotonic counter bumped by every config
    mutation; API mutations may supply ``expected_revision`` for
    compare-and-swap conflict detection (same pattern as
    ``CodeProject.revision``). ``results_revision`` is a separate
    counter bumped by membership and grading-relevant changes so
    review/export currency checks are not invalidated by routine
    config edits (same split as ``CodeProject.results_revision``).

    ``state`` gates learner visibility (ADR 0098): only ``published``
    assignments appear in learner lists and accept group/upload/selection
    writes. ``publish_pdf_assignment``/``unpublish_pdf_assignment`` flip
    the state under the revision CAS; unpublish is refused once
    submission work exists (quiz-attempt parity — published work is
    part of the attempt contract).
    """

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    course = models.ForeignKey(
        "courses.Course", on_delete=models.CASCADE, related_name="pdf_assignments"
    )
    # PDF assignments link to an *existing* LMS assignment (PLAN.md
    # §3); the one-to-one also guarantees a single profile per LMS
    # assignment.
    assignment = models.OneToOneField(
        "lms.Assignment",
        on_delete=models.CASCADE,
        related_name="pdf_assignment",
        help_text="Existing LMS assignment this profile grades into; never created here.",
    )
    open_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Optional availability override; null inherits the LMS "
            "assignment's unlock_at. Submissions before the effective "
            "open are rejected."
        ),
    )
    due_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Optional deadline override; null inherits the LMS "
            "assignment's due_at. Uploads after the effective due are "
            "rejected; grading/review/export are never blocked by it."
        ),
    )
    group_submissions = models.BooleanField(
        default=False,
        help_text=(
            "Allow learners to form submission groups; a group "
            "submission is shared by all members (ADR 0064 parity)."
        ),
    )
    group_max_size = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Maximum members per group (including the submitting "
            "learner); required (>= 2) while group_submissions is enabled."
        ),
    )
    description = models.TextField(
        blank=True,
        default="",
        help_text=("Markdown description shown to approved learners on the assignment page."),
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
                name="pdfassignment_due_after_open",
            ),
            models.CheckConstraint(
                condition=Q(group_submissions=False)
                | (Q(group_max_size__isnull=False) & Q(group_max_size__gte=2)),
                name="pdfassignment_group_size_when_enabled",
            ),
        )

    def __str__(self) -> str:
        return f"{self.assignment.name} PDF assignment ({self.course.name})"

    def effective_window(self) -> tuple[datetime | None, datetime | None]:
        """Resolved (open_at, due_at): override when set, else LMS cache."""
        return (
            self.open_at if self.open_at is not None else self.assignment.unlock_at,
            self.due_at if self.due_at is not None else self.assignment.due_at,
        )


class PdfAssignmentGroup(models.Model):
    """One learner-formed submission group within a PDF assignment.

    Groups are per-assignment (ADR 0064 parity): a learner may belong to
    a different group in each assignment. Membership lives in
    ``PdfAssignmentGroupMember`` and may change at any time — submission
    versions pin their ``submission_group`` reference, so a group's
    submission history follows the group, not the current roster.
    Groups are never hard-deleted once submissions reference them;
    emptying the last member leaves the row so those submissions stay
    attributed.
    """

    pdf_assignment = models.ForeignKey(
        PdfAssignment, on_delete=models.CASCADE, related_name="submission_groups"
    )
    created_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"group {self.pk} ({self.pdf_assignment_id})"


class PdfAssignmentGroupMember(models.Model):
    """One roster enrollment's membership in a ``PdfAssignmentGroup``.

    ``pdf_assignment`` is denormalized from ``group.pdf_assignment`` so
    the ``(pdf_assignment, enrollment)`` uniqueness — a learner belongs
    to at most one group per assignment — is a plain database
    constraint; services always set it from the group's assignment.
    Members are roster ``Enrollment`` rows, not login users: learners
    without an approved registration may be added but cannot sign in
    to see group work.
    """

    group = models.ForeignKey(PdfAssignmentGroup, on_delete=models.CASCADE, related_name="members")
    pdf_assignment = models.ForeignKey(
        PdfAssignment, on_delete=models.CASCADE, related_name="group_memberships"
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment",
        on_delete=models.CASCADE,
        related_name="pdf_assignment_group_memberships",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(fields=("group", "enrollment"), name="uniq_pdf_group_member"),
            models.UniqueConstraint(
                fields=("pdf_assignment", "enrollment"), name="uniq_pdf_assignment_group_member"
            ),
        )
        indexes = (models.Index(fields=("pdf_assignment", "enrollment")),)

    def __str__(self) -> str:
        return f"{self.enrollment_id} in group {self.group_id}"


class PdfAssignmentExtension(models.Model):
    """One instructor-managed due-date extension for a submission scope.

    Targets mirror the ADR 0064 submission scopes: a roster
    ``Enrollment`` for individual work or a ``PdfAssignmentGroup`` for
    grouped work — exactly one must be set. ``extended_due_at`` is an
    absolute deadline: the later of the assignment's effective due and
    this value wins, so an extension can never shorten the schedule
    (ADR 0114). Unlike ``ProjectExtension`` there is no attempt grant —
    PDF assignments accept unlimited resubmissions until the deadline.
    """

    class TargetKind(models.TextChoices):
        STUDENT = "student", "Student"
        GROUP = "group", "Group"

    pdf_assignment = models.ForeignKey(
        PdfAssignment, on_delete=models.CASCADE, related_name="extensions"
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="pdf_assignment_extensions",
    )
    group = models.ForeignKey(
        PdfAssignmentGroup,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="extensions",
    )
    extended_due_at = models.DateTimeField(
        help_text="Absolute deadline override for this submission scope.",
    )
    created_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("pdf_assignment_id", "id")
        constraints = (
            models.CheckConstraint(
                condition=(
                    Q(enrollment__isnull=False, group__isnull=True)
                    | Q(enrollment__isnull=True, group__isnull=False)
                ),
                name="pdfextension_one_target",
            ),
            models.UniqueConstraint(
                fields=("pdf_assignment", "enrollment"),
                condition=Q(enrollment__isnull=False),
                name="uniq_pdf_extension_enrollment",
            ),
            models.UniqueConstraint(
                fields=("pdf_assignment", "group"),
                condition=Q(group__isnull=False),
                name="uniq_pdf_extension_group",
            ),
        )

    def __str__(self) -> str:
        return f"PdfAssignmentExtension {self.pk} ({self.pdf_assignment_id})"


class QuestionPageSelection(models.Model):
    """Current ordered page selection for one (attempt, leaf question).

    ADR 0074 / PLAN.md Phase 22: learners pick which pages of their
    uploaded PDF answer each outline leaf question; staff may override.
    Selections are display metadata only — no scoring, review,
    statistics, or export path reads them, and every page of the PDF
    remains reachable in the grading view regardless of selection.

    Keyed to the immutable ``SubmissionVersion`` (not the logical
    submission or a grading result) so each resubmission keeps its own
    selections as history. ``pages`` is an ordered list of 1-based page
    numbers; an empty list means "whole document" (the default when no
    row exists — the row is still written so the audit trail records
    the explicit choice).
    """

    version = models.ForeignKey(
        "lms.SubmissionVersion", on_delete=models.CASCADE, related_name="page_selections"
    )
    question = models.ForeignKey(
        "assignments.Question", on_delete=models.CASCADE, related_name="page_selections"
    )
    pages = models.JSONField(default=list)
    updated_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("question_id", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("version", "question"), name="uniq_version_question_selection"
            ),
        )

    def __str__(self) -> str:
        return f"version {self.version_id} question {self.question_id} pages {self.pages}"


class PageSelectionEntry(models.Model):
    """Append-only audit of one page-selection change (ADR 0074).

    ``before``/``after`` snapshot the ordered page lists (``before`` is
    null on first selection); ``source`` distinguishes the learner
    writer from the staff override. Rows are never updated or deleted
    by application code.

    The question is recorded as an immutable id + title snapshot rather
    than a foreign key: outline edits may delete leaf questions, and the
    audit trail must survive that (the current-state
    ``QuestionPageSelection`` may cascade with its question).
    """

    class Source(models.TextChoices):
        STUDENT = "student", "Student"
        STAFF = "staff", "Staff"

    version = models.ForeignKey(
        "lms.SubmissionVersion", on_delete=models.CASCADE, related_name="page_selection_entries"
    )
    question_id = models.PositiveIntegerField()
    question_title = models.CharField(max_length=200)
    actor = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    source = models.CharField(max_length=10, choices=Source.choices)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        indexes = (models.Index(fields=("version", "question_id")),)

    def __str__(self) -> str:
        return f"selection entry v{self.version_id} q{self.question_id} by {self.actor_id}"
