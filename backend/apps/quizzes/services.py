"""Quiz services (P25-01, PLAN.md M8 / ADR 0076).

Owns the ``Quiz`` lifecycle: creation validates the linked LMS
assignment is free of any other CornMark grading feature (exam
template/outline, code project, PDF assignment, or another quiz; LMS
submission rows do not block quizzes per ADR 0139), and resolves the
effective open/due window (override else LMS-cached
``unlock_at``/``due_at``).

Every mutation serializes on the ``Quiz`` row lock and bumps
``revision``; callers may pass ``expected_revision`` for
compare-and-swap conflict detection — the same pattern as
``apps.pdfassignments.services``. Authorization (course membership;
instructors *and* TAs for this domain per the M5 broadening) is
enforced at the API layer.
"""

import copy
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.courses import regrade_windows
from apps.courses.models import Course
from apps.lms.assignment_points import (
    MAX_POINTS as _MAX_POINTS,
)
from apps.lms.assignment_points import (
    POINT_QUANTUM as _POINT_QUANTUM,
)
from apps.lms.assignment_points import (
    update_unlinked_assignment_points_possible,
)
from apps.lms.models import Assignment
from apps.penalties import services as penalties_services
from apps.quizzes.models import (
    Quiz,
    QuizAttempt,
    QuizQuestion,
    QuizQuestionMatchItem,
    QuizQuestionOption,
)
from apps.storage import default_store
from config.exceptions import ConflictError

# Markdown description bound (same as the code-project/PDF descriptions).
MAX_DESCRIPTION_CHARS = 20000


def _lock(quiz: Quiz) -> Quiz:
    return Quiz.objects.select_for_update().get(pk=quiz.pk)


def _check_revision(quiz: Quiz, expected_revision: int | None) -> None:
    if expected_revision is not None and expected_revision != quiz.revision:
        raise ConflictError(
            "The quiz changed since it was loaded; reload and retry.",
            payload={"revision": quiz.revision},
        )


def _bump(quiz: Quiz, fields: list[str] | None = None) -> None:
    quiz.revision += 1
    quiz.save(update_fields=[*(fields or []), "revision", "updated_at"])


def _validate_schedule(open_at: Any, due_at: Any) -> None:
    if open_at is not None and due_at is not None and due_at <= open_at:
        raise exceptions.ValidationError({"due_at": "Due date must be after the open date."})


def _validate_late(
    *,
    allow_late: bool,
    cutoff: Any,
    penalty: Any,
    due_override: Any,
    assignment: Assignment,
) -> tuple[bool, Any, dict[str, Any]]:
    """Late-submission settings against the effective due (ADR 0117)."""
    effective_due = due_override if due_override is not None else assignment.due_at
    return penalties_services.validate_late_settings(
        allow_late=allow_late, cutoff=cutoff, penalty=penalty, effective_due=effective_due
    )


