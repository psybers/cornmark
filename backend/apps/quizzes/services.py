"""Quiz services (P25-01, PLAN.md M8 / ADR 0076).

Owns the ``Quiz`` lifecycle: creation validates the linked LMS
assignment is free of any other CornMark grading feature (exam
template/outline/submissions, code project, PDF assignment, or another
quiz), and resolves the effective open/due window (override else
Canvas cached ``unlock_at``/``due_at``).

Every mutation serializes on the ``Quiz`` row lock and bumps
``revision``; callers may pass ``expected_revision`` for
compare-and-swap conflict detection — the same pattern as
``apps.pdfassignments.services``. Authorization (course membership;
instructors *and* TAs for this domain per the M5 broadening) is
enforced at the API layer.
"""

from datetime import datetime
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.courses.models import Course
from apps.lms.models import Assignment
from apps.quizzes.models import Quiz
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


def _assignment_in_use(assignment: Assignment) -> bool:
    """Whether the LMS assignment already carries another CornMark feature.

    Mirrors the guards in ``apps.pdfassignments.services``,
    ``apps.projects.services``, and ``apps.exams.services``: an exam
    template, any outline question, any submission, a code project, a
    PDF assignment, or a quiz profile all mean the assignment is taken.
    """
    from apps.exams.models import ExamTemplate
    from apps.projects.models import CodeProject

    return (
        assignment.ingestion_mode in ("uploaded_scans", "student_uploads")
        or ExamTemplate.objects.filter(assignment=assignment).exists()
        or assignment.outline_questions.exists()
        or assignment.submissions.exists()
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
    description: Any = None,
) -> Quiz:
    """Create a quiz profile linked to an existing course assignment."""
    _validate_schedule(open_at, due_at)
    description = _validate_description(description)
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
                description=description,
            )
    except IntegrityError as exc:
        # The exists() race: the assignment OneToOne is the authoritative guard.
        raise ConflictError("This assignment already has a quiz.") from exc


def update_quiz(
    *,
    quiz: Quiz,
    expected_revision: int | None = None,
    open_at: Any = None,
    open_at_set: bool = False,
    due_at: Any = None,
    due_at_set: bool = False,
    description: Any = None,
    description_set: bool = False,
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
        fields: list[str] = []
        if open_at_set:
            locked.open_at = open_at
            fields.append("open_at")
        if due_at_set:
            locked.due_at = due_at
            fields.append("due_at")
        if description_set:
            locked.description = _validate_description(description)
            fields.append("description")
        _bump(locked, fields)
    return locked


def delete_quiz(*, quiz: Quiz, expected_revision: int | None = None) -> None:
    """Delete a profile that has no learner work.

    Question/attempt existence checks land with those models in
    Phases 26-27; the revision guard and row lock are in place now.
    """
    with transaction.atomic():
        locked = _lock(quiz)
        _check_revision(locked, expected_revision)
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
    return not (due_at is not None and moment > due_at)
