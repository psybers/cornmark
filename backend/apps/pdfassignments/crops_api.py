"""Learner answer-crop endpoint for fixed-length PDF assignments."""

from django.http import Http404, HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.views import APIView

from apps.assignments.models import Question
from apps.grading import services as grading_services
from apps.lms.models import Submission
from apps.pdfassignments import answer_crops, uploads
from apps.pdfassignments import grades as grade_services
from apps.pdfassignments.groups_api import _learner_scope


class LearnerPdfAnswerCropView(APIView):
    """GET the caller's own active-attempt answer crop for one leaf question.

    The endpoint is fixed-format-only and gated by the same approved
    learner scope plus course-wide grade release as the grade document.
    Everything outside that scope — including unreleased grades, variable
    assignments, missing submissions, absent regions, and other learners'
    work — is a uniform 404.
    """

    @extend_schema(responses={(200, "image/png"): OpenApiTypes.BINARY})
    def get(self, request: Request, course_id: str, pdf_id: int, question_id: int) -> HttpResponse:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        if grade_services.pdf_grade_release(pdf=pdf) is None:
            raise Http404
        question = Question.objects.filter(pk=question_id, assignment=pdf.assignment).first()
        if question is None or question.children.exists():
            raise Http404
        submission = uploads.learner_submission_for(pdf, enrollment)
        version = (
            grading_services.active_version(submission)
            if submission is not None and submission.state == Submission.State.SUBMITTED
            else None
        )
        if version is None:
            raise Http404
        png = answer_crops.answer_crop_png(pdf=pdf, version=version, question_id=question.pk)
        if png is None:
            raise Http404
        response = HttpResponse(png, content_type="image/png")
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response
