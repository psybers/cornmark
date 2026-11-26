"""Similar-answer grouping models (P12-01, PLAN.md §3/Phase 12).

An ``AnswerGroupRun`` is one analysis scoped to an assignment and a
single leaf question. It pins everything that determines its output —
the answer kind/recognizer configuration, the template revision and
marked question region, and the processing/engine versions — so results
stay interpretable and staleness is detectable.

``AnswerRecognition`` is the per-answer accounting record: every answer
in the run's universe lands in exactly one of the six states
(``GROUPED``/``UNGROUPED``/``BLANK``/``UNREADABLE``/``UNSUPPORTED``/
``FAILED``) exactly once per run. ``AnswerGroup``/``AnswerGroupMember``
hold the proposed (machine) or reviewed (manual) group structure;
membership is unique per answer per run so an answer can never sit in
two groups.

Question regions are answer evidence only — identity crops are never
accessed by this pipeline (contract §10).
"""

from django.conf import settings as django_settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class AnswerKind(models.TextChoices):
    MULTIPLE_CHOICE = "multiple_choice", _("Multiple choice")
    SHORT_ANSWER = "short_answer", _("Short answer")


class CasePolicy(models.TextChoices):
    FOLD = "fold", _("Case-insensitive")
    PRESERVE = "preserve", _("Case-sensitive")


class AnswerStatus(models.TextChoices):
    """The six exactly-once per-run answer states (contract §3)."""

    GROUPED = "grouped", _("Grouped")
    UNGROUPED = "ungrouped", _("Ungrouped")
    BLANK = "blank", _("Blank")
    UNREADABLE = "unreadable", _("Unreadable")
    UNSUPPORTED = "unsupported", _("Unsupported")
    FAILED = "failed", _("Failed")


class RunStatus(models.TextChoices):
    QUEUED = "queued", _("Queued")
    RUNNING = "running", _("Running")
    SUCCEEDED = "succeeded", _("Succeeded")
    FAILED = "failed", _("Failed")
    CANCELLED = "cancelled", _("Cancelled")


class GroupOrigin(models.TextChoices):
    MACHINE = "machine", _("Machine-proposed")
    MANUAL = "manual", _("Manual")


class AnswerQuestionConfig(models.Model):
    """Per-leaf-question answer-grouping configuration (contract §8).

    Lives with the exam's question data; a run snapshots these values
    into its pins, and any later edit marks affected runs stale.
    ``options`` is the ordered list of choice identifiers for
    ``multiple_choice`` questions (e.g. ``["A", "B", "C", "D"]``); it is
    ignored for ``short_answer``. ``revision`` is the CAS counter group
    edits use (P12-03+).
    """

    assignment = models.ForeignKey(
        "lms.Assignment", on_delete=models.CASCADE, related_name="answer_configs"
    )
    question = models.ForeignKey(
        "assignments.Question", on_delete=models.CASCADE, related_name="answer_configs"
    )
    answer_kind = models.CharField(
        max_length=20, choices=AnswerKind.choices, default=AnswerKind.SHORT_ANSWER
    )
    options = models.JSONField(default=list)
    # Multiple-choice mark regions (ADR 0050): a list of
    # ``{"rect": [x, y, w, h]}`` entries normalized within the marked
    # question region, in reading order — array position maps to
    # ``options`` position. Empty means mark analysis is unavailable
    # and MC answers record ``unsupported``.
    option_regions = models.JSONField(default=list)
    allow_multiple = models.BooleanField(
        default=False,
        help_text="Multiple-choice only: permit selecting more than one option.",
    )
    case_policy = models.CharField(
        max_length=10, choices=CasePolicy.choices, default=CasePolicy.FOLD
    )
    # Recognizer selection is pinned per run. Only the Phase 11-selected
    # local engine is supported; "manual" is the supported zero-machine
    # configuration (groups are created by hand, never by a run).
    recognizer = models.CharField(max_length=32, default="rapidocr")
    revision = models.PositiveIntegerField(default=1)
    updated_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("question_id",)
        constraints = (
            models.UniqueConstraint(
                fields=("assignment", "question"), name="unique_answer_config_per_question"
            ),
        )

    def __str__(self) -> str:
        return f"Answer config {self.assignment_id}/{self.question_id}"


