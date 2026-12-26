"""PDF-assignment grade release + learner grade documents (ADR 0115).

Mirrors the exam grade-release surface (ADR 0070): a course-wide,
permanent-open ``PdfAssignmentGradeRelease`` gates the learner grade
document, which exposes the caller's own active attempt's per-leaf
scores, selected rubric items, adjustments, comments, and regrade-request
history. Group submissions resolve through ``learner_submission_for`` so
members see the shared attempt's grades.
"""

from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments.services import leaf_questions_in_outline_order
from apps.courses import regrade_windows
from apps.grading import services as grading_services
from apps.grading.models import GradingResult
from apps.grading.services import ZERO
from apps.lms.assignment_points import POINT_QUANTUM
from apps.lms.models import Enrollment, Submission
from apps.pdfassignments import answer_crops, uploads
from apps.pdfassignments.models import PdfAssignment, PdfAssignmentGradeRelease
from apps.penalties import services as penalties_services


def pdf_grade_release(*, pdf: PdfAssignment) -> PdfAssignmentGradeRelease | None:
    """The assignment's grade-release row, if staff have released it."""
    return PdfAssignmentGradeRelease.objects.filter(pdf_assignment=pdf).first()


def release_pdf_grades(*, pdf: PdfAssignment, actor: User) -> PdfAssignmentGradeRelease:
    """Permanently release this PDF assignment's grades to learners.

    Idempotent like ``grading.services.release_exam_grades``: a second
    call returns the existing row unchanged. Release never writes to the
    LMS and never un-releases.
    """
    with transaction.atomic():
        # Intake and learner page-selection writes serialize on the pdf
        # row lock. Taking the same lock here makes release linearizable
        # with an in-flight upload/selection edit: whichever transaction
        # acquires the row first commits its side of the boundary before
        # the other evaluates the release row.
        locked = PdfAssignment.objects.select_for_update().get(pk=pdf.pk)
        release, created = PdfAssignmentGradeRelease.objects.get_or_create(
            pdf_assignment=locked,
            defaults={"released_at": timezone.now(), "released_by": actor},
        )
        if created:
            from apps.notifications import services as notification_services

            notification_services.pdf_grades_released(pdf=locked, actor=actor)
    return release


def pdf_grade_release_document(*, pdf: PdfAssignment) -> dict[str, Any]:
    """Release state for the shared assignment-scoped release endpoint."""
    release = pdf_grade_release(pdf=pdf)
    return {
        "released": release is not None,
        "released_at": release.released_at.isoformat() if release else None,
        "released_by_email": (
            release.released_by.email if release and release.released_by else None
        ),
        "supported": True,
        "pdf_id": pdf.pk,
    }


def grade_released_for_pdf_ids(pdf_ids: list[int]) -> set[int]:
    """Released pdf ids among ``pdf_ids`` — one query for list surfaces."""
    return set(
        PdfAssignmentGradeRelease.objects.filter(pdf_assignment_id__in=pdf_ids).values_list(
            "pdf_assignment_id", flat=True
        )
    )


def _learner_result_item(entry: Any) -> dict[str, Any]:
    return {
        "id": entry.pk,
        "title": entry.title,
        "description": entry.description,
        "points": str(entry.points) if entry.points is not None else None,
        "group": entry.parent.title if entry.parent is not None else None,
    }


