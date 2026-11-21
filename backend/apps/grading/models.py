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
    clients never submit scores. ``draft`` and ``graded`` are explicit
    states (PLAN.md invariant 7): a graded result may legitimately carry
    score 0.00, which is distinct from an ungraded draft. ``revision``
    is the optimistic-concurrency counter P06-02 checks against the
    client's ``expected_revision``.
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
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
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

    One row per (course, question, author, text); each result save with a
    non-empty comment bumps ``usage_count``/``last_used_at``. Suggestions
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
