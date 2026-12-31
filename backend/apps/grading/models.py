"""Grading persistence models (P06-01, PLAN.md §3).

``GradingResult`` is the single current result per (submission version,
question); ``GradingResultItem`` links it to the selected rubric entries;
``GradingResultEntry`` is the append-only audit of every save. The
transactional save path — expected-revision compare-and-swap, atomic
input/score/audit writes, and the first-save configuration lock — is
P06-02 scope; these models fix the authoritative storage shape now so
scoring services and API contracts build on it.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _


class GradingResult(models.Model):
    """Current per-(version, question) grading state.

    ``score`` is always the server-computed authoritative Decimal —
    clients never submit scores. Every persisted result is ``graded``
    on save (PLAN.md invariant 7): a graded result may legitimately
    carry score 0.00. ``graded_at`` records the first save. ``revision``
    is the optimistic-concurrency counter P06-02 checks against the
    client's ``expected_revision``. ``draft`` remains a readable legacy
    state only — no write path produces it.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        GRADED = "graded", _("Graded")

    version = models.ForeignKey(
        "lms.SubmissionVersion", on_delete=models.CASCADE, related_name="grading_results"
    )
    question = models.ForeignKey(
        "assignments.Question", on_delete=models.CASCADE, related_name="grading_results"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.GRADED)
    manual_score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    adjustment = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    comment = models.TextField(blank=True, default="")
    score = models.DecimalField(max_digits=8, decimal_places=2)
    revision = models.PositiveIntegerField(default=0)
    first_grader = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    last_grader = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    graded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    selected_items = models.ManyToManyField(
        "assignments.RubricEntry",
        through="GradingResultItem",
        related_name="grading_results",
    )

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(
                fields=("version", "question"), name="unique_result_version_question"
            ),
        )

    def __str__(self) -> str:
        return f"{self.version_id}/{self.question_id} ({self.status} {self.score})"


class GradingResultItem(models.Model):
    """Join row: a rubric entry selected on a grading result.

    Entries must belong to the result's question — enforced by the
    scoring service at write time (a DB check cannot span the result's
    question FK cheaply).
    """

    result = models.ForeignKey(GradingResult, on_delete=models.CASCADE)
    entry = models.ForeignKey(
        "assignments.RubricEntry", on_delete=models.CASCADE, related_name="result_items"
    )

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("result", "entry"), name="unique_result_entry"),
        )


class GradingResultEntry(models.Model):
    """Append-only audit of one result save (PLAN.md §3).

    ``before``/``after`` carry value snapshots (inputs, computed score,
    status, revision); ``before`` is null on creation. Rows are never
    updated or deleted by application code.
    """

    result = models.ForeignKey(GradingResult, on_delete=models.CASCADE, related_name="entries")
    actor = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True)
    revision = models.PositiveIntegerField()
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"result {self.result_id} rev {self.revision} by {self.actor_id}"


class GradingClaim(models.Model):
    """Time-limited soft coordination claim for one grading cell.

    Claims are advisory work distribution only: they never authorize,
    block, or lock grading writes. Multiple users may hold claims on
    the same (version, question) when they navigate there directly;
    ``next_ungraded`` uses active claims by other users to avoid
    assigning the same cell again. A claimant's row is renewed in place
    and expires quickly when the grading workspace stops heartbeating;
    claims for a question are discarded once every applicable gradable
    answer for that question is graded.
    """

    user = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="grading_claims"
    )
    version = models.ForeignKey(
        "lms.SubmissionVersion", on_delete=models.CASCADE, related_name="grading_claims"
    )
    question = models.ForeignKey(
        "assignments.Question", on_delete=models.CASCADE, related_name="grading_claims"
    )
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(
                fields=("user", "version", "question"), name="unique_grading_claim_user_cell"
            ),
        )
        indexes = (
            models.Index(
                fields=("version", "question", "expires_at"), name="grading_claim_cell_expiry"
            ),
            models.Index(fields=("expires_at",), name="grading_claim_expiry"),
        )

    def __str__(self) -> str:
        return f"claim {self.version_id}/{self.question_id} by {self.user_id}"