def learner_pdf_grade_document(*, pdf: PdfAssignment, enrollment: Enrollment) -> dict[str, Any]:
    """Released-grade document for one learner's PDF assignment (ADR 0115).

    Caller must have already verified the assignment's
    ``PdfAssignmentGradeRelease`` exists — this function performs no
    release check. The learner sees only their own active attempt (the
    shared group attempt when grouped): per-leaf scores, the rubric
    entries selected for each, instructor comments, and regrade-request
    history. Learners with no submitted work get ``version: null`` and
    every question ungraded.
    """
    release = pdf_grade_release(pdf=pdf)
    submission = uploads.learner_submission_for(pdf, enrollment)
    version = (
        grading_services.active_version(submission)
        if submission is not None and submission.state == Submission.State.SUBMITTED
        else None
    )

    leaves = leaf_questions_in_outline_order(pdf.assignment_id)
    results: dict[int, GradingResult] = {}
    if version is not None and leaves:
        results = {
            row.question_id: row
            for row in GradingResult.objects.filter(
                version=version, question__in=leaves
            ).prefetch_related("selected_items__parent")
        }

    from apps.pdfassignments import regrade as regrade_services

    request_summaries = (
        regrade_services.learner_request_summaries(submission=submission)
        if submission is not None
        else {}
    )
    crop_file = answer_crops.active_submission_file(version) if version is not None else None

    def _question_doc(question: Any) -> dict[str, Any]:
        result = results.get(question.pk)
        return {
            "id": question.pk,
            "title": question.title,
            "points": (
                str(question.points.quantize(POINT_QUANTUM))
                if question.points is not None
                else None
            ),
            "scoring_mode": question.scoring_mode,
            "answer_crop_available": answer_crops.answer_crop_available(
                pdf=pdf,
                version=version,
                question_id=question.pk,
                submission_file=crop_file,
            ),
            "regrade_requests": request_summaries.get(question.pk, []),
            "result": (
                None
                if result is None
                else {
                    "status": result.status,
                    "score": str(result.score.quantize(POINT_QUANTUM)),
                    "adjustment": str(result.adjustment.quantize(POINT_QUANTUM)),
                    "comment": result.comment,
                    "items": [_learner_result_item(entry) for entry in result.selected_items.all()],
                }
            ),
        }

    graded_scores = [
        results[q.pk].score
        for q in leaves
        if q.pk in results and results[q.pk].status == GradingResult.Status.GRADED
    ]
    total = sum(graded_scores, ZERO) if graded_scores else None
    # ADR 0117: the active version's receipt time vs the learner's
    # effective due (scope extension included) drives the derived late
    # penalty; ``total`` stays the earned score, ``adjusted_total`` is
    # what the penalty leaves.
    from apps.pdfassignments import extensions as ext_services

    earned = total if total is not None else ZERO
    # Penalty timing follows the *submission's* scope — a group upload
    # uses the group extension, matching intake (ADR 0117).
    scope_group = submission.submission_group if submission is not None else None
    scope_due = ext_services.effective_due_at(
        pdf, ext_services.extension_for_scope(pdf, enrollment, scope_group)
    )
    penalty = penalties_services.compute_penalty(
        # ADR 0118: a staff on-behalf upload may waive the penalty;
        # ``late`` still reports truthfully.
        policy=(
            pdf.late_penalty
            if pdf.allow_late_submissions
            and not (version is not None and version.late_penalty_exempt)
            else None
        ),
        submitted_at=version.submitted_at if version is not None else None,
        due_at=scope_due,
        earned=earned,
        possible=pdf.assignment.points_possible or ZERO,
    )
    total_str = str(total.quantize(POINT_QUANTUM)) if total is not None else None
    all_graded = bool(leaves) and all(
        q.pk in results and results[q.pk].status == GradingResult.Status.GRADED for q in leaves
    )
    window = regrade_windows.window_document(
        released_at=release.released_at if release else None,
        course=pdf.course,
        override_unlimited=pdf.regrade_request_window_unlimited,
        override_days=pdf.regrade_request_window_days,
    )

    return {
        "pdf_id": pdf.pk,
        "assignment_id": pdf.assignment_id,
        "name": pdf.assignment.name,
        "points_possible": str(pdf.assignment.points_possible),
        "time_zone": pdf.course.lms_time_zone,
        "released_at": release.released_at.isoformat() if release else None,
        "regrade_requests_enabled": window["regrade_requests_enabled"],
        "regrade_request_deadline": window["regrade_request_deadline"],
        "version": (
            {"id": version.pk, "attempt": version.attempt} if version is not None else None
        ),
        "questions": [_question_doc(q) for q in leaves],
        "total": total_str,
        "late": penalty["late"],
        "late_penalty": penalty["penalty"],
        "adjusted_total": penalty["adjusted"] if total is not None else None,
        "late_detail": penalty["detail"],
        "all_graded": all_graded,
    }
