"""Quiz domain models (P25-01, PLAN.md M8).

A ``Quiz`` is a thin profile on ``lms.Assignment`` — the same
linked-LMS-assignment pattern as ``CodeProject`` and
``PdfAssignment`` — carrying the quiz-specific schedule overrides and
description. The LMS side is always an ordinary assignment: quizzes
never import or create LMS quiz/question content (PLAN.md §3,
ADR 0076).

Question trees (P26-01), attempts, responses, grades, releases, and
images (P26-02) build on this profile.
"""

import uuid
from datetime import datetime

from django.db import models
from django.db.models import Q


class Quiz(models.Model):
    """One quiz per linked LMS assignment, scoped to a course.

    ``open_at``/``due_at`` are *overrides*: null means inherit the
    LMS assignment's cached ``unlock_at``/``due_at`` — the same
    effective-window rule as ``PdfAssignment``.

    ``revision`` is a monotonic counter bumped by every config
    mutation; API mutations may supply ``expected_revision`` for
    compare-and-swap conflict detection. ``results_revision`` is the
    grading-currency counter bumped by attempt/grade/release changes
    so review/export checks are not invalidated by routine config
    edits (same split as ``CodeProject.results_revision``).

    ``state`` gates learner visibility: only ``published`` quizzes are
    takeable. ``publish_quiz`` validates the whole question tree
    (structure, per-type keys, and leaf-point total equal to the LMS
    assignment's ``points_possible``) before flipping to ``published``;
    the tree stays locked until the quiz is unpublished again.
    """

    class State(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"

    course = models.ForeignKey("courses.Course", on_delete=models.CASCADE, related_name="quizzes")
    # Quizzes link to an *existing* LMS assignment (PLAN.md §3); the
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
            "Optional availability override; null inherits the LMS "
            "assignment's unlock_at. Learners cannot start before the "
            "effective open."
        ),
    )
    due_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Optional deadline override; null inherits the LMS "
            "assignment's due_at. Answer edits after the effective due "
            "are rejected; grading/release/export are never blocked."
        ),
    )
    # Late submissions (ADR 0117): only meaningful with an effective due.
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
    description = models.TextField(
        blank=True,
        default="",
        help_text=("Markdown description shown to approved learners on the quiz page."),
    )
    time_limit_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Optional per-attempt time limit in minutes, counted from "
            "when the learner starts the quiz. The attempt auto-submits "
            "at start + limit, clamped to the effective due date."
        ),
    )
    paginate_by_group = models.BooleanField(
        default=False,
        help_text=(
            "Split the learner quiz view into pages: each top-level "
            "outline group (with its questions and subgroups) becomes "
            "a page that also carries any ungrouped questions "
            "following it; only a leading run of ungrouped questions "
            "gets a page of its own. When false, every question "
            "renders on one page."
        ),
    )
    shuffle_questions = models.BooleanField(
        default=False,
        help_text=(
            "Give each learner a stable shuffled order of top-level "
            "questions and groups; questions inside each group keep "
            "their authored order."
        ),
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
            models.CheckConstraint(
                condition=Q(late_cutoff_at__isnull=True)
                | Q(due_at__isnull=True)
                | Q(late_cutoff_at__gt=models.F("due_at")),
                name="quiz_late_cutoff_after_due",
            ),
        )

    def __str__(self) -> str:
        return f"{self.assignment.name} quiz ({self.course.name})"

    def effective_window(self) -> tuple[datetime | None, datetime | None]:
        """Resolved (open_at, due_at): override when set, else LMS cache."""
        return (
            self.open_at if self.open_at is not None else self.assignment.unlock_at,
            self.due_at if self.due_at is not None else self.assignment.due_at,
        )