class ViewerState(models.Model):
    """Per-user saved grading view (PLAN.md §3 ViewerState, P07-01).

    One row per (user, submission version, question): the last
    explicitly saved file/page/zoom plus a normalized viewport anchor
    so the same region is restored across viewport sizes. Rotation is
    deliberately NOT here — it is per user+file (ViewerRotation).
    """

    user = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="viewer_states"
    )
    version = models.ForeignKey(
        "lms.SubmissionVersion", on_delete=models.CASCADE, related_name="viewer_states"
    )
    question = models.ForeignKey(
        "assignments.Question", on_delete=models.CASCADE, related_name="viewer_states"
    )
    file = models.ForeignKey(
        "lms.SubmissionFile",
        on_delete=models.CASCADE,
        related_name="viewer_states",
    )
    page = models.PositiveIntegerField(default=1)
    zoom = models.DecimalField(max_digits=5, decimal_places=2, default=1)
    # Normalized viewport anchor (0..1 of the rendered page) restored
    # proportionally regardless of pane size.
    anchor_x = models.DecimalField(max_digits=5, decimal_places=4, default=0.5)
    anchor_y = models.DecimalField(max_digits=5, decimal_places=4, default=0.5)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("user", "version", "question"), name="unique_viewer_state"
            ),
        )


class ViewerRotation(models.Model):
    """Per-user PDF rotation preference for one file (P07-01).

    Rotation is a viewing preference only — it never modifies the
    stored PDF or other users' views.
    """

    user = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="viewer_rotations"
    )
    file = models.ForeignKey(
        "lms.SubmissionFile", on_delete=models.CASCADE, related_name="viewer_rotations"
    )
    rotation = models.PositiveSmallIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("user", "file"), name="unique_viewer_rotation"),
        )


class SavedComment(models.Model):
    """Reusable grading-comment suggestion (PLAN.md §3, P07-02).

    One row per (course, question, author, text); ``usage_count`` counts
    the distinct submission versions the comment was saved on (tracked by
    ``SavedCommentUsage`` rows) and ``last_used_at`` records the most
    recent save. Suggestions
    are course-authorized: any course member may read them for questions
    in that course.
    """

    course = models.ForeignKey(
        "courses.Course", on_delete=models.CASCADE, related_name="saved_comments"
    )
    question = models.ForeignKey(
        "assignments.Question", on_delete=models.CASCADE, related_name="saved_comments"
    )
    author = models.ForeignKey(
        "accounts.User", on_delete=models.CASCADE, related_name="saved_comments"
    )
    text = models.TextField()
    usage_count = models.PositiveIntegerField(default=1)
    last_used_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=("course", "question", "author", "text"),
                name="unique_saved_comment",
            ),
        )
        ordering = ("-last_used_at",)


class SavedCommentUsage(models.Model):
    """One row per (saved comment, submission version) pair (P07-02).

    ``SavedComment.usage_count`` counts distinct submissions the comment
    was used on, not raw saves: re-saving the same comment on the same
    version does not create a new row here.
    """

    comment = models.ForeignKey(SavedComment, on_delete=models.CASCADE, related_name="uses")
    version = models.ForeignKey("lms.SubmissionVersion", on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(fields=("comment", "version"), name="unique_saved_comment_use"),
        )


class ReviewApproval(models.Model):
    """Instructor acknowledgment of an exact review state (P09-02).

    Binds to ``Assignment.grading_revision`` at approval time plus a
    snapshot of the reviewed students, totals, and eligibility counts.
    Every grading-relevant mutation — result saves, attempt
    acknowledgment/exclusion, identity corrections, and new scan
    batches — bumps that revision and renders the approval stale.
    Read-only review remains available; export eligibility must be
    re-established against the new revision (PLAN.md §3/§6 Phase 9).
    """

    assignment = models.ForeignKey(
        "lms.Assignment", on_delete=models.CASCADE, related_name="review_approvals"
    )
    approved_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, related_name="+"
    )
    grading_revision = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")


