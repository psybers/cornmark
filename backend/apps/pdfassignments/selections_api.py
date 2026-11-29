"""Page-selection APIs (P22-01, ADR 0074).

- **Learner** (``/api/v1/learner/...``): read/write selections on their
  own submission subject's *active* attempt, until the effective due
  time. Superseded attempts are frozen history.
- **Staff** (``/api/v1/courses/...``): instructors *and* TAs read and
  override any attempt's selections at any time; every change is
  audited via ``PageSelectionEntry``.
"""

from typing import Any, cast

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.lms.models import Submission, SubmissionVersion
from apps.pdfassignments import selections, uploads
from apps.pdfassignments.api import _pdf
from apps.pdfassignments.groups_api import _learner_scope
from apps.pdfassignments.models import (
    PageSelectionEntry,
    PdfAssignment,
)

# --- Serializers (OpenAPI shapes; documents are plain dicts) -------------


class SelectionItemSerializer(serializers.Serializer[dict[str, Any]]):
    question_id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    pages = serializers.ListField(child=serializers.IntegerField(), read_only=True)


class LearnerSelectionsDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    version_id = serializers.IntegerField(allow_null=True, read_only=True)
    attempt = serializers.IntegerField(allow_null=True, read_only=True)
    editable = serializers.BooleanField(read_only=True)
    selections = SelectionItemSerializer(many=True, read_only=True)


class PageSelectionWriteSerializer(serializers.Serializer[dict[str, Any]]):
    question_id = serializers.IntegerField(min_value=1)
    pages = serializers.ListField(child=serializers.IntegerField(min_value=1))


# --- Shared helpers ------------------------------------------------------


def _active_version_for(submission: Any) -> SubmissionVersion | None:
    version = submission.versions.filter(superseded=False).order_by("-attempt", "-id").first()
    return cast(SubmissionVersion | None, version)


def _learner_active_version(
    request: Request, course_id: str, pdf_id: int
) -> tuple[PdfAssignment, SubmissionVersion]:
    """Caller scope + their subject's active attempt (404 when absent)."""
    _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
    submission = uploads.learner_submission_for(pdf, enrollment)
    version = _active_version_for(submission) if submission is not None else None
    if version is None:
        raise Http404
    return pdf, version


def _staff_version(
    request: Request, course_id: str, pdf_id: int, submission_id: int, version_id: int
) -> tuple[PdfAssignment, SubmissionVersion]:
    """Staff-scoped fetch of one attempt inside one submission subject."""
    _course, pdf, _membership = _pdf(request, course_id, pdf_id)
    submission = get_object_or_404(
        Submission.objects.filter(assignment=pdf.assignment), pk=submission_id
    )
    version = get_object_or_404(SubmissionVersion, pk=version_id, submission=submission)
    return pdf, version


def _document(version: SubmissionVersion | None, *, editable: bool) -> dict[str, Any]:
    if version is None:
        return {"version_id": None, "attempt": None, "editable": editable, "selections": []}
    return {
        "version_id": version.pk,
        "attempt": version.attempt,
        "editable": editable,
        "selections": selections.selections_for_version(version),
    }


# --- Learner views --------------------------------------------------------


class LearnerPdfSelectionsView(APIView):
    """GET own active attempt's selections; PUT one leaf question's pages."""

    serializer_class = LearnerSelectionsDocumentSerializer

    @extend_schema(responses={200: LearnerSelectionsDocumentSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        from apps.pdfassignments import services as pdf_services

        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        submission = uploads.learner_submission_for(pdf, enrollment)
        version = _active_version_for(submission) if submission is not None else None
        return Response(_document(version, editable=pdf_services.submission_window_open(pdf)))

    @extend_schema(
        request=PageSelectionWriteSerializer,
        responses={200: LearnerSelectionsDocumentSerializer},
    )
    def put(self, request: Request, course_id: str, pdf_id: int) -> Response:
        pdf, version = _learner_active_version(request, course_id, pdf_id)
        serializer = PageSelectionWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        try:
            selections.set_pages(
                pdf=pdf,
                version=version,
                question_id=int(data["question_id"]),
                pages=data["pages"],
                actor=cast(User, request.user),
                source=PageSelectionEntry.Source.STUDENT,
            )
        except LookupError as exc:
            raise exceptions.ValidationError(
                {"detail": "Attempt does not belong to this assignment."}
            ) from exc
        return Response(_document(version, editable=True))


# --- Staff views ----------------------------------------------------------


class StaffPdfVersionSelectionsView(APIView):
    """GET/PUT selections for one attempt of one submission subject."""

    serializer_class = LearnerSelectionsDocumentSerializer

    @extend_schema(responses={200: LearnerSelectionsDocumentSerializer})
    def get(
        self, request: Request, course_id: str, pdf_id: int, submission_id: int, version_id: int
    ) -> Response:
        _pdf_obj, version = _staff_version(request, course_id, pdf_id, submission_id, version_id)
        return Response(_document(version, editable=True))

    @extend_schema(
        request=PageSelectionWriteSerializer,
        responses={200: LearnerSelectionsDocumentSerializer},
    )
    def put(
        self, request: Request, course_id: str, pdf_id: int, submission_id: int, version_id: int
    ) -> Response:
        pdf, version = _staff_version(request, course_id, pdf_id, submission_id, version_id)
        serializer = PageSelectionWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        try:
            selections.set_pages(
                pdf=pdf,
                version=version,
                question_id=int(data["question_id"]),
                pages=data["pages"],
                actor=cast(User, request.user),
                source=PageSelectionEntry.Source.STAFF,
            )
        except LookupError as exc:
            raise exceptions.ValidationError(
                {"detail": "Attempt does not belong to this assignment."}
            ) from exc
        return Response(_document(version, editable=True))
