"""Quiz extension services (ADRs 0114 and 0138).

Staff-managed per-learner accommodations layered on the quiz's
effective window and optional time limit, with mutations governed by the
course extension-management policy. Quizzes have no group
submissions, so every extension targets a roster ``Enrollment``
directly; every mutation serializes on the ``Quiz`` row lock shared
with attempt intake.

``extended_due_at`` is an optional absolute deadline — the later of the
quiz's effective due and this value wins for that learner's attempt
window, so an extension can never shorten the schedule.
``extra_time_minutes`` is the learner's total timed-attempt
accommodation. At least one grant must be present.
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
from apps.quizzes.models import Quiz, QuizAttempt, QuizExtension, QuizRelease
from config.exceptions import ConflictError

# API-only target selector kept for symmetry with the PDF/project
# extension endpoints; quizzes have no groups so it always resolves to
# the enrollment itself.
LEARNER_TARGET_TYPE = "learner"

# Generous accommodation bound — one week — applied when a grant is
# created or changed. Legacy accumulated totals above this bound are
# preserved by migration and may remain effective until edited.
MAX_EXTRA_TIME_MINUTES = 10_080


def _lock_quiz(quiz: Quiz) -> Quiz:
    return quiz_services._lock(quiz)


def _lock_target_attempt(quiz: Quiz, enrollment_id: int) -> QuizAttempt | None:
    """Lock the target attempt before the quiz, preserving attempt→quiz order."""
    return (
        QuizAttempt.objects.select_for_update()
        .filter(quiz=quiz, enrollment_id=enrollment_id)
        .first()
    )


def _base_due_at(quiz: Quiz) -> Any:
    """The quiz's effective due date before any extension."""
    return quiz.effective_window()[1]


def _clean_extra_time_minutes(value: Any, *, enforce_maximum: bool) -> int | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 1
        or (enforce_maximum and value > MAX_EXTRA_TIME_MINUTES)
    ):
        maximum = f" up to {MAX_EXTRA_TIME_MINUTES}" if enforce_maximum else ""
        raise exceptions.ValidationError(
            {"extra_time_minutes": f"Enter a positive whole number of minutes{maximum}."}
        )
    return value


def _clean_extended_due_at(quiz: Quiz, value: Any) -> Any:
    if value is None:
        return None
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


def _validate_grants(
    quiz: Quiz,
    extra_time_minutes: Any,
    extended_due_at: Any,
    *,
    validate_due: bool,
    validate_extra: bool = True,
) -> tuple[int | None, Any]:
    extra = _clean_extra_time_minutes(extra_time_minutes, enforce_maximum=validate_extra)
    # Updates may carry an unchanged ``extended_due_at`` that has since
    # elapsed or fallen behind a moved quiz due date;
    # ``effective_due_at`` already resolves stale values via ``max()``,
    # so only newly supplied values need the later-than/future checks.
    due_at = _clean_extended_due_at(quiz, extended_due_at) if validate_due else extended_due_at
    if extra is None and due_at is None:
        raise exceptions.ValidationError(
            {"detail": "Provide extra_time_minutes and/or extended_due_at."}
        )
    return extra, due_at


def _validate_extra_time_change(
    quiz: Quiz, old_minutes: int | None, new_minutes: int | None
) -> None:
    """Guard stateful accommodation changes before the extension write."""
    if old_minutes == new_minutes:
        return
    if QuizRelease.objects.filter(quiz=quiz).exists():
        raise ConflictError("Grades have been released; extra time can no longer be adjusted.")
    increased = (new_minutes or 0) > (old_minutes or 0)
    if increased and quiz.time_limit_minutes is None:
        raise ConflictError("This quiz has no time limit; extra time does not apply.")


def _apply_extra_time_transition(
    *,
    quiz: Quiz,
    attempt: QuizAttempt | None,
    old_minutes: int | None,
    new_minutes: int | None,
    actor: User | None,
) -> None:
    """Apply reopen/reclose side effects for a changed total grant."""
    if old_minutes == new_minutes:
        return
    from apps.quizzes import attempts as attempt_services

    attempt_services.apply_extra_time_transition(
        quiz=quiz,
        attempt=attempt,
        old_minutes=old_minutes,
        new_minutes=new_minutes,
        actor=actor,
    )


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
    extra_time_minutes: Any = None,
    extended_due_at: Any = None,
    actor: User | None = None,
) -> QuizExtension:
    """Create one extension for a quiz learner."""
    if target_type not in ("student", LEARNER_TARGET_TYPE):
        raise exceptions.ValidationError({"target_type": "Unknown extension target."})
    enrollment = _resolve_enrollment(quiz, target_id)
    with transaction.atomic():
        # Lock attempt before quiz (the ordering used by attempt writers),
        # then the quiz lock blocks attempt creation while the grant is applied.
        attempt = _lock_target_attempt(quiz, enrollment.pk)
        locked = _lock_quiz(quiz)
        extra, due_at = _validate_grants(
            locked, extra_time_minutes, extended_due_at, validate_due=True
        )
        _validate_extra_time_change(locked, None, extra)
        try:
            with transaction.atomic():
                extension = QuizExtension.objects.create(
                    quiz=locked,
                    enrollment=enrollment,
                    extra_time_minutes=extra,
                    extended_due_at=due_at,
                    created_by=actor,
                )
        except IntegrityError as exc:
            raise ConflictError("This learner already has an extension for this quiz.") from exc
        _apply_extra_time_transition(
            quiz=locked,
            attempt=attempt,
            old_minutes=None,
            new_minutes=extra,
            actor=actor,
        )
        return extension