class AnswerGroupRun(models.Model):
    """One persisted similar-answer analysis for (assignment, question).

    ``pins`` snapshots everything the run depends on: answer kind,
    options, case policy, recognizer, template revision id, the single
    marked question region (or the reason none applies), and pipeline
    version strings. Re-runs create new rows; prior runs and their
    groups are preserved and marked stale rather than overwritten.
    """

    assignment = models.ForeignKey(
        "lms.Assignment", on_delete=models.CASCADE, related_name="answer_group_runs"
    )
    question = models.ForeignKey(
        "assignments.Question", on_delete=models.CASCADE, related_name="answer_group_runs"
    )
    status = models.CharField(max_length=16, choices=RunStatus.choices, default=RunStatus.QUEUED)
    pins = models.JSONField(default=dict)
    # Populated by the first processed item once the sandbox reports the
    # engine version; blank until then.
    engine = models.CharField(max_length=64, blank=True)
    engine_version = models.CharField(max_length=128, blank=True)
    total_answers = models.PositiveIntegerField(default=0)
    processed_answers = models.PositiveIntegerField(default=0)
    job = models.ForeignKey(
        "jobs.Job", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Staleness: set by mutation hooks and/or computed live via
    # services.compute_stale_reasons; stale runs stay visible.
    stale = models.BooleanField(default=False)
    stale_reason = models.CharField(max_length=500, blank=True)
    error = models.TextField(blank=True)
    requested_by = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = (models.Index(fields=("assignment", "question", "status")),)

    def __str__(self) -> str:
        return f"Answer group run {self.pk} ({self.assignment_id}/{self.question_id})"


class AnswerGroup(models.Model):
    """A candidate or reviewed group of answers within one run.

    ``machine_key`` is the canonical comparison key machine grouping
    used (empty for manual groups); the partial unique constraint keeps
    one machine group per key per run. ``finalized`` marks a group a
    reviewer has settled — the unit the grading workspace will present
    (Phase 13). Manual groups carry ``origin=manual`` and are never
    rewritten by machine re-grouping.
    """

    run = models.ForeignKey(AnswerGroupRun, on_delete=models.CASCADE, related_name="groups")
    origin = models.CharField(
        max_length=10, choices=GroupOrigin.choices, default=GroupOrigin.MACHINE
    )
    machine_key = models.CharField(max_length=500, blank=True)
    label = models.CharField(max_length=200, blank=True)
    position = models.PositiveIntegerField(default=0)
    finalized = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("run", "machine_key"),
                condition=~models.Q(machine_key=""),
                name="unique_machine_group_key_per_run",
            ),
        )

    def __str__(self) -> str:
        return f"Answer group {self.pk} (run {self.run_id})"


class AnswerGroupMember(models.Model):
    """Membership of one answer in one group within a run.

    Unique per (run, submission_version): an answer belongs to at most
    one group per run. ``packet``/``version_checksum`` denormalize the
    provenance the member was grouped under so staleness checks do not
    need joins.
    """

    run = models.ForeignKey(AnswerGroupRun, on_delete=models.CASCADE, related_name="memberships")
    group = models.ForeignKey(AnswerGroup, on_delete=models.CASCADE, related_name="members")
    submission_version = models.ForeignKey(
        "lms.SubmissionVersion", on_delete=models.CASCADE, related_name="+"
    )
    packet = models.ForeignKey(
        "exams.ExamPacket",
        on_delete=models.CASCADE,
        related_name="+",
        null=True,
        blank=True,
    )
    version_checksum = models.CharField(max_length=64)
    origin = models.CharField(
        max_length=10, choices=GroupOrigin.choices, default=GroupOrigin.MACHINE
    )
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("run", "submission_version"), name="unique_member_answer_per_run"
            ),
            models.UniqueConstraint(
                fields=("group", "submission_version"), name="unique_member_per_group"
            ),
        )
        indexes = (models.Index(fields=("run", "submission_version")),)

    def __str__(self) -> str:
        return f"Member {self.submission_version_id} in group {self.group_id}"


