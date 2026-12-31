"""Quiz review/export readiness summaries.

The counts mirror quiz export's roster-disposition rules: only active
course enrollments are in scope, in-progress and missing attempts are
never zero-filled, and submitted attempts with any non-excluded leaf
still ungraded are incomplete rather than silently exportable.
"""

from collections.abc import Iterable
from typing import Any, cast

from django.db.models import Count, Q

from apps.lms.models import Enrollment
from apps.quizzes.models import (
    Quiz,
    QuizAnswerGrade,
    QuizAttempt,
    QuizQuestion,
    QuizRegradeRequest,
)


def review_readiness_for_quizzes(*, quizzes: Iterable[Quiz]) -> dict[int, dict[str, int]]:
    """Bulk staff readiness counts keyed by quiz id.

    This is the batched implementation of ``review_readiness``: the same
    active-enrollment, submitted-attempt, leaf-completion, provider-eligibility,
    and open-regrade definitions without one query set per quiz.
    """
    quiz_list = list(quizzes)
    quiz_ids = [quiz.pk for quiz in quiz_list]
    if not quiz_ids:
        return {}

    course_ids = {quiz.course_id for quiz in quiz_list}
    active_counts = {
        row["course_id"]: int(row["total"])
        for row in Enrollment.objects.filter(
            course_id__in=course_ids, state=Enrollment.State.ACTIVE
        )
        .values("course_id")
        .annotate(total=Count("id"))
    }
    leaf_counts = {
        row["quiz_id"]: int(row["total"])
        for row in QuizQuestion.objects.filter(quiz_id__in=quiz_ids, question_type__isnull=False)
        .values("quiz_id")
        .annotate(total=Count("id"))
    }
    regrade_counts = {
        row["quiz_id"]: int(row["total"])
        for row in QuizRegradeRequest.objects.filter(
            quiz_id__in=quiz_ids, status=QuizRegradeRequest.Status.PENDING
        )
        .values("quiz_id")
        .annotate(total=Count("id"))
    }

    attempt_rows = cast(
        list[dict[str, Any]],
        list(
            QuizAttempt.objects.filter(
                quiz_id__in=quiz_ids, enrollment__state=Enrollment.State.ACTIVE
            ).values(
                "id",
                "quiz_id",
                "enrollment_id",
                "enrollment__course_id",
                "state",
                "enrollment__student__connection_id",
                "enrollment__student__manually_added",
            )
        ),
    )
    rows_by_quiz: dict[int, list[dict[str, Any]]] = {quiz_id: [] for quiz_id in quiz_ids}
    quiz_course_ids = {quiz.pk: quiz.course_id for quiz in quiz_list}
    for row in attempt_rows:
        # The quiz/attempt service invariant already keeps these aligned;
        # checking the loaded course id preserves the single-quiz helper's
        # exact active-course-enrollment scope even for legacy inconsistent
        # rows.
        if row["enrollment__course_id"] == quiz_course_ids[int(row["quiz_id"])]:
            rows_by_quiz[int(row["quiz_id"])].append(row)

    submitted_ids = [
        int(row["id"])
        for row in attempt_rows
        if row["state"] == QuizAttempt.State.SUBMITTED
        and row["enrollment__course_id"] == quiz_course_ids[int(row["quiz_id"])]
    ]
    grade_counts = {
        int(row["attempt_id"]): row
        for row in QuizAnswerGrade.objects.filter(attempt_id__in=submitted_ids)
        .values("attempt_id")
        .annotate(
            graded=Count("id", filter=Q(state=QuizAnswerGrade.State.GRADED)),
            excluded=Count("id", filter=Q(state=QuizAnswerGrade.State.EXCLUDED)),
        )
    }

    readiness: dict[int, dict[str, int]] = {}
    for quiz in quiz_list:
        rows = rows_by_quiz[quiz.pk]
        quiz_submitted = [row for row in rows if row["state"] == QuizAttempt.State.SUBMITTED]
        in_progress_count = sum(1 for row in rows if row["state"] == QuizAttempt.State.IN_PROGRESS)
        attempted_enrollments = {int(row["enrollment_id"]) for row in rows}
        leaf_count = leaf_counts.get(quiz.pk, 0)
        course_connection_id = quiz.course.lms_connection_id

        ungraded_items = 0
        fully_graded = 0
        provider_ineligible_exportable = 0
        for row in quiz_submitted:
            counts = grade_counts.get(int(row["id"]))
            graded = int(counts["graded"]) if counts is not None else 0
            excluded = int(counts["excluded"]) if counts is not None else 0
            ungraded = max(0, leaf_count - graded - excluded)
            ungraded_items += ungraded
            if ungraded == 0:
                fully_graded += 1
                if (
                    row["enrollment__student__manually_added"]
                    or row["enrollment__student__connection_id"] is None
                    or course_connection_id is None
                    or row["enrollment__student__connection_id"] != course_connection_id
                ):
                    provider_ineligible_exportable += 1

        submitted_count = len(quiz_submitted)
        active_count = active_counts.get(quiz.course_id, 0)
        readiness[quiz.pk] = {
            "active_enrollments": active_count,
            "submitted_attempts": submitted_count,
            "in_progress_attempts": in_progress_count,
            "no_attempts": active_count - len(attempted_enrollments),
            "fully_graded_submitted_attempts": fully_graded,
            "incomplete_submitted_attempts": submitted_count - fully_graded,
            "ungraded_items": ungraded_items,
            "open_regrade_requests": regrade_counts.get(quiz.pk, 0),
            "provider_ineligible_exportable_totals": provider_ineligible_exportable,
        }
    return readiness


def review_readiness(*, quiz: Quiz) -> dict[str, int]:
    """Compact staff readiness counts for one quiz.

    ``provider_ineligible_exportable_totals`` is informational: export
    batch creation historically keeps every complete active-roster row
    in scope and records provider write failures per item, while staff
    still need to know how many otherwise complete rows cannot map back
    to the course's provider roster before confirming an external write.
    """
    return review_readiness_for_quizzes(quizzes=[quiz])[quiz.pk]
