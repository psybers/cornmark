"""Quiz extension services (ADR 0114).

Instructor-managed per-learner due-date grants layered on the quiz's
effective window. Quizzes have no group submissions, so every
extension targets a roster ``Enrollment`` directly; every mutation
serializes on the ``Quiz`` row lock shared with attempt intake.

``extended_due_at`` is an absolute deadline — the later of the quiz's
effective due and this value wins for that learner's attempt window,
so an extension can never shorten the schedule. Per-attempt extra time
on timed quizzes (ADR 0113) remains a separate, attempt-scoped grant.
"""

from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import Enrollment
from apps.quizzes import services as quiz_services
from apps.quizzes.models import Quiz, QuizExtension
from config.exceptions import ConflictError

# API-only target selector kept for symmetry with the PDF/project
# extension endpoints; quizzes have no groups so it always resolves to
# the enrollment itself.
LEARNER_TARGET_TYPE = "learner"


def _lock_quiz(quiz: Quiz) -> Quiz:
    return quiz_services._lock(quiz)


def _base_due_at(quiz: Quiz) -> Any:
    """The quiz's effective due date before any extension."""
    return quiz.effective_window()[1]


def _clean_extended_due_at(quiz: Quiz, value: Any) -> Any:
    if value is None:
        raise exceptions.ValidationError({"extended_due_at": "An extended due date is required."})
    base_due = _base_due_at(quiz)
    if base_due is None:
        raise exceptions.ValidationError(
            {"extended_due_at": "This quiz has no due date to extend."}
        )
    if value <= base_due:
        raise exceptions.ValidationError(
            {"extended_due_at": "Must be later than the quiz due date."}
        )
    if value <= timezone.now():
        raise exceptions.ValidationError({"extended_due_at": "Must be in the future."})
    return value


def _validate_grant(quiz: Quiz, extended_due_at: Any, *, validate_due: bool) -> Any:
    # Updates may carry an unchanged ``extended_due_at`` that has since
    # elapsed or fallen behind a moved quiz due date;
    # ``effective_due_at`` already resolves stale values via ``max()``,
    # so only newly supplied values need the later-than/future checks.
    return _clean_extended_due_at(quiz, extended_due_at) if validate_due else extended_due_at


def _resolve_enrollment(quiz: Quiz, target_id: int) -> Enrollment:
    enrollment = (
        Enrollment.objects.filter(pk=target_id, course=quiz.course)
        .select_related("student", "course")
        .first()
    )
    if enrollment is None or enrollment.state != Enrollment.State.ACTIVE:
        raise exceptions.ValidationError({"target_id": "Student not found in this course."})
    return enrollment


def create_extension(
    *,
    quiz: Quiz,
    target_type: str,
    target_id: int,
    extended_due_at: Any,
    actor: User | None = None,
) -> QuizExtension:
    """Create one extension for a quiz learner."""
    with transaction.atomic():
        locked = _lock_quiz(quiz)
        if target_type not in ("student", LEARNER_TARGET_TYPE):
            raise exceptions.ValidationError({"target_type": "Unknown extension target."})
        enrollment = _resolve_enrollment(locked, target_id)
        due_at = _validate_grant(locked, extended_due_at, validate_due=True)
        try:
            with transaction.atomic():
                return QuizExtension.objects.create(
                    quiz=locked,
                    enrollment=enrollment,
                    extended_due_at=due_at,
                    created_by=actor,
                )
        except IntegrityError as exc:
            raise ConflictError("This learner already has an extension for this quiz.") from exc


def update_extension(
    *,
    extension: QuizExtension,
    extended_due_at: Any = None,
    extended_due_at_set: bool = False,
) -> QuizExtension:
    """Apply a partial grant edit under the quiz row lock."""
    with transaction.atomic():
        locked_quiz = _lock_quiz(extension.quiz)
        locked = QuizExtension.objects.select_for_update().get(pk=extension.pk)
        merged_due_at = extended_due_at if extended_due_at_set else locked.extended_due_at
        due_changed = extended_due_at_set and merged_due_at != locked.extended_due_at
        due_at = _validate_grant(locked_quiz, merged_due_at, validate_due=due_changed)
        if due_at is None:
            raise exceptions.ValidationError(
                {"extended_due_at": "An extended due date is required."}
            )
        locked.extended_due_at = due_at
        locked.save(update_fields=["extended_due_at", "updated_at"])
    return locked