class AnswerGroupEditAction(models.TextChoices):
    CREATE = "create", _("Create manual group")
    LABEL = "label", _("Label group")
    FINALIZE = "finalize", _("Finalize/unfinalize group")
    MERGE = "merge", _("Merge groups")
    SPLIT = "split", _("Split group")
    MOVE = "move", _("Move answer")
    DELETE = "delete", _("Delete group")


class AnswerGroupEdit(models.Model):
    """Append-only audit of one manual group edit (contract §7, §3).

    Rows are written in the same transaction as the group/membership
    mutation they describe and are never updated or deleted. ``before``
    and ``after`` snapshot each touched group's label, finalized flag,
    origin, and member submission-version ids so the review history
    survives later recompute/delete cycles.
    """

    run = models.ForeignKey(AnswerGroupRun, on_delete=models.CASCADE, related_name="edits")
    actor = models.ForeignKey(
        django_settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    action = models.CharField(max_length=16, choices=AnswerGroupEditAction.choices)
    # Group ids the edit touched (survivors and absorbed/deleted groups).
    group_ids = models.JSONField(default=list)
    # Op-specific context that does not fit the group snapshots (e.g. the
    # moved answer's submission-version id). Never answer text/crop data.
    detail = models.JSONField(default=dict)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)
        indexes = (models.Index(fields=("run", "created_at")),)

    def __str__(self) -> str:
        return f"AnswerGroupEdit {self.pk} ({self.action}) run {self.run_id}"


class AnswerRecognition(models.Model):
    """One answer's processing outcome inside a run — the accounting row.

    Exactly one row per (run, submission_version); ``status`` is one of
    the six contract states and is the authoritative per-answer outcome.
    ``comparison_key`` is the safe normalized representation the
    comparator grouped on (empty for non-comparable states); raw and
    normalized recognized text are stored as reviewer evidence under the
    same private/course-authorization protections as identity reads.
    """

    run = models.ForeignKey(AnswerGroupRun, on_delete=models.CASCADE, related_name="recognitions")
    submission_version = models.ForeignKey(
        "lms.SubmissionVersion", on_delete=models.CASCADE, related_name="+"
    )
    packet = models.ForeignKey(
        "exams.ExamPacket", on_delete=models.CASCADE, related_name="+", null=True, blank=True
    )
    question = models.ForeignKey("assignments.Question", on_delete=models.CASCADE, related_name="+")
    status = models.CharField(max_length=16, choices=AnswerStatus.choices)
    # Short machine-readable reason for non-success states (e.g.
    # "no_single_region", "engine_error", "unresolvable_choice"). Never
    # student answer text.
    detail = models.CharField(max_length=200, blank=True)
    raw_text = models.TextField(blank=True)
    normalized_text = models.CharField(max_length=1000, blank=True)
    comparison_key = models.CharField(max_length=500, blank=True)
    confidence = models.FloatField(null=True, blank=True)
    engine = models.CharField(max_length=64, blank=True)
    engine_version = models.CharField(max_length=128, blank=True)
    crop_object_key = models.CharField(max_length=512, blank=True)
    # Provenance pins for this answer: the packet bytes and submission
    # version the analysis actually read.
    packet_sha256 = models.CharField(max_length=64, blank=True)
    version_checksum = models.CharField(max_length=64)
    region = models.JSONField(default=dict)
    page = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("id",)
        constraints = (
            models.UniqueConstraint(
                fields=("run", "submission_version"), name="unique_recognition_per_run"
            ),
        )
        indexes = (models.Index(fields=("run", "status")),)

    def __str__(self) -> str:
        return f"AnswerRecognition {self.pk} ({self.status})"
