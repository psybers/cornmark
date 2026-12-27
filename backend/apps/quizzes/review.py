"""Quiz review/export readiness summaries.

The counts mirror quiz export's roster-disposition rules: only active
course enrollments are in scope, in-progress and missing attempts are
never zero-filled, and submitted attempts with any non-excluded leaf
still ungraded are incomplete rather than silently exportable.
"""

from django.db.models import Count, Q

from apps.lms.models import Enrollment
from apps.quizzes.models import (
    Quiz,
    QuizAnswerGrade,
    QuizAttempt,
    QuizQuestion,
    QuizRegradeRequest,
)


def review_readiness(*, quiz: Quiz) -> dict[str, int]:
    """Compact staff readiness counts for one quiz.

    ``provider_ineligible_exportable_totals`` is informational: export
    batch creation historically keeps every complete active-roster row
    in scope and records provider write failures per item, while staff
    still need to know how many otherwise complete rows cannot map back
    to the course's provider roster before confirming an external write.
    """
    active_enrollments = Enrollment.objects.filter(
        course=quiz.course, state=Enrollment.State.ACTIVE
    )
    active_count = active_enrollments.count()
    attempt_rows = list(
        QuizAttempt.objects.filter(quiz=quiz, enrollment__in=active_enrollments).values(
            "id",
            "enrollment_id",
            "state",
            "enrollment__student__connection_id",
            "enrollment__student__manually_added",
        )
    )
    submitted_ids = [
        row["id"] for row in attempt_rows if row["state"] == QuizAttempt.State.SUBMITTED
    ]
    in_progress_count = sum(
        1 for row in attempt_rows if row["state"] == QuizAttempt.State.IN_PROGRESS
    )
    attempted_enrollments = {row["enrollment_id"] for row in attempt_rows}
    leaf_count = QuizQuestion.objects.filter(quiz=quiz, question_type__isnull=False).count()
    grade_counts = {
        row["attempt_id"]: row
        for row in QuizAnswerGrade.objects.filter(attempt_id__in=submitted_ids)
        .values("attempt_id")
        .annotate(
            graded=Count("id", filter=Q(state=QuizAnswerGrade.State.GRADED)),
            excluded=Count("id", filter=Q(state=QuizAnswerGrade.State.EXCLUDED)),
        )
    }

    ungraded_items = 0
    fully_graded = 0
    provider_ineligible_exportable = 0
    course_connection_id = quiz.course.lms_connection_id
    submitted_by_id = {
        row["id"]: row for row in attempt_rows if row["state"] == QuizAttempt.State.SUBMITTED
    }
    for attempt_id in submitted_ids:
        counts = grade_counts.get(attempt_id)
        graded = int(counts["graded"]) if counts is not None else 0
        excluded = int(counts["excluded"]) if counts is not None else 0
        ungraded = max(0, leaf_count - graded - excluded)
        ungraded_items += ungraded
        if ungraded == 0:
            fully_graded += 1
            row = submitted_by_id[attempt_id]
            if (
                row["enrollment__student__manually_added"]
                or row["enrollment__student__connection_id"] is None
                or course_connection_id is None
                or row["enrollment__student__connection_id"] != course_connection_id
            ):
                provider_ineligible_exportable += 1

    submitted_count = len(submitted_ids)
    return {
        "active_enrollments": active_count,
        "submitted_attempts": submitted_count,
        "in_progress_attempts": in_progress_count,
        "no_attempts": active_count - len(attempted_enrollments),
        "fully_graded_submitted_attempts": fully_graded,
        "incomplete_submitted_attempts": submitted_count - fully_graded,
        "ungraded_items": ungraded_items,
        "open_regrade_requests": QuizRegradeRequest.objects.filter(
            quiz=quiz, status=QuizRegradeRequest.Status.PENDING
        ).count(),
        "provider_ineligible_exportable_totals": provider_ineligible_exportable,
    }
