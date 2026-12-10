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


class SubmissionFormat(models.TextChoices):
    """How learner PDFs relate to a fixed form (ADR 0119, M9).

    ``variable`` is the original M7 behavior: arbitrary learner PDFs
    with per-attempt page selection. ``fixed`` requires every upload to
    match an instructor-supplied template's page count and per-page
    dimensions; question regions are marked once on the template.
    Chosen at creation and immutable thereafter.
    """

    VARIABLE = "variable", "Variable length"
    FIXED = "fixed", "Fixed length"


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
            "rejected unless late submissions are enabled; grading/"
            "review/export are never blocked by it."
        ),
    )
    # Late submissions (ADR 0117): only meaningful with an effective due.
    allow_late_submissions = models.BooleanField(
        default=False,
        help_text=(
            "Accept uploads past the effective due until "
            "late_cutoff_at (or indefinitely when unset); the active "
            "version's receipt time drives late_penalty."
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
    submission_format = models.CharField(
        max_length=10,
        choices=SubmissionFormat.choices,
        default=SubmissionFormat.VARIABLE,
        help_text=(
            "variable: arbitrary learner PDFs with page selection; "
            "fixed: uploads must match the template's page geometry "
            "(ADR 0119). Set at creation; immutable."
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
                condition=Q(late_cutoff_at__isnull=True)
                | Q(due_at__isnull=True)
                | Q(late_cutoff_at__gt=models.F("due_at")),
                name="pdfassignment_late_cutoff_after_due",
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


class PdfTemplateRevision(models.Model):
    """One immutable snapshot of a fixed-length template's setup.

    Same region contract as exam ``TemplateRevision`` — ``regions`` is a
    JSON list of ``{kind, page, rect[, question_id]}`` entries with
    ``rect`` normalized (0-1, origin top-left) — restricted to
    ``kind="question"`` regions; there are no name/ID/marker regions
    (ADR 0119). ``page_dimensions`` records each page's MediaBox size
    in points so normalized regions map to pixels deterministically and
    uploads can be validated for geometry.
    """

    template = models.ForeignKey(
        "pdfassignments.PdfTemplate", on_delete=models.CASCADE, related_name="revisions"
    )
    revision = models.PositiveIntegerField()
    object_key = models.CharField(max_length=512)
    sha256 = models.CharField(max_length=64)
    page_count = models.PositiveIntegerField()
    page_dimensions = models.JSONField(default=list)
    regions = models.JSONField(default=list)
    settings = models.JSONField(default=dict)
    processing_version = models.CharField(max_length=64, default="m9-p30")
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-revision",)
        constraints = (
            models.UniqueConstraint(
                fields=("template", "revision"), name="unique_pdf_template_rev"
            ),
        )

    def __str__(self) -> str:
        return f"PDF template revision {self.revision}"


class PdfTemplate(models.Model):
    """Fixed-length template configuration for one PDF assignment."""

    pdf = models.OneToOneField(PdfAssignment, on_delete=models.CASCADE, related_name="template")
    current_revision = models.ForeignKey(
        PdfTemplateRevision,
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        blank=True,
    )
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"PDF template for {self.pdf_id}"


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


class PdfAssignmentGradeRelease(models.Model):
    """Course-wide grade release for one PDF assignment (ADR 0115).

    Mirrors ``grading.ExamGradeRelease``/``projects.ProjectRelease``:
    once a row exists, approved learners may read their own
    per-question results, rubric selections, and feedback for this
    assignment, and the release is permanent-open — later grading
    changes become visible as produced. There is no unrelease path; a
    second release request returns the existing row. Independent of LMS
    export: releasing does not write grades to the LMS.
    """

    pdf_assignment = models.OneToOneField(
        PdfAssignment, on_delete=models.CASCADE, related_name="grade_release"
    )
    released_at = models.DateTimeField()
    released_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")

    def __str__(self) -> str:
        return f"grade release for pdf assignment {self.pdf_assignment_id}"


class PdfAssignmentRegradeRequest(models.Model):
    """Learner dispute of one released PDF-assignment item (ADR 0115).

    Mirrors ``grading.ExamRegradeRequest``: targets one leaf ``Question``
    on the learner's submission; the ``version`` FK pins the active
    attempt at filing. ``submission`` carries the graded subject — an
    individual enrollment or a shared ``submission_group`` — while
    ``enrollment`` records the *filing* learner (approved learners always
    hold a roster enrollment; for group work any current member may
    file). At most one ``pending`` request exists per (submission,
    question); any resolved request may be re-disputed as a new request
    linked through ``previous``.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        UPHELD = "upheld", "Upheld"
        ADJUSTED = "adjusted", "Adjusted"
        DENIED = "denied", "Denied"

    pdf_assignment = models.ForeignKey(
        PdfAssignment, on_delete=models.CASCADE, related_name="regrade_requests"
    )
    submission = models.ForeignKey(
        "lms.Submission", on_delete=models.CASCADE, related_name="pdf_regrade_requests"
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.CASCADE, related_name="pdf_regrade_requests"
    )
    version = models.ForeignKey(
        "lms.SubmissionVersion",
        on_delete=models.CASCADE,
        related_name="pdf_regrade_requests",
    )
    question = models.ForeignKey(
        "assignments.Question",
        on_delete=models.CASCADE,
        related_name="pdf_regrade_requests",
    )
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
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        constraints = (
            models.UniqueConstraint(
                fields=("submission", "question"),
                condition=models.Q(status="pending"),
                name="unique_open_pdf_regrade_request",
            ),
        )

    def __str__(self) -> str:
        return f"pdf regrade request {self.pk} ({self.status})"


class PdfAssignmentRegradeRequestEvent(models.Model):
    """Append-only history entry for one PDF-assignment regrade request.

    Same shape as ``grading.ExamRegradeRequestEvent``: ``filed`` records
    the learner's dispute (reason snapshot); ``resolved`` records the
    staff outcome, note, and — for ``adjusted`` resolutions — the score
    before/after produced by the transactional save path. Rows are never
    updated or deleted by application code.
    """

    class Kind(models.TextChoices):
        FILED = "filed", "Filed"
        RESOLVED = "resolved", "Resolved"

    request = models.ForeignKey(
        PdfAssignmentRegradeRequest, on_delete=models.CASCADE, related_name="events"
    )
    actor = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, related_name="+"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.kind} on pdf regrade request {self.request_id}"