def delete_extension(*, extension: QuizExtension) -> None:
    """Remove an extension; in-flight attempts keep their recorded state."""
    with transaction.atomic():
        _lock_quiz(extension.quiz)
        QuizExtension.objects.filter(pk=extension.pk).delete()


# --- Learner-scope resolution ---


def extension_for(quiz: Quiz, enrollment_id: int) -> QuizExtension | None:
    """The extension governing one learner's attempt window, if any."""
    return (
        QuizExtension.objects.filter(quiz=quiz, enrollment_id=enrollment_id)
        .select_related("quiz", "enrollment")
        .first()
    )


def extensions_by_quiz(
    quizzes: list[Quiz] | QuerySet[Quiz], enrollment: Enrollment
) -> dict[int, QuizExtension]:
    """Current-scope extensions keyed by quiz id for one learner."""
    quiz_list = list(quizzes)
    if not quiz_list:
        return {}
    return {
        ext.quiz_id: ext
        for ext in QuizExtension.objects.filter(
            quiz__in=quiz_list, enrollment=enrollment
        ).select_related("quiz", "enrollment")
    }


def effective_due_for_extension(quiz: Quiz, extension: QuizExtension | None) -> Any:
    """Deadline for one scope given a pre-resolved extension.

    When the quiz has no effective due at all the extension is inert —
    there is nothing to extend (same rule as projects/PDF assignments).
    """
    base_due = _base_due_at(quiz)
    if base_due is None:
        return None
    if extension is not None:
        return max(base_due, extension.extended_due_at)
    return base_due


def effective_due_at(quiz: Quiz, enrollment_id: int) -> Any:
    """Deadline for one learner's attempt window; extensions only extend."""
    return effective_due_for_extension(quiz, extension_for(quiz, enrollment_id))


def effective_dues_for_enrollments(quiz: Quiz, enrollment_ids: list[int]) -> dict[int, Any]:
    """Bulk ``effective_due_at`` for one quiz's learners (two queries)."""
    base = _base_due_at(quiz)
    if base is None:
        return {eid: None for eid in enrollment_ids}
    extended = dict(
        QuizExtension.objects.filter(quiz=quiz, enrollment_id__in=enrollment_ids).values_list(
            "enrollment_id", "extended_due_at"
        )
    )
    return {eid: max(base, extended[eid]) if eid in extended else base for eid in enrollment_ids}


# --- Staff documents ---


def extension_document(extension: QuizExtension) -> dict[str, Any]:
    """Staff-facing extension document (instructor + TA reads)."""
    quiz = extension.quiz
    enrollment = extension.enrollment
    base_due = _base_due_at(quiz)
    return {
        "id": extension.id,
        "quiz_id": quiz.id,
        "quiz_name": quiz.assignment.name,
        "quiz_due_at": base_due,
        "target": {
            "type": "student",
            "id": enrollment.pk,
            "name": enrollment.display_name,
            "members": [],
        },
        "extended_due_at": extension.extended_due_at,
        "effective_due_at": (
            max(base_due, extension.extended_due_at) if base_due is not None else None
        ),
        "created_by_email": extension.created_by.email if extension.created_by else None,
        "created_at": extension.created_at,
        "updated_at": extension.updated_at,
    }


def course_extensions(course: Course) -> QuerySet[QuizExtension]:
    """All extensions in a course, with target/quiz display data."""
    return (
        QuizExtension.objects.filter(quiz__course=course)
        .select_related(
            "quiz__assignment",
            "quiz__course",
            "enrollment__student",
            "enrollment__course",
            "created_by",
        )
        .order_by("quiz_id", "id")
    )