def update_extension(
    *,
    extension: QuizExtension,
    extra_time_minutes: Any = None,
    extra_time_minutes_set: bool = False,
    extended_due_at: Any = None,
    extended_due_at_set: bool = False,
    actor: User | None = None,
) -> QuizExtension:
    """Apply a partial grant edit under the quiz row lock."""
    with transaction.atomic():
        attempt = _lock_target_attempt(extension.quiz, extension.enrollment_id)
        locked_quiz = _lock_quiz(extension.quiz)
        locked = QuizExtension.objects.select_for_update().get(pk=extension.pk)
        merged_extra = extra_time_minutes if extra_time_minutes_set else locked.extra_time_minutes
        merged_due_at = extended_due_at if extended_due_at_set else locked.extended_due_at
        due_changed = extended_due_at_set and merged_due_at != locked.extended_due_at
        extra_changed = extra_time_minutes_set and merged_extra != locked.extra_time_minutes
        extra, due_at = _validate_grants(
            locked_quiz,
            merged_extra,
            merged_due_at,
            validate_due=due_changed,
            validate_extra=extra_changed,
        )
        _validate_extra_time_change(locked_quiz, locked.extra_time_minutes, extra)
        old_minutes = locked.extra_time_minutes
        locked.extra_time_minutes = extra
        locked.extended_due_at = due_at
        locked.save(update_fields=["extra_time_minutes", "extended_due_at", "updated_at"])
        _apply_extra_time_transition(
            quiz=locked_quiz,
            attempt=attempt,
            old_minutes=old_minutes,
            new_minutes=extra,
            actor=actor,
        )
    return locked


def delete_extension(*, extension: QuizExtension, actor: User | None = None) -> None:
    """Remove an extension; in-flight attempts keep their recorded work."""
    with transaction.atomic():
        attempt = _lock_target_attempt(extension.quiz, extension.enrollment_id)
        locked_quiz = _lock_quiz(extension.quiz)
        locked = QuizExtension.objects.select_for_update().filter(pk=extension.pk).first()
        if locked is None:
            # A concurrent delete already completed; deletion is idempotent.
            return
        old_minutes = locked.extra_time_minutes
        _validate_extra_time_change(locked_quiz, old_minutes, None)
        locked.delete()
        _apply_extra_time_transition(
            quiz=locked_quiz,
            attempt=attempt,
            old_minutes=old_minutes,
            new_minutes=None,
            actor=actor,
        )


# --- Learner-scope resolution ---


def extension_for(quiz: Quiz, enrollment_id: int) -> QuizExtension | None:
    """The extension governing one learner's attempt window, if any."""
    return (
        QuizExtension.objects.filter(quiz=quiz, enrollment_id=enrollment_id)
        .select_related("quiz", "enrollment")
        .first()
    )


def extra_time_for_extension(extension: QuizExtension | None) -> int:
    """Extra minutes carried by one already-resolved extension."""
    if extension is None or extension.extra_time_minutes is None:
        return 0
    return extension.extra_time_minutes


def extra_time_for_attempt(attempt: QuizAttempt) -> int:
    """Current extension-granted extra minutes for one attempt."""
    return extra_time_for_extension(extension_for(attempt.quiz, attempt.enrollment_id))


def extensions_by_enrollment_ids(quiz: Quiz, enrollment_ids: list[int]) -> dict[int, QuizExtension]:
    """Bulk extension rows for one quiz keyed by enrollment id."""
    if not enrollment_ids:
        return {}
    return {
        extension.enrollment_id: extension
        for extension in QuizExtension.objects.filter(
            quiz=quiz, enrollment_id__in=enrollment_ids
        ).select_related("quiz", "enrollment")
    }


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
    if extension is not None and extension.extended_due_at is not None:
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
    return {
        eid: (max(base, extended[eid]) if eid in extended and extended[eid] is not None else base)
        for eid in enrollment_ids
    }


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
        "extra_time_minutes": extension.extra_time_minutes,
        "extended_due_at": extension.extended_due_at,
        "effective_due_at": (
            max(base_due, extension.extended_due_at)
            if base_due is not None and extension.extended_due_at is not None
            else base_due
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