class QuizSyncPrompt(models.Model):
    """A pending LMS-metadata change awaiting a staff decision (ADR 0076).

    Course metadata sync compares each provider assignment against the
    stored ``lms.Assignment`` row; when a field that maps to a quiz
    setting changes, one prompt per ``(quiz, field)`` is surfaced on the
    course's quizzes page. ``provider_value`` snapshots the latest
    provider value last surfaced or decided — a later sync only re-opens
    a decided prompt when the provider value differs from that snapshot,
    so a dismissed change is not re-asked until LMS changes again.

    ``open_at``/``due_at`` prompts are only created while the quiz has
    an override set: an unset override already inherits the LMS value,
    so there is nothing to decide. Accepting clears the override
    ("match the LMS"); ``points_possible`` is a warning only — quiz points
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


class QuizQuestion(models.Model):
    """One node in a quiz's question tree (Phase 26, PLAN.md §3).

    Mirrors the exam-outline invariants: ``parent=None`` marks a
    top-level node, ``position`` orders siblings densely per sibling
    group, and only *leaf* nodes carry ``question_type``/``points`` —
    parents group and display only. A leaf's ``question_type`` selects
    its response payload and expected-answer rules; ``selection_mode``
    distinguishes select-one from select-many multiple choice.

    ``expected`` is a per-type JSON document validated by the service
    layer (never trusted raw): accepted answers or regex patterns +
    normalization flags for ``short_answer``, ``{"value", "tolerance"}`` for
    ``numeric``, and ``{"answer": bool}`` for ``true_false``.
    Multiple-choice correctness lives on ``QuizQuestionOption.is_correct``
    (ordering correctness is the authored option order; matching
    correctness is each ``QuizQuestionMatchItem`` pair), so ``expected``
    stays null for those types. ``essay``/``file_upload`` are always
    manually graded and must keep ``expected`` null.
    """

    class Type(models.TextChoices):
        SHORT_ANSWER = "short_answer", "Short answer"
        ESSAY = "essay", "Essay"
        NUMERIC = "numeric", "Numeric"
        FILE_UPLOAD = "file_upload", "File upload"
        MULTIPLE_CHOICE = "multiple_choice", "Multiple choice"
        ORDERING = "ordering", "Ordering"
        MATCHING = "matching", "Matching"
        TRUE_FALSE = "true_false", "True/False"

    class SelectionMode(models.TextChoices):
        SINGLE = "single", "Select one"
        MULTI = "multi", "Select many"

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="questions")
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="children",
    )
    position = models.PositiveIntegerField(default=0)
    title = models.CharField(max_length=200)
    body = models.TextField(
        blank=True,
        default="",
        help_text="Markdown question body; supports instructor-inserted images.",
    )
    question_type = models.CharField(
        max_length=20,
        choices=Type.choices,
        null=True,
        blank=True,
        help_text="Leaf response type; null on grouping parents.",
    )
    selection_mode = models.CharField(
        max_length=10,
        choices=SelectionMode.choices,
        null=True,
        blank=True,
        help_text="Multiple-choice only: select one or select many.",
    )
    randomize_options = models.BooleanField(
        default=False,
        help_text=(
            "Multiple-choice only: shuffle the learner-facing option order. "
            "Ordering questions are always shuffled (authored order is the key)."
        ),
    )
    points = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Leaf points; null on grouping parents. Leaf total must equal the "
            "LMS ``points_possible`` at publish."
        ),
    )
    expected = models.JSONField(
        null=True,
        blank=True,
        help_text="Per-type expected-answer config for auto-grading; null means manual grading.",
    )
    allowed_file_types = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            "File-upload leaves only: canonical file-type tokens learners may "
            "upload (subset of the supported catalog, ADR 0111). Null on "
            "other types."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            # Unique per sibling group, top-level included — same
            # park-then-assign renumbering discipline as the exam
            # outline (apps.assignments.services).
            models.UniqueConstraint(
                fields=("quiz", "position"),
                condition=Q(parent__isnull=True),
                name="uniq_quizq_top_position",
            ),
            models.UniqueConstraint(
                fields=("quiz", "parent", "position"),
                condition=Q(parent__isnull=False),
                name="uniq_quizq_child_position",
            ),
        )
        indexes = (models.Index(fields=("quiz", "parent", "position")),)

    def __str__(self) -> str:
        return f"{self.title} ({self.quiz_id})"


class QuizQuestionOption(models.Model):
    """One ordered choice on a ``multiple_choice``/``ordering`` leaf.

    For ``multiple_choice`` the authored order is display order and
    ``is_correct`` marks the key (exactly one for select-one, at least
    one for select-many). For ``ordering`` the authored order *is* the
    correct sequence, so ``is_correct`` must stay false.
    """

    question = models.ForeignKey(QuizQuestion, on_delete=models.CASCADE, related_name="options")
    position = models.PositiveIntegerField(default=0)
    text = models.CharField(max_length=500)
    is_correct = models.BooleanField(default=False)
    # Opaque learner-facing identifier. Sequential ``id``/``position`` can
    # reconstruct authored order (the ordering key), so learner documents
    # expose ``public_id`` and response payloads carry it back; the save
    # path resolves it to ``id`` before storage (ADR 0086).
    public_id = models.UUIDField(default=uuid.uuid4, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("question", "position"), name="uniq_quizq_option_position"
            ),
        )

    def __str__(self) -> str:
        return f"{self.text} ({self.question_id})"


class QuizQuestionMatchItem(models.Model):
    """One left→right pair on a ``matching`` leaf.

    The right-side choice list presented to learners is the set of
    ``right`` values (enforced unique per question); a response maps a
    left item to one right value. Correctness is inherent in the pair —
    there is no separate key.
    """

    question = models.ForeignKey(QuizQuestion, on_delete=models.CASCADE, related_name="match_items")
    position = models.PositiveIntegerField(default=0)
    left = models.CharField(max_length=500)
    right = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("question", "position"), name="uniq_quizq_matchitem_position"
            ),
        )

    def __str__(self) -> str:
        return f"{self.left} → {self.right} ({self.question_id})"


class QuizImage(models.Model):
    """An image uploaded for embedding in quiz question Markdown (P26-02).

    Bytes live in the private file store under a server-generated
    ``quiz-images/<course>/<quiz>/<uuid>.<ext>`` object key; this row is
    the authorization + metadata record. Images are immutable — a new
    upload is a new row, and question bodies reference the serving URL
    (which embeds this row's id), never a filesystem path.
    """

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="images")
    object_key = models.CharField(max_length=512, unique=True)
    content_type = models.CharField(max_length=64)
    size_bytes = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    filename = models.CharField(max_length=255, blank=True, default="")
    created_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-id")

    def __str__(self) -> str:
        return f"QuizImage {self.pk} ({self.quiz_id})"


class QuizAttempt(models.Model):
    """One learner's attempt at a quiz (Phase 27, PLAN.md §3).

    At most one attempt per ``(quiz, enrollment)`` — the roster-linked
    approved learner identity resolved through ``CourseJoinRequest``.
    ``in_progress`` attempts accept autosaved responses until the
    effective due time or — when the quiz sets ``time_limit_minutes`` —
    the attempt's own deadline, whichever comes first; ``submit_attempt``
    freezes them permanently. Unsubmitted attempts stay ``in_progress``
    (frozen by the window) so staff can still review partial work in
    Phase 28, except timed quizzes whose attempts auto-submit at their
    deadline.

    Staff may grant per-learner extra time on timed quizzes through the
    quiz extension (ADR 0138): the grant is added on top of the clamped
    deadline — and may run past the effective due date for that attempt.
    Increasing the grant while the attempt is ``submitted`` re-opens it
    (``state`` → ``in_progress``, ``reopened_at`` set, ``submitted_at``
    preserved as the last submission time); the reopened clock does not
    start until the learner opens the attempt again — ``resumed_at`` is
    stamped on their first attempt read/write — and the reopened window
    is the current extension grant counted from ``resumed_at`` —
    extension minutes only, no fresh full limit. A reopened attempt the
    learner never opens has no deadline and stays open until grade
    release closes it.
    """

    class State(models.TextChoices):
        IN_PROGRESS = "in_progress", "In progress"
        SUBMITTED = "submitted", "Submitted"

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="attempts")
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.CASCADE, related_name="quiz_attempts"
    )
    state = models.CharField(max_length=20, choices=State.choices, default=State.IN_PROGRESS)
    submitted_at = models.DateTimeField(null=True, blank=True)
    # Set when the learner starts the quiz (attempt creation); the
    # optional quiz time limit counts from this instant.
    started_at = models.DateTimeField(null=True, blank=True)
    # Set when a submitted attempt is re-opened by an increased extra-time grant;
    # cleared again when the attempt is (re)submitted.
    reopened_at = models.DateTimeField(null=True, blank=True)
    # Stamped when the learner next opens a reopened attempt — the
    # reopened deadline counts from this instant, not the grant.
    resumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = (
            models.Index(
                fields=("quiz", "state", "enrollment"),
                name="quiz_attempt_state_enroll",
            ),
        )
        constraints = (
            models.UniqueConstraint(fields=("quiz", "enrollment"), name="uniq_quiz_attempt"),
        )

    def __str__(self) -> str:
        return f"QuizAttempt {self.pk} ({self.quiz_id}, enrollment {self.enrollment_id})"


class QuizResponse(models.Model):
    """One leaf question's saved response inside an attempt (Phase 27).

    ``payload`` is a per-type JSON document validated by the service
    layer: ``{"text": ...}`` for short answer/essay, ``{"value": ...}``
    decimal string for numeric, ``{"answer": bool}`` for true/false,
    ``{"option_ids": [...]}`` for multiple choice/ordering (internal DB
    ids; the learner API speaks ``public_id`` UUIDs and the save path
    resolves them), and
    ``{"matches": {"<match_item_id>": "<right>"}}`` for matching.
    ``file_upload`` answers instead populate the ``file_*`` columns —
    bytes live in the private store and are served through the
    authenticated file route, never a public URL.

    ``revision`` is the per-response compare-and-swap counter for
    autosave conflicts; it is independent of ``Quiz.revision``.
    """

    attempt = models.ForeignKey(QuizAttempt, on_delete=models.CASCADE, related_name="responses")
    question = models.ForeignKey(QuizQuestion, on_delete=models.CASCADE, related_name="responses")
    payload = models.JSONField(default=dict, blank=True)
    file_object_key = models.CharField(max_length=512, null=True, blank=True)
    file_content_type = models.CharField(max_length=64, null=True, blank=True)
    file_filename = models.CharField(max_length=255, null=True, blank=True)
    file_size = models.PositiveIntegerField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("question__position", "question_id")
        constraints = (
            models.UniqueConstraint(fields=("attempt", "question"), name="uniq_quiz_response"),
        )

    def __str__(self) -> str:
        return f"QuizResponse {self.pk} (attempt {self.attempt_id}, question {self.question_id})"


class QuizAnswerGrade(models.Model):
    """One leaf question's grade inside an attempt (Phase 28, PLAN.md §3).

    Keyed by ``(attempt, question)`` so unanswered questions still have a
    grade row once staff review begins. ``state`` keeps the three distinct
    outcomes PLAN.md requires: ``ungraded`` (no score yet — never counts
    as zero), ``graded`` (``points`` set, including a real zero), and
    ``excluded`` (staff removed the question from this attempt's grading;
    ``points`` is null and the question leaves both totals).

    ``source`` records who produced the current score: ``auto`` for the
    Phase 28 grading engine or ``manual`` for a staff override. Manual
    grades are sticky — autosave/submit recomputation never overwrites
    them; staff must edit or clear the grade explicitly.
    ``max_points`` snapshots the leaf's points at first grade write so a
    later question edit cannot silently rewrite history (question edits
    are locked once attempts exist anyway).
    """

    class State(models.TextChoices):
        UNGRADED = "ungraded", "Ungraded"
        GRADED = "graded", "Graded"
        EXCLUDED = "excluded", "Excluded"

    class Source(models.TextChoices):
        AUTO = "auto", "Auto-graded"
        MANUAL = "manual", "Manual"

    attempt = models.ForeignKey(QuizAttempt, on_delete=models.CASCADE, related_name="grades")
    question = models.ForeignKey(QuizQuestion, on_delete=models.CASCADE, related_name="grades")
    state = models.CharField(max_length=10, choices=State.choices, default=State.UNGRADED)
    points = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    max_points = models.DecimalField(max_digits=8, decimal_places=2)
    source = models.CharField(max_length=10, choices=Source.choices, null=True, blank=True)
    comment = models.TextField(blank=True, default="")
    graded_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("question__position", "question_id")
        constraints = (
            models.UniqueConstraint(fields=("attempt", "question"), name="uniq_quiz_grade"),
        )

    def __str__(self) -> str:
        return f"QuizAnswerGrade {self.pk} (attempt {self.attempt_id}, q {self.question_id})"


class QuizGradeEntry(models.Model):
    """Append-only audit of one grade write (Phase 28, PLAN.md §3).

    Same discipline as ``GradingResultEntry``: ``before``/``after`` carry
    value snapshots; rows are never updated or deleted by application code.
    """

    grade = models.ForeignKey(QuizAnswerGrade, on_delete=models.CASCADE, related_name="entries")
    actor = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, related_name="+"
    )
    revision = models.PositiveIntegerField()
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"quiz grade {self.grade_id} rev {self.revision} by {self.actor_id}"


class QuizRelease(models.Model):
    """Course-wide release event for one quiz (Phase 28, ProjectRelease parity).

    Release is permanent-open: once a row exists, learner surfaces may
    expose per-question scores/feedback as grades are produced. There is
    no unrelease path; a second release request returns the existing row.
    """

    quiz = models.OneToOneField(Quiz, on_delete=models.CASCADE, related_name="release")
    released_at = models.DateTimeField()
    released_by = models.ForeignKey(
        "accounts.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"quiz release for {self.quiz_id}"


class QuizExtension(models.Model):
    """One staff-managed accommodation extension for a quiz learner.

    Targets a roster ``Enrollment`` — quizzes have no group submissions,
    so the scope is always an individual learner. ``extended_due_at`` is
    an optional absolute deadline: the later of the quiz's effective due
    and this value wins for that learner's attempt window, so an
    extension can never shorten the schedule (ADR 0114).
    ``extra_time_minutes`` is the optional total timed-attempt
    accommodation for the learner (ADR 0138). At least one grant must be
    present.
    """

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="extensions")
    enrollment = models.ForeignKey(
        "lms.Enrollment",
        on_delete=models.CASCADE,
        related_name="quiz_extensions",
    )
    extra_time_minutes = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Total extra timed-attempt minutes granted to this learner.",
    )
    extended_due_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Absolute deadline override for this learner's quiz window.",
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
        ordering = ("quiz_id", "id")
        constraints = (
            models.UniqueConstraint(
                fields=("quiz", "enrollment"), name="uniq_quiz_extension_enrollment"
            ),
            models.CheckConstraint(
                condition=(
                    Q(extra_time_minutes__isnull=False, extra_time_minutes__gt=0)
                    | Q(extended_due_at__isnull=False)
                ),
                name="quizextension_has_grant",
            ),
            models.CheckConstraint(
                condition=Q(extra_time_minutes__isnull=True) | Q(extra_time_minutes__gt=0),
                name="quizextension_extra_time_positive",
            ),
        )

    def __str__(self) -> str:
        return f"QuizExtension {self.pk} ({self.quiz_id})"


class QuizExportBatch(models.Model):
    """One explicit staff-triggered LMS grade export (Phase 29, policy-gated per ADR 0136).

    Mirrors ``ProjectExportBatch``/``ExportBatch``: created only while
    the quiz is released, bound to ``results_revision`` + LMS destination
    + a ``snapshot`` accounting for every active enrollment (exported
    total, no submitted attempt, or incomplete grading — PLAN.md §3
    "every roster learner accounted"). ``QuizRelease`` is permanent so
    there is no approval currency to check; ``results_revision``
    equality subsumes every post-export grade change because each grade
    write bumps it atomically.
    """

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="export_batches")
    release = models.ForeignKey(
        QuizRelease, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    job = models.ForeignKey(
        "jobs.Job", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    requested_by = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    results_revision = models.PositiveIntegerField()
    destination = models.JSONField(default=dict)
    snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")

    def __str__(self) -> str:
        return f"QuizExportBatch {self.pk} (quiz {self.quiz_id})"


class QuizExportItem(models.Model):
    """One approved learner total and its remote outcome (Phase 29).

    Same outcome taxonomy as ``ProjectExportItem``/``ExportItem``:
    ``SENT`` records dispatch before the provider call so worker loss
    leaves an auditable ambiguous state reconciled to ``UNCERTAIN`` —
    never blindly rewritten (ADR 0035/0036).
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SENT = "sent", "Sent"
        ACCEPTED = "accepted", "Accepted"
        FAILED = "failed", "Failed"
        UNCERTAIN = "uncertain", "Uncertain"
        NOT_SENT = "not_sent", "Not sent"

    batch = models.ForeignKey(QuizExportBatch, on_delete=models.CASCADE, related_name="items")
    attempt = models.ForeignKey(
        QuizAttempt, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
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
    # ADR 0085: set when the learner's current total diverges from the
    # ``intended_total`` the LMS accepted — staff see the mark and run a
    # fresh export batch (quiz re-export is a full idempotent upsert,
    # not a targeted write like exams).
    needs_reexport = models.BooleanField(default=False)
    sent_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "id")

    def __str__(self) -> str:
        return f"QuizExportItem {self.pk} (batch {self.batch_id})"


class QuizRegradeRequest(models.Model):
    """Learner dispute of one released quiz item (ADR 0085).

    Mirrors ``ExamRegradeRequest`` (ADR 0071) on the quiz domain: the
    target is one leaf ``QuizQuestion`` on the learner's *submitted*
    ``QuizAttempt`` — attempts freeze at submit, so there is no
    superseding version to pin; the attempt FK is the pinned target.
    At most one ``pending`` request exists per (attempt, question),
    enforced by a partial unique constraint; any resolved request may be
    re-disputed as a new request linked through ``previous``.
    Requests never gate grading or export; an ``adjusted`` resolution
    re-saves the ``QuizAnswerGrade`` through ``set_manual_grade`` so
    CAS, audit entries, and the ``results_revision`` bump apply
    unchanged.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        UPHELD = "upheld", "Upheld"
        ADJUSTED = "adjusted", "Adjusted"
        DENIED = "denied", "Denied"

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="regrade_requests")
    attempt = models.ForeignKey(
        QuizAttempt, on_delete=models.CASCADE, related_name="regrade_requests"
    )
    enrollment = models.ForeignKey(
        "lms.Enrollment", on_delete=models.CASCADE, related_name="quiz_regrade_requests"
    )
    question = models.ForeignKey(
        QuizQuestion, on_delete=models.CASCADE, related_name="regrade_requests"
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
                fields=("attempt", "question"),
                condition=models.Q(status="pending"),
                name="unique_open_quiz_regrade_request",
            ),
        )

    def __str__(self) -> str:
        return f"quiz regrade request {self.pk} ({self.status})"


class QuizRegradeRequestEvent(models.Model):
    """Append-only history entry for one quiz regrade request.

    ``filed`` records the learner's dispute (reason snapshot);
    ``resolved`` records the staff outcome, note, and — for ``adjusted``
    resolutions — the grade revision/score before and after produced by
    the transactional save path. Rows are never updated or deleted by
    application code.
    """

    class Kind(models.TextChoices):
        FILED = "filed", "Filed"
        RESOLVED = "resolved", "Resolved"

    request = models.ForeignKey(QuizRegradeRequest, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(
        "accounts.User", on_delete=models.SET_NULL, null=True, related_name="+"
    )
    kind = models.CharField(max_length=10, choices=Kind.choices)
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"{self.kind} on quiz regrade request {self.request_id}"