class ExportBatch(models.Model):
    """One explicit staff-approved grade export run (P09-04, policy-gated per ADR 0136).

    Created only by instructor action against a *current* review
    approval; binds the ``grading_revision``, LMS destination, and
    per-student targets at creation so the worker can re-verify them
    before every remote write (ADR 0036). ``job`` links the persisted
    Celery execution; per-student outcomes live on ``ExportItem``.
    """

    assignment = models.ForeignKey(
        "lms.Assignment", on_delete=models.CASCADE, related_name="export_batches"
    )
    approval = models.ForeignKey(
        ReviewApproval, on_delete=models.SET_NULL, null=True, related_name="export_batches"
    )
    job = models.ForeignKey(
        "jobs.Job", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    requested_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    grading_revision = models.PositiveIntegerField()
    destination = models.JSONField(default=dict)
    reexport = models.BooleanField(
        default=False,
        help_text="Targeted re-export of only the students marked stale "
        "by post-export regrade resolutions (ADR 0072).",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")


class ExportItem(models.Model):
    """One approved student/score target and its remote outcome.

    ``provider_user_id``/``intended_total`` are the immutable approved
    targets captured at batch creation — the worker never recomputes
    them, it only verifies current state still matches (ADR 0035/0036).
    ``SENT`` records that the remote request was dispatched; a worker
    lost between send and response leaves the item ``SENT``, which a
    later delivery reconciles to ``UNCERTAIN`` rather than rewriting.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        SENT = "sent", _("Sent")
        ACCEPTED = "accepted", _("Accepted")
        FAILED = "failed", _("Failed")
        UNCERTAIN = "uncertain", _("Uncertain")
        NOT_SENT = "not_sent", _("Not sent")

    batch = models.ForeignKey(ExportBatch, on_delete=models.CASCADE, related_name="items")
    submission = models.ForeignKey(
        "lms.Submission", on_delete=models.SET_NULL, null=True, related_name="export_items"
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
        "resolution changed the student's total (ADR 0072).",
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("batch", "position"), name="unique_export_item_position"
            ),
        )


class ExamGradeRelease(models.Model):
    """Course-wide grade release for one exam-mapped assignment.

    Mirrors ``projects.ProjectRelease`` (ADR 0070): once a row exists,
    approved learners may read their own per-question results, rubric
    selections, and feedback for that exam, and the release is
    permanent-open — later grading changes become visible as produced.
    There is no unrelease path; a second release request returns the
    existing row. Independent of LMS export: releasing does not
    write grades to the LMS.
    """

    assignment = models.OneToOneField(
        "lms.Assignment", on_delete=models.CASCADE, related_name="grade_release"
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
        return f"grade release for assignment {self.assignment_id}"


class ExamRegradeRequest(models.Model):
    """Learner dispute of one released exam item (Phase 19, ADR 0071).

    Targets one leaf ``Question`` on the learner's submission; the
    ``version`` FK pins the active acknowledged submission version at
    filing. The request stays open if that target is later superseded —
    staff resolve against current state or deny it as moot. At most one
    ``pending`` request exists per (submission, question), enforced by
    a partial unique constraint; any resolved request may be re-disputed
    as a new request linked through ``previous``.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        UPHELD = "upheld", _("Upheld")
        ADJUSTED = "adjusted", _("Adjusted")
        DENIED = "denied", _("Denied")

    assignment = models.ForeignKey(
        "lms.Assignment", on_delete=models.CASCADE, related_name="exam_regrade_requests"
    )
    submission = models.ForeignKey(
        "lms.Submission", on_delete=models.CASCADE, related_name="exam_regrade_requests"
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.CASCADE, related_name="exam_regrade_requests"
    )
    version = models.ForeignKey(
        "lms.SubmissionVersion", on_delete=models.CASCADE, related_name="exam_regrade_requests"
    )
    question = models.ForeignKey(
        "assignments.Question",
        on_delete=models.CASCADE,
        related_name="exam_regrade_requests",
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
                name="unique_open_exam_regrade_request",
            ),
        )

    def __str__(self) -> str:
        return f"regrade request {self.pk} ({self.status})"


class ExamRegradeRequestEvent(models.Model):
    """Append-only history entry for one exam regrade request.

    ``filed`` records the learner's dispute (reason snapshot); ``resolved``
    records the staff outcome, note, and — for ``adjusted`` resolutions —
    the score before/after produced by the transactional save path.
    Rows are never updated or deleted by application code.
    """

    class Kind(models.TextChoices):
        FILED = "filed", _("Filed")
        RESOLVED = "resolved", _("Resolved")

    request = models.ForeignKey(ExamRegradeRequest, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, related_name="+"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.kind} on request {self.request_id}"