def _validate_description(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise exceptions.ValidationError({"description": "Must be text."})
    if len(value) > MAX_DESCRIPTION_CHARS:
        raise exceptions.ValidationError(
            {"description": f"Must be at most {MAX_DESCRIPTION_CHARS} characters."}
        )
    return value


def _validate_time_limit(value: Any) -> int | None:
    """Optional per-attempt limit in whole minutes; null disables it."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise exceptions.ValidationError(
            {"time_limit_minutes": "Must be a positive whole number of minutes."}
        )
    return value


def _assignment_in_use(assignment: Assignment) -> bool:
    """Whether the LMS assignment already carries another CornMark feature.

    Nearly mirrors the guards in ``apps.pdfassignments.services``,
    ``apps.projects.services``, and ``apps.exams.services``: an exam
    template, any outline question, a code project, a PDF assignment,
    or a quiz profile all mean the assignment is taken.

    Deliberate asymmetry (ADR 0139): unlike the other three features,
    pre-existing LMS ``Submission`` rows do **not** block quiz linking.
    Quizzes use ``QuizAttempt`` as their submission model end-to-end,
    so synced submission rows are inert for quiz operation and are left
    untouched. Exams, PDF assignments, and code projects genuinely
    operate on the ``Submission`` model, so their guards keep the
    submissions condition unchanged.
    """
    from apps.exams.models import ExamTemplate
    from apps.projects.models import CodeProject

    return (
        assignment.ingestion_mode in ("uploaded_scans", "student_uploads")
        or ExamTemplate.objects.filter(assignment=assignment).exists()
        or assignment.outline_questions.exists()
        or CodeProject.objects.filter(assignment=assignment).exists()
        or hasattr(assignment, "pdf_assignment")
        or hasattr(assignment, "quiz")
    )


def create_quiz(
    *,
    course: Course,
    assignment: Assignment,
    open_at: Any = None,
    due_at: Any = None,
    allow_late_submissions: bool = False,
    late_cutoff_at: Any = None,
    late_penalty: Any = None,
    regrade_request_window_days: Any = None,
    regrade_request_window_unlimited: bool = False,
    description: Any = None,
    time_limit_minutes: Any = None,
    paginate_by_group: bool = False,
    shuffle_questions: bool = False,
) -> Quiz:
    """Create a quiz profile linked to an existing course assignment."""
    _validate_schedule(open_at, due_at)
    allow_late, cutoff, penalty = _validate_late(
        allow_late=allow_late_submissions,
        cutoff=late_cutoff_at,
        penalty=late_penalty,
        due_override=due_at,
        assignment=assignment,
    )
    regrade_request_window_days = regrade_windows.validate_regrade_window_days(
        regrade_request_window_days, field="regrade_request_window_days"
    )
    description = _validate_description(description)
    time_limit_minutes = _validate_time_limit(time_limit_minutes)
    if assignment.course_id != course.id:
        raise exceptions.ValidationError({"assignment_id": "Assignment not found in this course."})
    try:
        with transaction.atomic():
            # Lock the assignment row so the in-use check serializes
            # against exam/project/PDF-quiz creation claiming it
            # concurrently.
            locked_assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
            if _assignment_in_use(locked_assignment):
                raise ConflictError("This assignment is already used by another CornMark feature.")
            return Quiz.objects.create(
                course=course,
                assignment=assignment,
                open_at=open_at,
                due_at=due_at,
                allow_late_submissions=allow_late,
                late_cutoff_at=cutoff,
                late_penalty=penalty,
                regrade_request_window_days=regrade_request_window_days,
                regrade_request_window_unlimited=bool(regrade_request_window_unlimited),
                description=description,
                time_limit_minutes=time_limit_minutes,
                paginate_by_group=paginate_by_group,
                shuffle_questions=shuffle_questions,
            )
    except IntegrityError as exc:
        # The exists() race: the assignment OneToOne is the authoritative guard.
        raise ConflictError("This assignment already has a quiz.") from exc


def _image_url(course_id: int, quiz_id: int, image_id: int) -> str:
    return f"/api/v1/courses/{course_id}/quizzes/{quiz_id}/images/{image_id}/"


@transaction.atomic
def duplicate_quiz(
    *,
    source: Quiz,
    course: Course,
    assignment: Assignment,
    actor: Any,
) -> Quiz:
    """Clone a quiz's configuration and question tree onto a fresh assignment.

    Copies the profile settings, every draft question with its options,
    matching pairs, expected answers, and quiz images. Image serving URLs in
    the description and question Markdown are rewritten to the copied rows.
    The copy is always an unpublished draft: no attempts, responses, grades,
    releases, extensions, sync prompts, exports, or history carry over.
    """
    from apps.quizzes.images import upload_quiz_image

    quiz = create_quiz(
        course=course,
        assignment=assignment,
        open_at=source.open_at,
        due_at=source.due_at,
        allow_late_submissions=source.allow_late_submissions,
        late_cutoff_at=source.late_cutoff_at,
        late_penalty=copy.deepcopy(source.late_penalty),
        regrade_request_window_days=source.regrade_request_window_days,
        regrade_request_window_unlimited=source.regrade_request_window_unlimited,
        description="",
        time_limit_minutes=source.time_limit_minutes,
        paginate_by_group=source.paginate_by_group,
        shuffle_questions=source.shuffle_questions,
    )

    image_ids: dict[int, int] = {}
    for image in source.images.all():
        data = default_store.open(image.object_key).read()
        copied = upload_quiz_image(
            quiz=quiz,
            data=data,
            filename=image.filename,
            content_type=image.content_type,
            user=actor,
        )
        image_ids[image.pk] = copied.pk

    def rewrite_image_refs(text: str) -> str:
        for source_image_id, copied_image_id in image_ids.items():
            text = text.replace(
                _image_url(source.course_id, source.pk, source_image_id),
                _image_url(course.id, quiz.pk, copied_image_id),
            )
        return text

    quiz.description = rewrite_image_refs(source.description)
    quiz.save(update_fields=["description", "updated_at"])

    source_questions = list(source.questions.all())
    question_map: dict[int, QuizQuestion] = {}
    remaining = {q.id: q for q in source_questions}
    while remaining:
        ready = [
            qid
            for qid, q in remaining.items()
            if q.parent_id is None or q.parent_id in question_map
        ]
        if not ready:
            raise ConflictError("Source quiz question tree contains a cycle.")
        for qid in ready:
            src = remaining.pop(qid)
            question_map[qid] = QuizQuestion.objects.create(
                quiz=quiz,
                parent=question_map[src.parent_id] if src.parent_id is not None else None,
                position=src.position,
                title=src.title,
                body=rewrite_image_refs(src.body),
                question_type=src.question_type,
                selection_mode=src.selection_mode,
                randomize_options=src.randomize_options,
                points=src.points,
                expected=copy.deepcopy(src.expected),
                allowed_file_types=copy.deepcopy(src.allowed_file_types),
            )

    for src in source_questions:
        copied_question = question_map[src.pk]
        for option in src.options.all():
            QuizQuestionOption.objects.create(
                question=copied_question,
                position=option.position,
                text=option.text,
                is_correct=option.is_correct,
            )
        for item in src.match_items.all():
            QuizQuestionMatchItem.objects.create(
                question=copied_question,
                position=item.position,
                left=item.left,
                right=item.right,
            )
    return quiz


def update_quiz(
    *,
    quiz: Quiz,
    expected_revision: int | None = None,
    open_at: Any = None,
    open_at_set: bool = False,
    due_at: Any = None,
    due_at_set: bool = False,
    regrade_request_window_days: Any = None,
    regrade_request_window_days_set: bool = False,
    regrade_request_window_unlimited: bool | None = None,
    regrade_request_window_unlimited_set: bool = False,
    description: Any = None,
    description_set: bool = False,
    time_limit_minutes: Any = None,
    time_limit_minutes_set: bool = False,
    paginate_by_group: bool | None = None,
    paginate_by_group_set: bool = False,
    shuffle_questions: bool | None = None,
    shuffle_questions_set: bool = False,
    allow_late_submissions: bool | None = None,
    allow_late_submissions_set: bool = False,
    late_cutoff_at: Any = None,
    late_cutoff_at_set: bool = False,
    late_penalty: Any = None,
    late_penalty_set: bool = False,
    points_possible: Any = None,
    points_possible_set: bool = False,
) -> Quiz:
    """Apply a partial profile edit under the row lock."""
    with transaction.atomic():
        locked = _lock(quiz)
        _check_revision(locked, expected_revision)
        if open_at_set or due_at_set:
            _validate_schedule(
                open_at if open_at_set else locked.open_at,
                due_at if due_at_set else locked.due_at,
            )
        if allow_late_submissions_set or late_cutoff_at_set or late_penalty_set or due_at_set:
            # Late settings validate against the *merged* effective due —
            # a due-date edit in the same request moves the baseline.
            merged_due = due_at if due_at_set else locked.due_at
            effective_due = merged_due if merged_due is not None else locked.assignment.due_at
            allow_late, cutoff, penalty = penalties_services.validate_late_settings(
                allow_late=(
                    bool(allow_late_submissions)
                    if allow_late_submissions_set
                    else locked.allow_late_submissions
                ),
                cutoff=late_cutoff_at if late_cutoff_at_set else locked.late_cutoff_at,
                penalty=late_penalty if late_penalty_set else locked.late_penalty,
                effective_due=effective_due,
            )
        else:
            allow_late, cutoff, penalty = (
                locked.allow_late_submissions,
                locked.late_cutoff_at,
                locked.late_penalty,
            )
        if points_possible_set:
            updated_assignment = update_unlinked_assignment_points_possible(
                assignment=locked.assignment,
                points_possible=points_possible,
            )
            locked.assignment.points_possible = updated_assignment.points_possible

        eff_window_days = (
            regrade_windows.validate_regrade_window_days(
                regrade_request_window_days, field="regrade_request_window_days"
            )
            if regrade_request_window_days_set
            else locked.regrade_request_window_days
        )
        fields: list[str] = []
        if open_at_set:
            locked.open_at = open_at
            fields.append("open_at")
        if due_at_set:
            locked.due_at = due_at
            fields.append("due_at")
        if regrade_request_window_days_set:
            locked.regrade_request_window_days = eff_window_days
            fields.append("regrade_request_window_days")
        if regrade_request_window_unlimited_set:
            locked.regrade_request_window_unlimited = bool(regrade_request_window_unlimited)
            fields.append("regrade_request_window_unlimited")
        if description_set:
            locked.description = _validate_description(description)
            fields.append("description")
        if time_limit_minutes_set:
            locked.time_limit_minutes = _validate_time_limit(time_limit_minutes)
            fields.append("time_limit_minutes")
        if paginate_by_group_set:
            locked.paginate_by_group = bool(paginate_by_group)
            fields.append("paginate_by_group")
        if shuffle_questions_set:
            locked.shuffle_questions = bool(shuffle_questions)
            fields.append("shuffle_questions")
        if allow_late_submissions_set:
            locked.allow_late_submissions = allow_late
            fields.append("allow_late_submissions")
        if late_cutoff_at_set:
            locked.late_cutoff_at = cutoff
            fields.append("late_cutoff_at")
        if late_penalty_set:
            locked.late_penalty = penalty
            fields.append("late_penalty")
        elif allow_late_submissions_set or late_cutoff_at_set or due_at_set:
            # Keep dormant fields consistent when the window baseline moved.
            locked.late_penalty = penalty
            fields.append("late_penalty")
        _bump(locked, fields)
    return locked


def delete_quiz(*, quiz: Quiz, expected_revision: int | None = None) -> None:
    """Delete a quiz profile and its whole question tree.

    Questions cascade with the quiz. Deletion is blocked once learner
    attempts exist — they are retained academic records (Phase 27,
    ADR 0081), matching the unpublish guard.
    """
    with transaction.atomic():
        locked = _lock(quiz)
        _check_revision(locked, expected_revision)
        if QuizAttempt.objects.filter(quiz=locked).exists():
            raise ConflictError("This quiz has learner attempts and can no longer be deleted.")
        locked.delete()


def quiz_for(course: Course, quiz_id: int) -> Quiz:
    """Course-scoped fetch used by later-phase services."""
    return Quiz.objects.select_related("assignment", "course").get(pk=quiz_id, course=course)


def quiz_window_open(quiz: Quiz, *, now: datetime | None = None) -> bool:
    """Whether the effective window currently accepts quiz writes.

    ``now`` is injectable for tests; defaults to the current time. The
    due boundary matches the PDF-assignment window rule: the window
    closes only *after* the effective due instant.
    """
    open_at, due_at = quiz.effective_window()
    moment = now if now is not None else timezone.now()
    if open_at is not None and moment < open_at:
        return False
    # ADR 0117: the acceptance deadline extends past the due when late
    # submissions are enabled (unbounded without a cutoff).
    deadline = penalties_services.acceptance_deadline(
        due_at, allow_late=quiz.allow_late_submissions, cutoff=quiz.late_cutoff_at
    )
    return deadline is None or moment <= deadline


# --- Question tree (Phase 26, PLAN.md §3 "Quizzes") -------------------------
#
# Invariants (mirroring the exam outline):
# - Only leaf nodes carry ``question_type``/``points``; parents group.
# - Sibling ``position`` values are dense per sibling group; mutations
#   renumber via park-then-assign under the quiz row lock.
# - ``expected``/options/match-items are replaced wholesale per leaf and
#   re-validated against the leaf's type on every write.
# - A published quiz's question tree is locked until unpublished; once
#   attempts exist (Phase 27) all question mutations lock permanently —
#   the attempt check lands with ``QuizAttempt`` in P27-01.

MAX_TITLE_CHARS = 200
MAX_BODY_CHARS = 20000
MAX_ITEM_TEXT_CHARS = 500
MAX_OPTIONS = 100
MAX_MATCH_ITEMS = 100
MAX_ACCEPTED_ANSWERS = 50
MAX_REGEX_CHARS = 500

# Canonical file-type tokens for ``file_upload`` questions (ADR 0111).
# Instructors narrow this catalog per question; ``jpeg`` covers both
# ``.jpg`` and ``.jpeg`` filenames. The upload path additionally requires
# the file to pass the global extension + magic-byte checks in
# ``apps.quizzes.attempts`` — this catalog can only restrict, never widen.
FILE_UPLOAD_TYPE_CATALOG = (
    "csv",
    "docx",
    "gif",
    "jpeg",
    "md",
    "pdf",
    "png",
    "pptx",
    "txt",
    "webp",
    "xlsx",
)
FILE_TYPE_ALIASES = {"jpg": "jpeg"}


def file_type_token(extension: str) -> str:
    """Canonical token for a detected file extension (``jpg`` → ``jpeg``)."""
    return FILE_TYPE_ALIASES.get(extension, extension)


_TYPES_WITH_OPTIONS = (QuizQuestion.Type.MULTIPLE_CHOICE, QuizQuestion.Type.ORDERING)
_MANUAL_TYPES = (QuizQuestion.Type.ESSAY, QuizQuestion.Type.FILE_UPLOAD)
_KEY_ON_ITEMS_TYPES = (*_TYPES_WITH_OPTIONS, QuizQuestion.Type.MATCHING)
_EXPECTED_TYPES = (
    QuizQuestion.Type.SHORT_ANSWER,
    QuizQuestion.Type.NUMERIC,
    QuizQuestion.Type.TRUE_FALSE,
)

_POSITION_OFFSET = 10_000_000


def _ensure_config_editable(quiz: Quiz) -> None:
    """Reject question-tree mutations on a published quiz.

    Publishing validates the whole tree (leaf-point total equals the
    LMS ``points_possible``); edits must unpublish first so the
    published configuration keeps its meaning. Phase 27 adds the
    permanent lock once learner attempts exist.
    """
    if quiz.state == Quiz.State.PUBLISHED:
        raise ConflictError("Unpublish the quiz before editing its questions.")


def _validate_leaf_points(points: Any) -> Decimal:
    """Leaf points: required, nonnegative, ≤2 decimals, bounded."""
    if points is None:
        raise exceptions.ValidationError({"points": "Leaf questions require points."})
    if isinstance(points, bool):
        raise exceptions.ValidationError({"points": "Points must be a decimal number."})
    if isinstance(points, (int, float)):
        points = Decimal(str(points))
    if isinstance(points, str):
        try:
            points = Decimal(points)
        except InvalidOperation:
            raise exceptions.ValidationError(
                {"points": "Points must be a decimal number."}
            ) from None
    if not isinstance(points, Decimal) or not points.is_finite():
        raise exceptions.ValidationError({"points": "Points must be a decimal number."})
    if points < 0:
        raise exceptions.ValidationError({"points": "Points cannot be negative."})
    if points > _MAX_POINTS:
        raise exceptions.ValidationError({"points": "Points exceed the supported maximum."})
    try:
        quantized = points.quantize(_POINT_QUANTUM)
    except InvalidOperation:
        raise exceptions.ValidationError({"points": "Points must be a decimal number."}) from None
    if points != quantized:
        raise exceptions.ValidationError({"points": "Points allow at most two decimal places."})
    return quantized


def _clean_text(value: Any, field: str, max_chars: int, *, required: bool) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise exceptions.ValidationError({field: "Must be text."})
    value = value.strip() if required else value
    if required and not value:
        raise exceptions.ValidationError({field: "This field is required."})
    if len(value) > max_chars:
        raise exceptions.ValidationError({field: f"Must be at most {max_chars} characters."})
    return str(value)


def _decimal_string(value: Any, field: str) -> str:
    if isinstance(value, bool):
        raise exceptions.ValidationError({field: "Must be a decimal number."})
    if isinstance(value, (int, float)):
        value = Decimal(str(value))
    if isinstance(value, str):
        try:
            value = Decimal(value)
        except InvalidOperation:
            raise exceptions.ValidationError({field: "Must be a decimal number."}) from None
    if not isinstance(value, Decimal) or not value.is_finite():
        raise exceptions.ValidationError({field: "Must be a decimal number."})
    return str(value)


def _split_regex_global_flags(pattern: str) -> tuple[str, str]:
    """Split leading Python ``re`` global-flag groups from the pattern body."""
    flags = ""
    rest = pattern
    while match := re.match(r"\(\?[aiLmsux]+\)", rest):
        flags += match.group(0)
        rest = rest[match.end() :]
    return flags, rest


def _has_start_anchor(pattern: str) -> bool:
    return pattern.startswith("^") or pattern.startswith(r"\A")


def _preceding_backslashes(pattern: str, index: int) -> int:
    count = 0
    pos = index - 1
    while pos >= 0 and pattern[pos] == "\\":
        count += 1
        pos -= 1
    return count


def _has_end_anchor(pattern: str) -> bool:
    if pattern.endswith("$"):
        return _preceding_backslashes(pattern, len(pattern) - 1) % 2 == 0
    if pattern.endswith(r"\Z"):
        # Count the backslashes immediately before ``Z``; an odd count means
        # the final ``\Z`` is the end anchor rather than an escaped backslash.
        count = 0
        pos = len(pattern) - 2
        while pos >= 0 and pattern[pos] == "\\":
            count += 1
            pos -= 1
        return count % 2 == 1
    return False


def _has_top_level_alternation(pattern: str) -> bool:
    depth = 0
    in_class = False
    escaped = False
    for char in pattern:
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if in_class:
            if char == "]":
                in_class = False
            continue
        if char == "[":
            in_class = True
        elif char == "(":
            depth += 1
        elif char == ")":
            depth = max(0, depth - 1)
        elif char == "|" and depth == 0:
            return True
    return False


def anchor_regex(pattern: str) -> str:
    """Return ``pattern`` anchored for whole-answer matching.

    Unanchored expressions gain ``^``/``$`` (or wrap alternations in a
    non-capturing group); already anchored expressions are unchanged.
    """
    flags, rest = _split_regex_global_flags(pattern)
    if not rest:
        return f"{flags}^$" if flags else "^$"
    if _has_start_anchor(rest) and _has_end_anchor(rest):
        return pattern
    if _has_top_level_alternation(rest):
        return f"{flags}^(?:{rest})$"
    start = "" if _has_start_anchor(rest) else "^"
    end = "" if _has_end_anchor(rest) else "$"
    return f"{flags}{start}{rest}{end}"


# Conservative nested-quantifier detector: a parenthesized group whose body
# contains ``+``/``*``/``{`` and which is itself quantified (``(a+)+``) can
# backtrack catastrophically on long learner answers. Grading runs
# synchronously inside row locks, so these shapes are rejected at authoring
# time; bounded forms like ``(a{2})+`` are also rejected — rewrite as
# ``(?:aa)+``.
_NESTED_QUANTIFIER_RE = re.compile(r"\((?:[^()\\]|\\.)*[+*{](?:[^()\\]|\\.)*\)[+*{]")


def _has_nested_quantifier(pattern: str) -> bool:
    return _NESTED_QUANTIFIER_RE.search(pattern) is not None


def _normalize_short_answer_text(text: str, *, strip_spaces: bool, lowercase: bool) -> str:
    if strip_spaces:
        text = "".join(text.split())
    if lowercase:
        text = text.lower()
    return text


def _literal_answer_regex(text: str, *, strip_spaces: bool, lowercase: bool) -> str:
    normalized = _normalize_short_answer_text(text, strip_spaces=strip_spaces, lowercase=lowercase)
    return anchor_regex(re.escape(normalized))


def canonical_short_answer_expected(expected: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the current short-answer key shape for a stored document.

    Pre-``regex_enabled`` documents used a separate ``regex`` string plus
    literal ``accepted`` answers; they are converted so literals remain
    exact matches and the legacy pattern joins the regex list.
    """
    if not isinstance(expected, dict):
        return expected
    accepted_raw = expected.get("accepted")
    accepted = (
        [str(item) for item in accepted_raw if isinstance(item, str)]
        if isinstance(accepted_raw, list)
        else []
    )
    strip_spaces = bool(expected.get("strip_spaces"))
    lowercase = bool(expected.get("lowercase"))
    legacy_regex = expected.get("regex")
    if isinstance(legacy_regex, str) and legacy_regex:
        patterns = [
            _literal_answer_regex(item, strip_spaces=strip_spaces, lowercase=lowercase)
            for item in accepted
        ]
        patterns.append(anchor_regex(legacy_regex))
        return {
            "accepted": patterns,
            "strip_spaces": strip_spaces,
            "lowercase": lowercase,
            "regex_enabled": True,
        }
    regex_enabled = bool(expected.get("regex_enabled"))
    return {
        "accepted": ([anchor_regex(item) for item in accepted] if regex_enabled else accepted),
        "strip_spaces": strip_spaces,
        "lowercase": lowercase,
        "regex_enabled": regex_enabled,
    }


def _validate_expected(question_type: str, expected: Any) -> dict[str, Any] | None:
    """Validate and normalize the per-type expected-answer document.

    Returns the canonical dict to persist, or ``None`` for manual
    grading. Unknown keys are rejected so typos cannot silently disable
    auto-grading.
    """
    if expected is None:
        if question_type == QuizQuestion.Type.TRUE_FALSE:
            raise exceptions.ValidationError(
                {"expected": "True/false questions require an expected answer."}
            )
        return None
    if not isinstance(expected, dict):
        raise exceptions.ValidationError({"expected": "Must be an object."})

    if question_type == QuizQuestion.Type.SHORT_ANSWER:
        allowed = {"accepted", "strip_spaces", "lowercase", "regex_enabled", "regex"}
        unknown = set(expected) - allowed
        if unknown:
            raise exceptions.ValidationError(
                {"expected": f"Unknown keys: {', '.join(sorted(unknown))}."}
            )
        accepted_raw = expected.get("accepted") or []
        if not isinstance(accepted_raw, list) or len(accepted_raw) > MAX_ACCEPTED_ANSWERS:
            raise exceptions.ValidationError(
                {"expected": f"'accepted' must be a list of at most {MAX_ACCEPTED_ANSWERS}."}
            )
        accepted = [
            _clean_text(a, "expected.accepted", MAX_ITEM_TEXT_CHARS, required=True)
            for a in accepted_raw
        ]

        def _flag(name: str) -> bool:
            value = expected.get(name, False)
            if not isinstance(value, bool):
                raise exceptions.ValidationError({"expected": f"'{name}' must be true or false."})
            return value

        strip_spaces = _flag("strip_spaces")
        lowercase = _flag("lowercase")
        regex_enabled = expected.get("regex_enabled", False)
        if not isinstance(regex_enabled, bool):
            raise exceptions.ValidationError({"expected": "'regex_enabled' must be true or false."})
        legacy_regex = expected.get("regex")

        if legacy_regex is not None:
            if "regex_enabled" in expected:
                raise exceptions.ValidationError(
                    {"expected": "Do not combine 'regex' with 'regex_enabled'."}
                )
            if not isinstance(legacy_regex, str) or not legacy_regex:
                raise exceptions.ValidationError(
                    {"expected": "'regex' must be a non-empty string."}
                )
            if len(legacy_regex) > MAX_REGEX_CHARS:
                raise exceptions.ValidationError(
                    {"expected": f"'regex' must be at most {MAX_REGEX_CHARS} characters."}
                )
            anchored_legacy = anchor_regex(legacy_regex)
            if len(anchored_legacy) > MAX_REGEX_CHARS:
                raise exceptions.ValidationError(
                    {"expected": f"'regex' must be at most {MAX_REGEX_CHARS} characters."}
                )
            if _has_nested_quantifier(anchored_legacy):
                raise exceptions.ValidationError(
                    {"expected": "'regex' uses a nested quantifier, which is not allowed."}
                )
            try:
                re.compile(anchored_legacy)
            except re.error as exc:
                raise exceptions.ValidationError(
                    {"expected": f"Invalid regular expression: {exc}."}
                ) from None
            patterns = [
                _literal_answer_regex(item, strip_spaces=strip_spaces, lowercase=lowercase)
                for item in accepted
            ]
            patterns.append(anchored_legacy)
            return {
                "accepted": patterns,
                "strip_spaces": strip_spaces,
                "lowercase": lowercase,
                "regex_enabled": True,
            }

        if regex_enabled:
            if not accepted:
                raise exceptions.ValidationError(
                    {"expected": "Provide at least one answer or regular expression."}
                )
            anchored: list[str] = []
            for item in accepted:
                pattern = anchor_regex(item)
                if len(pattern) > MAX_REGEX_CHARS:
                    raise exceptions.ValidationError(
                        {
                            "expected": (
                                f"Regular expressions must be at most {MAX_REGEX_CHARS} characters."
                            )
                        }
                    )
                if _has_nested_quantifier(pattern):
                    raise exceptions.ValidationError(
                        {
                            "expected": (
                                f"Regular expression '{item}' uses a nested quantifier, "
                                "which is not allowed."
                            )
                        }
                    )
                try:
                    re.compile(pattern)
                except re.error as exc:
                    raise exceptions.ValidationError(
                        {"expected": f"Invalid regular expression '{item}': {exc}."}
                    ) from None
                anchored.append(pattern)
            return {
                "accepted": anchored,
                "strip_spaces": strip_spaces,
                "lowercase": lowercase,
                "regex_enabled": True,
            }

        if not accepted:
            raise exceptions.ValidationError(
                {"expected": "Provide at least one accepted answer or enable regular expressions."}
            )
        return {
            "accepted": accepted,
            "strip_spaces": strip_spaces,
            "lowercase": lowercase,
            "regex_enabled": False,
        }

    if question_type == QuizQuestion.Type.NUMERIC:
        allowed = {"value", "tolerance"}
        unknown = set(expected) - allowed
        if unknown:
            raise exceptions.ValidationError(
                {"expected": f"Unknown keys: {', '.join(sorted(unknown))}."}
            )
        if "value" not in expected:
            raise exceptions.ValidationError({"expected": "'value' is required."})
        value = _decimal_string(expected["value"], "expected.value")
        tolerance = expected.get("tolerance")
        tolerance_str = None
        if tolerance is not None:
            tolerance_str = _decimal_string(tolerance, "expected.tolerance")
            if Decimal(tolerance_str) < 0:
                raise exceptions.ValidationError({"expected": "'tolerance' cannot be negative."})
        return {"value": value, "tolerance": tolerance_str}

    if question_type == QuizQuestion.Type.TRUE_FALSE:
        unknown = set(expected) - {"answer"}
        if unknown:
            raise exceptions.ValidationError(
                {"expected": f"Unknown keys: {', '.join(sorted(unknown))}."}
            )
        answer = expected.get("answer")
        if not isinstance(answer, bool):
            raise exceptions.ValidationError({"expected": "'answer' must be true or false."})
        return {"answer": answer}

    raise exceptions.ValidationError(
        {"expected": f"Question type '{question_type}' does not take expected answers."}
    )


def _validate_options_payload(
    question_type: str, selection_mode: str | None, options: Any
) -> list[dict[str, Any]] | None:
    """Validate a replacement option list for choice/ordering leaves."""
    if question_type not in _TYPES_WITH_OPTIONS:
        if options:
            raise exceptions.ValidationError(
                {"options": f"Question type '{question_type}' does not take options."}
            )
        return None
    if not isinstance(options, list) or not (2 <= len(options) <= MAX_OPTIONS):
        raise exceptions.ValidationError(
            {"options": f"Provide between 2 and {MAX_OPTIONS} options."}
        )
    clean: list[dict[str, Any]] = []
    for i, raw in enumerate(options):
        if not isinstance(raw, dict):
            raise exceptions.ValidationError({"options": "Each option must be an object."})
        text = _clean_text(raw.get("text"), "options.text", MAX_ITEM_TEXT_CHARS, required=True)
        is_correct = raw.get("is_correct", False)
        if not isinstance(is_correct, bool):
            raise exceptions.ValidationError({"options": "'is_correct' must be true or false."})
        clean.append({"position": i, "text": text, "is_correct": is_correct})
    if question_type == QuizQuestion.Type.ORDERING:
        if any(o["is_correct"] for o in clean):
            raise exceptions.ValidationError(
                {"options": "Ordering correctness is the authored order; 'is_correct' is not used."}
            )
    else:
        correct = sum(1 for o in clean if o["is_correct"])
        if selection_mode == QuizQuestion.SelectionMode.SINGLE and correct != 1:
            raise exceptions.ValidationError(
                {"options": "Select-one questions require exactly one correct option."}
            )
        if selection_mode == QuizQuestion.SelectionMode.MULTI and correct < 1:
            raise exceptions.ValidationError(
                {"options": "Select-many questions require at least one correct option."}
            )
    return clean


def _validate_match_items_payload(
    question_type: str, match_items: Any
) -> list[dict[str, Any]] | None:
    """Validate a replacement left→right pair list for matching leaves."""
    if question_type != QuizQuestion.Type.MATCHING:
        if match_items:
            raise exceptions.ValidationError(
                {"match_items": f"Question type '{question_type}' does not take match items."}
            )
        return None
    if not isinstance(match_items, list) or not (2 <= len(match_items) <= MAX_MATCH_ITEMS):
        raise exceptions.ValidationError(
            {"match_items": f"Provide between 2 and {MAX_MATCH_ITEMS} match items."}
        )
    clean: list[dict[str, Any]] = []
    seen_left: set[str] = set()
    seen_right: set[str] = set()
    for i, raw in enumerate(match_items):
        if not isinstance(raw, dict):
            raise exceptions.ValidationError({"match_items": "Each match item must be an object."})
        left = _clean_text(raw.get("left"), "match_items.left", MAX_ITEM_TEXT_CHARS, required=True)
        right = _clean_text(
            raw.get("right"), "match_items.right", MAX_ITEM_TEXT_CHARS, required=True
        )
        if left in seen_left or right in seen_right:
            raise exceptions.ValidationError(
                {"match_items": "Left and right values must each be unique."}
            )
        seen_left.add(left)
        seen_right.add(right)
        clean.append({"position": i, "left": left, "right": right})
    return clean


def _validate_allowed_file_types(value: Any, question_type: str) -> list[str] | None:
    """Validate a file-upload leaf's allowed-type token list.

    ``None`` means the full catalog (the default); an explicit list must
    be a non-empty subset of ``FILE_UPLOAD_TYPE_CATALOG``. Other leaf
    types and groups must not carry the field.
    """
    if question_type != QuizQuestion.Type.FILE_UPLOAD:
        if value not in (None, []):
            raise exceptions.ValidationError(
                {"allowed_file_types": "Only file upload questions take allowed file types."}
            )
        return None
    if value is None:
        return list(FILE_UPLOAD_TYPE_CATALOG)
    if not isinstance(value, list) or not value:
        raise exceptions.ValidationError(
            {"allowed_file_types": "Must be a non-empty list of supported file types."}
        )
    tokens: list[str] = []
    for raw in value:
        if not isinstance(raw, str) or raw not in FILE_UPLOAD_TYPE_CATALOG:
            raise exceptions.ValidationError(
                {
                    "allowed_file_types": (
                        f"'{raw}' is not a supported file type. "
                        f"Supported: {', '.join(FILE_UPLOAD_TYPE_CATALOG)}."
                    )
                }
            )
        if raw not in tokens:
            tokens.append(raw)
    return sorted(tokens)


def _validate_leaf_payload(
    *,
    question_type: Any,
    selection_mode: Any,
    randomize_options: Any = None,
    points: Any = None,
    expected: Any = None,
    options: Any = None,
    match_items: Any = None,
    allowed_file_types: Any = None,
) -> dict[str, Any]:
    """Cross-field validation for a leaf's full type-specific payload."""
    if question_type not in QuizQuestion.Type.values:
        raise exceptions.ValidationError({"question_type": "Unknown question type."})
    clean_points = _validate_leaf_points(points)
    if question_type == QuizQuestion.Type.MULTIPLE_CHOICE:
        if selection_mode not in QuizQuestion.SelectionMode.values:
            raise exceptions.ValidationError(
                {"selection_mode": "Multiple choice requires 'single' or 'multi'."}
            )
        if randomize_options is not None and not isinstance(randomize_options, bool):
            raise exceptions.ValidationError({"randomize_options": "Must be true or false."})
        clean_randomize = bool(randomize_options)
    else:
        if selection_mode is not None:
            raise exceptions.ValidationError(
                {"selection_mode": "Only multiple choice uses a selection mode."}
            )
        if randomize_options:
            raise exceptions.ValidationError(
                {"randomize_options": "Only multiple choice can randomize option order."}
            )
        clean_randomize = False
    if question_type in _MANUAL_TYPES and expected is not None:
        raise exceptions.ValidationError(
            {"expected": f"Question type '{question_type}' is always manually graded."}
        )
    if question_type in _KEY_ON_ITEMS_TYPES and expected is not None:
        raise exceptions.ValidationError(
            {"expected": f"Question type '{question_type}' carries its key on its items."}
        )
    clean_expected = (
        None
        if question_type in _MANUAL_TYPES or question_type in _KEY_ON_ITEMS_TYPES
        else _validate_expected(question_type, expected)
    )
    return {
        "points": clean_points,
        "selection_mode": selection_mode
        if question_type == QuizQuestion.Type.MULTIPLE_CHOICE
        else None,
        "randomize_options": clean_randomize,
        "expected": clean_expected,
        "options": _validate_options_payload(question_type, selection_mode, options),
        "match_items": _validate_match_items_payload(question_type, match_items),
        "allowed_file_types": _validate_allowed_file_types(allowed_file_types, question_type),
    }


def _reject_group_leaf_fields(**fields: Any) -> None:
    for name, value in fields.items():
        if value not in (None, "", []):
            raise exceptions.ValidationError({name: "Grouping questions cannot carry leaf fields."})


def _load_question_nodes(quiz_id: int) -> dict[int, QuizQuestion]:
    return {q.id: q for q in QuizQuestion.objects.filter(quiz_id=quiz_id).select_related("parent")}


def _question_children_map(nodes: dict[int, QuizQuestion]) -> dict[int | None, list[QuizQuestion]]:
    children: dict[int | None, list[QuizQuestion]] = {}
    for node in nodes.values():
        children.setdefault(node.parent_id, []).append(node)
    for siblings in children.values():
        siblings.sort(key=lambda n: (n.position, n.id))
    return children


def _rewrite_question_positions(members: list[QuizQuestion]) -> None:
    """Park-then-assign dense positions (non-deferrable unique constraints)."""
    for i, node in enumerate(members):
        node.position = _POSITION_OFFSET + i
        node.save(update_fields=["position"])
    for i, node in enumerate(members):
        if node.position != i:
            node.position = i
            node.save(update_fields=["position"])


def _is_within_subtree(nodes: dict[int, QuizQuestion], root_id: int, node_id: int) -> bool:
    """Whether ``node_id`` is ``root_id`` or sits inside its subtree."""
    current = nodes.get(node_id)
    while current is not None:
        if current.id == root_id:
            return True
        if current.parent_id is None:
            return False
        current = nodes.get(current.parent_id)
    return False


def _resolve_question_parent(
    quiz: Quiz,
    nodes: dict[int, QuizQuestion],
    parent_id: int | None,
    *,
    exclude_id: int | None = None,
) -> QuizQuestion | None:
    if parent_id is None:
        return None
    parent = nodes.get(parent_id)
    if parent is None or parent.quiz_id != quiz.id:
        raise exceptions.ValidationError({"parent_id": "Parent question not found in this quiz."})
    if exclude_id is not None and _is_within_subtree(nodes, exclude_id, parent_id):
        raise exceptions.ValidationError(
            {"parent_id": "A question cannot be nested under itself or its descendants."}
        )
    if parent.question_type is not None:
        raise exceptions.ValidationError(
            {"parent_id": "Only grouping questions can have sub-questions."}
        )
    return parent


def _replace_question_items(
    question: QuizQuestion,
    options: list[dict[str, Any]] | None,
    match_items: list[dict[str, Any]] | None,
) -> None:
    """Wholesale-replace a leaf's option/match-item children."""
    if options is not None:
        question.options.all().delete()
        QuizQuestionOption.objects.bulk_create(
            [QuizQuestionOption(question=question, **o) for o in options]
        )
    if match_items is not None:
        question.match_items.all().delete()
        QuizQuestionMatchItem.objects.bulk_create(
            [QuizQuestionMatchItem(question=question, **m) for m in match_items]
        )


def _existing_options_payload(node: QuizQuestion) -> list[dict[str, Any]]:
    return [
        {"position": o.position, "text": o.text, "is_correct": o.is_correct}
        for o in node.options.all()
    ]


def _existing_match_items_payload(node: QuizQuestion) -> list[dict[str, Any]]:
    return [
        {"position": m.position, "left": m.left, "right": m.right} for m in node.match_items.all()
    ]


def question_document(question: QuizQuestion) -> dict[str, Any]:
    """Flat API shape for one tree node (depth added by ``questions_document``)."""
    is_leaf = question.question_type is not None
    return {
        "id": question.id,
        "parent_id": question.parent_id,
        "position": question.position,
        "title": question.title,
        "body": question.body,
        "kind": "leaf" if is_leaf else "group",
        "question_type": question.question_type,
        "selection_mode": question.selection_mode,
        "randomize_options": question.randomize_options,
        "points": str(question.points) if question.points is not None else None,
        "expected": (
            canonical_short_answer_expected(question.expected)
            if question.question_type == QuizQuestion.Type.SHORT_ANSWER
            else question.expected
        ),
        "allowed_file_types": question.allowed_file_types,
        "options": [
            {
                "id": o.id,
                "public_id": str(o.public_id),
                "position": o.position,
                "text": o.text,
                "is_correct": o.is_correct,
            }
            for o in question.options.all()
        ]
        if is_leaf and question.question_type in _TYPES_WITH_OPTIONS
        else [],
        "match_items": [
            {"id": m.id, "position": m.position, "left": m.left, "right": m.right}
            for m in question.match_items.all()
        ]
        if is_leaf and question.question_type == QuizQuestion.Type.MATCHING
        else [],
    }


def questions_document(quiz: Quiz) -> list[dict[str, Any]]:
    """The quiz's questions as a flat depth-first list (outline convention)."""
    nodes = _load_question_nodes(quiz.id)
    children_map = _question_children_map(nodes)
    out: list[dict[str, Any]] = []

    def walk(parent_key: int | None, depth: int) -> None:
        for node in children_map.get(parent_key, []):
            out.append({**question_document(node), "depth": depth})
            walk(node.id, depth + 1)

    walk(None, 0)
    return out


def create_question(
    *,
    quiz: Quiz,
    expected_revision: int | None = None,
    title: Any = None,
    body: Any = None,
    parent_id: int | None = None,
    position: int | None = None,
    points: Any = None,
    question_type: Any = None,
    selection_mode: Any = None,
    randomize_options: Any = None,
    expected: Any = None,
    options: Any = None,
    match_items: Any = None,
    allowed_file_types: Any = None,
) -> QuizQuestion:
    """Create a question node (leaf or grouping parent) in the tree."""
    title = _clean_text(title, "title", MAX_TITLE_CHARS, required=True)
    body = _clean_text(body, "body", MAX_BODY_CHARS, required=False)
    is_group = question_type is None or question_type == ""
    clean: dict[str, Any] = {}
    if is_group:
        _reject_group_leaf_fields(
            points=points,
            selection_mode=selection_mode,
            randomize_options=randomize_options,
            expected=expected,
            options=options,
            match_items=match_items,
            allowed_file_types=allowed_file_types,
        )
    else:
        clean = _validate_leaf_payload(
            question_type=question_type,
            selection_mode=selection_mode,
            randomize_options=randomize_options,
            points=points,
            expected=expected,
            options=options,
            match_items=match_items,
            allowed_file_types=allowed_file_types,
        )
    with transaction.atomic():
        locked = _lock(quiz)
        _check_revision(locked, expected_revision)
        _ensure_config_editable(locked)
        nodes = _load_question_nodes(locked.id)
        parent = _resolve_question_parent(locked, nodes, parent_id)
        parent_key = parent.id if parent else None
        siblings = _question_children_map(nodes).get(parent_key, [])
        index = len(siblings) if position is None else max(0, min(int(position), len(siblings)))
        node = QuizQuestion.objects.create(
            quiz=locked,
            parent=parent,
            title=title,
            body=body,
            position=_POSITION_OFFSET * 2,
            question_type=None if is_group else question_type,
            selection_mode=None if is_group else clean.get("selection_mode"),
            randomize_options=False if is_group else clean["randomize_options"],
            points=None if is_group else clean["points"],
            expected=None if is_group else clean.get("expected"),
            allowed_file_types=None if is_group else clean["allowed_file_types"],
        )
        nodes[node.id] = node
        _rewrite_question_positions([*siblings[:index], node, *siblings[index:]])
        if not is_group:
            _replace_question_items(node, clean.get("options"), clean.get("match_items"))
        _bump(locked)
    return node


def update_question(
    *,
    quiz: Quiz,
    question: QuizQuestion,
    expected_revision: int | None = None,
    title: Any = None,
    title_set: bool = False,
    body: Any = None,
    body_set: bool = False,
    parent_id: Any = None,
    parent_set: bool = False,
    position: Any = None,
    position_set: bool = False,
    points: Any = None,
    points_set: bool = False,
    question_type: Any = None,
    question_type_set: bool = False,
    selection_mode: Any = None,
    selection_mode_set: bool = False,
    randomize_options: Any = None,
    randomize_options_set: bool = False,
    expected: Any = None,
    expected_set: bool = False,
    options: Any = None,
    options_set: bool = False,
    match_items: Any = None,
    match_items_set: bool = False,
    allowed_file_types: Any = None,
    allowed_file_types_set: bool = False,
) -> QuizQuestion:
    """Apply a partial question edit under the quiz row lock.

    Type-bearing fields (``question_type``, ``selection_mode``,
    ``points``, ``expected``, ``options``, ``match_items``,
    ``allowed_file_types``) are validated
    against the node's *resulting* type: changing type re-validates the
    carried-over child lists, and converting leaf→group clears all leaf
    fields while group→leaf requires a full leaf payload.
    """
    with transaction.atomic():
        locked = _lock(quiz)
        _check_revision(locked, expected_revision)
        _ensure_config_editable(locked)
        node = QuizQuestion.objects.select_for_update().get(pk=question.pk, quiz=locked)
        nodes = _load_question_nodes(locked.id)
        children_map = _question_children_map(nodes)
        has_children = bool(children_map.get(node.id))

        becomes_group = question_type_set and question_type in (None, "")
        leaf_fields_set = any(
            flag
            for flag in (
                points_set,
                question_type_set,
                selection_mode_set,
                randomize_options_set,
                expected_set,
                options_set,
                match_items_set,
                allowed_file_types_set,
            )
        )

        if becomes_group:
            if node.question_type is None:
                raise exceptions.ValidationError(
                    {"question_type": "This question is already a grouping question."}
                )
            _reject_group_leaf_fields(
                points=points if points_set else None,
                selection_mode=selection_mode if selection_mode_set else None,
                randomize_options=randomize_options if randomize_options_set else None,
                expected=expected if expected_set else None,
                options=options if options_set else None,
                match_items=match_items if match_items_set else None,
                allowed_file_types=allowed_file_types if allowed_file_types_set else None,
            )
        elif leaf_fields_set:
            # Resolve the resulting leaf payload: provided values win,
            # otherwise current values carry over and are re-validated.
            new_type = question_type if question_type_set else node.question_type
            if new_type is None:
                # Node stays/becomes a group: only scalar fields allowed.
                if any(
                    flag
                    for flag in (
                        points_set,
                        selection_mode_set,
                        randomize_options_set,
                        expected_set,
                        options_set,
                        match_items_set,
                        allowed_file_types_set,
                    )
                ):
                    raise exceptions.ValidationError(
                        {"question_type": "Grouping questions cannot carry leaf fields."}
                    )
            else:
                if has_children:
                    raise exceptions.ValidationError(
                        {
                            "question_type": (
                                "A question with sub-questions cannot become a leaf; "
                                "move or delete its children first."
                            )
                        }
                    )
                old_type = node.question_type
                new_points = _validate_leaf_points(points) if points_set else node.points
                if new_points is None:
                    raise exceptions.ValidationError({"points": "Leaf questions require points."})
                # Carried-over fields only survive when the resulting type
                # uses them; type changes clear the rest (explicit values
                # still win and are re-validated, so a bad carry-over like
                # an MC key on an essay is impossible).
                new_selection = (
                    selection_mode
                    if selection_mode_set
                    else (
                        node.selection_mode
                        if new_type == QuizQuestion.Type.MULTIPLE_CHOICE
                        else None
                    )
                )
                new_randomize = (
                    randomize_options
                    if randomize_options_set
                    else (
                        node.randomize_options
                        if new_type == QuizQuestion.Type.MULTIPLE_CHOICE
                        else False
                    )
                )
                new_expected = (
                    expected
                    if expected_set
                    else (node.expected if new_type in _EXPECTED_TYPES else None)
                )
                new_options = (
                    options
                    if options_set
                    else (
                        _existing_options_payload(node) if new_type in _TYPES_WITH_OPTIONS else []
                    )
                )
                new_match_items = (
                    match_items
                    if match_items_set
                    else (
                        _existing_match_items_payload(node)
                        if new_type == QuizQuestion.Type.MATCHING
                        else []
                    )
                )
                new_allowed_file_types = (
                    allowed_file_types
                    if allowed_file_types_set
                    else (
                        node.allowed_file_types
                        if new_type == QuizQuestion.Type.FILE_UPLOAD
                        else None
                    )
                )
                clean = _validate_leaf_payload(
                    question_type=new_type,
                    selection_mode=new_selection,
                    randomize_options=new_randomize,
                    points=new_points,
                    expected=new_expected,
                    options=new_options,
                    match_items=new_match_items,
                    allowed_file_types=new_allowed_file_types,
                )
                node.question_type = new_type
                node.points = clean["points"]
                node.selection_mode = clean["selection_mode"]
                node.randomize_options = clean["randomize_options"]
                node.expected = clean["expected"]
                node.allowed_file_types = clean["allowed_file_types"]
                # Rewrite child rows on type change (sets or clears each
                # collection) or when the client sent a replacement list —
                # carried-over lists must not churn option ids.
                type_changed = question_type_set and new_type != old_type
                if type_changed:
                    _replace_question_items(
                        node, clean["options"] or [], clean["match_items"] or []
                    )
                else:
                    if options_set:
                        _replace_question_items(node, clean["options"] or [], None)
                    if match_items_set:
                        _replace_question_items(node, None, clean["match_items"] or [])
        else:
            clean = None

        if becomes_group:
            node.question_type = None
            node.points = None
            node.selection_mode = None
            node.randomize_options = False
            node.expected = None
            node.allowed_file_types = None
            node.options.all().delete()
            node.match_items.all().delete()

        if title_set:
            node.title = _clean_text(title, "title", MAX_TITLE_CHARS, required=True)
        if body_set:
            node.body = _clean_text(body, "body", MAX_BODY_CHARS, required=False)

        # --- reparent / reorder -------------------------------------------
        old_parent_key = node.parent_id
        new_parent_key = old_parent_key
        parent_changed = False
        if parent_set:
            parent = _resolve_question_parent(locked, nodes, parent_id, exclude_id=node.id)
            new_parent_key = parent.id if parent else None
            parent_changed = new_parent_key != old_parent_key
        position_changed = False
        if position_set:
            if not isinstance(position, int) or position < 0:
                raise exceptions.ValidationError({"position": "Must be a nonnegative integer."})
            position_changed = True

        if parent_changed or position_changed:
            _move_question_node(nodes, node, new_parent_key, position if position_changed else None)

        node.save()
        _bump(locked)
    return node


def _move_question_node(
    nodes: dict[int, QuizQuestion],
    node: QuizQuestion,
    new_parent_key: int | None,
    position: int | None,
) -> None:
    """Reparent/reorder ``node`` with collision-free position rewrites.

    The ``(quiz, parent, position)`` unique constraints are
    non-deferrable, so the node is parked at an offset position *before*
    its parent changes, then both touched sibling groups are renumbered
    densely (park-then-assign) — mirroring the outline discipline.
    """
    old_key = node.parent_id
    children_map = _question_children_map(nodes)

    # 1. Park the node's position while it still sits in the old group.
    node.position = _POSITION_OFFSET * 2
    node.save(update_fields=["position"])

    # 2. Move it to the new parent (parked position cannot collide).
    if new_parent_key != old_key:
        node.parent_id = new_parent_key
        node.parent = nodes.get(new_parent_key) if new_parent_key is not None else None
        node.save(update_fields=["parent", "parent_id"])

    # 3. Renumber the old sibling group without the node.
    old_siblings = [s for s in children_map.get(old_key, []) if s.id != node.id]
    _rewrite_question_positions(old_siblings)

    # 4. Insert the node into the new sibling group at the requested
    #    index (append when ``position`` is None) and renumber.
    new_siblings = [s for s in children_map.get(new_parent_key, []) if s.id != node.id]
    if position is None:
        ordered = [*new_siblings, node]
    else:
        index = max(0, min(position, len(new_siblings)))
        ordered = [*new_siblings[:index], node, *new_siblings[index:]]
    _rewrite_question_positions(ordered)


def delete_question(
    *,
    quiz: Quiz,
    question: QuizQuestion,
    expected_revision: int | None = None,
    confirm_subtree: bool = False,
) -> int:
    """Delete a question node; subtree deletes require ``confirm_subtree``.

    Returns the number of question nodes removed (child option/match
    rows cascade with them).
    """
    with transaction.atomic():
        locked = _lock(quiz)
        _check_revision(locked, expected_revision)
        _ensure_config_editable(locked)
        node = QuizQuestion.objects.select_for_update().get(pk=question.pk, quiz=locked)
        nodes = _load_question_nodes(locked.id)
        old_parent_key = node.parent_id
        subtree_ids = [node.id]
        if QuizQuestion.objects.filter(parent=node).exists():
            if not confirm_subtree:
                raise exceptions.ValidationError(
                    {"confirm_subtree": "Has sub-questions; confirm subtree delete."}
                )
            frontier = [node.id]
            while frontier:
                children = list(
                    QuizQuestion.objects.filter(parent_id__in=frontier).values_list("id", flat=True)
                )
                subtree_ids.extend(children)
                frontier = children
        QuizQuestion.objects.filter(id__in=subtree_ids).delete()
        # Keep the former sibling group's positions dense (outline parity).
        remaining = sorted(
            (
                n
                for n in nodes.values()
                if n.parent_id == old_parent_key and n.id not in subtree_ids
            ),
            key=lambda n: (n.position, n.id),
        )
        _rewrite_question_positions(remaining)
        _bump(locked)
    return len(subtree_ids)


def _validate_publishable_tree(quiz: Quiz) -> list[str]:
    """Return human-readable publish blockers; empty means publishable.

    Re-validates every persisted leaf through ``_validate_leaf_payload``
    (not just the hand-picked publish rules) so corrupt or legacy rows
    cannot slip through, and flags any node unreachable from the root —
    bad parent links and cycles are publish blockers, not silent skips.
    """
    nodes = _load_question_nodes(quiz.id)
    children_map = _question_children_map(nodes)
    problems: list[str] = []
    leaf_total = Decimal("0")
    leaf_count = 0
    visited: set[int] = set()

    def walk(parent_key: int | None) -> None:
        nonlocal leaf_total, leaf_count
        for node in children_map.get(parent_key, []):
            visited.add(node.id)
            label = node.title or f"Question {node.id}"
            if children_map.get(node.id):
                if node.question_type is not None:
                    problems.append(f"'{label}' has sub-questions and cannot carry leaf fields.")
                walk(node.id)
                continue
            if node.question_type is None:
                problems.append(f"'{label}' is an empty group; add questions or delete it.")
                continue
            leaf_count += 1
            if node.points is not None:
                leaf_total += node.points
            try:
                _validate_leaf_payload(
                    question_type=node.question_type,
                    selection_mode=node.selection_mode,
                    randomize_options=node.randomize_options,
                    points=node.points,
                    expected=node.expected,
                    options=_existing_options_payload(node),
                    match_items=_existing_match_items_payload(node),
                    allowed_file_types=node.allowed_file_types,
                )
            except exceptions.ValidationError as exc:
                detail = exc.detail
                groups = detail.values() if isinstance(detail, dict) else [detail]
                for group in groups:
                    messages = group if isinstance(group, list) else [group]
                    for message in messages:
                        problems.append(f"'{label}': {message}")

    walk(None)
    for node in nodes.values():
        if node.id not in visited:
            problems.append(
                f"Question {node.id} ('{node.title}') is not reachable from the quiz root."
            )
    if leaf_count == 0:
        problems.append("The quiz has no questions.")
    elif leaf_total != quiz.assignment.points_possible:
        maximum_label = "LMS maximum points" if quiz.assignment.lms_linked else "maximum points"
        problems.append(
            f"Leaf points total {leaf_total} does not equal the {maximum_label} "
            f"({quiz.assignment.points_possible})."
        )
    return problems


def publish_quiz(*, quiz: Quiz, expected_revision: int | None = None) -> Quiz:
    """Validate the whole tree and mark the quiz published.

    Publish is all-or-nothing: every blocker is reported together.
    Configuration stays locked while published (``_ensure_config_editable``);
    unpublish returns to draft while no attempts exist (Phase 27 adds
    the attempt guard).
    """
    with transaction.atomic():
        locked = _lock(quiz)
        _check_revision(locked, expected_revision)
        if locked.state == Quiz.State.PUBLISHED:
            raise ConflictError("The quiz is already published.")
        problems = _validate_publishable_tree(locked)
        if problems:
            raise exceptions.ValidationError(
                {"detail": "Cannot publish quiz: " + "; ".join(problems) + "."}
            )
        locked.state = Quiz.State.PUBLISHED
        _bump(locked, ["state"])
    return locked


def unpublish_quiz(*, quiz: Quiz, expected_revision: int | None = None) -> Quiz:
    """Return a published quiz to draft so its tree can be edited.

    Blocked once learner attempts exist — published questions are part
    of the attempt contract, so config edits after takeoff are not
    allowed (Phase 27).
    """
    with transaction.atomic():
        locked = _lock(quiz)
        _check_revision(locked, expected_revision)
        if locked.state != Quiz.State.PUBLISHED:
            raise ConflictError("Only a published quiz can be unpublished.")
        if QuizAttempt.objects.filter(quiz=locked).exists():
            raise ConflictError("This quiz has learner attempts and can no longer be unpublished.")
        locked.state = Quiz.State.DRAFT
        _bump(locked, ["state"])
    return locked
