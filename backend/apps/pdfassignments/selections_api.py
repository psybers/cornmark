"""Page-selection APIs (P22-01, ADR 0074).

- **Learner** (``/api/v1/learner/...``): read/write selections on their
  own submission subject's *active* attempt, until the effective due
  time. Superseded attempts, excluded submissions, and post-deadline
  writes are frozen.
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
from apps.lms.models import Enrollment, Submission, SubmissionVersion
from apps.pdfassignments import grades, selections, uploads
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments.api import _pdf
from apps.pdfassignments.groups_api import _learner_scope
from apps.pdfassignments.models import PageSelectionEntry, PdfAssignment
from apps.pdfassignments.submissions_api import SelectionItemSerializer

# --- Serializers (OpenAPI shapes; documents are plain dicts) -------------


class _StrictSerializer(serializers.Serializer[dict[str, Any]]):
    """Reject unknown keys instead of silently dropping them."""

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, dict):
            known = {
                name
                for name, field in self.fields.items()
                if not field.read_only and not field.write_only
            }
            unknown = sorted(set(data) - known)
            if unknown:
                raise exceptions.ValidationError({key: "Unsupported field." for key in unknown})
        return cast(dict[str, Any], super().to_internal_value(data))


class PageSelectionsDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    version_id = serializers.IntegerField(allow_null=True, read_only=True)
    attempt = serializers.IntegerField(allow_null=True, read_only=True)
    editable = serializers.BooleanField(read_only=True)
    selections = SelectionItemSerializer(many=True, read_only=True)


class PageSelectionWriteSerializer(_StrictSerializer):
    question_id = serializers.IntegerField(min_value=1)
    pages = serializers.ListField(child=serializers.IntegerField(min_value=1))


# --- Shared helpers ------------------------------------------------------


def _learner_active_version(
    request: Request, course_id: str, pdf_id: int
) -> tuple[PdfAssignment, Enrollment, SubmissionVersion]:
    """Caller scope + their subject's active attempt (404 when absent)."""
    _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
    submission = uploads.learner_submission_for(pdf, enrollment)
    version = uploads.active_attempt_version(submission) if submission is not None else None
    if version is None:
        raise Http404
    return pdf, enrollment, version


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


def _write_selection(
    request: Request,
    *,
    pdf: PdfAssignment,
    version: SubmissionVersion,
    enrollment: Enrollment | None = None,
    source: str,
) -> dict[str, Any]:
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
            source=source,
            enrollment=enrollment,
        )
    except LookupError as exc:
        raise exceptions.ValidationError(
            {"detail": "Attempt does not belong to this assignment."}
        ) from exc
    return _document(version, editable=True)


# --- Learner views --------------------------------------------------------


class LearnerPdfSelectionsView(APIView):
    """GET own active attempt's selections; PUT one leaf question's pages."""

    serializer_class = PageSelectionsDocumentSerializer

    @extend_schema(responses={200: PageSelectionsDocumentSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        submission = uploads.learner_submission_for(pdf, enrollment)
        version = uploads.active_attempt_version(submission) if submission is not None else None
        editable = (
            pdf_services.submission_window_open(pdf, enrollment=enrollment)
            and submission is not None
            and submission.state != Submission.State.EXCLUDED
            and grades.pdf_grade_release(pdf=pdf) is None
        )
        return Response(_document(version, editable=editable))

    @extend_schema(
        request=PageSelectionWriteSerializer,
        responses={200: PageSelectionsDocumentSerializer},
    )
    def put(self, request: Request, course_id: str, pdf_id: int) -> Response:
        pdf, enrollment, version = _learner_active_version(request, course_id, pdf_id)
        return Response(
            _write_selection(
                request,
                pdf=pdf,
                version=version,
                enrollment=enrollment,
                source=PageSelectionEntry.Source.STUDENT,
            )
        )


# --- Staff views ----------------------------------------------------------


class StaffPdfVersionSelectionsView(APIView):
    """GET/PUT selections for one attempt of one submission subject."""

    serializer_class = PageSelectionsDocumentSerializer

    @extend_schema(
        responses={200: PageSelectionsDocumentSerializer},
    )
    def get(
        self,
        request: Request,
        course_id: str,
        pdf_id: int,
        submission_id: int,
        version_id: int,
    ) -> Response:
        _pdf_obj, version = _staff_version(request, course_id, pdf_id, submission_id, version_id)
        return Response(_document(version, editable=True))

    @extend_schema(
        request=PageSelectionWriteSerializer,
        responses={200: PageSelectionsDocumentSerializer},
    )
    def put(
        self,
        request: Request,
        course_id: str,
        pdf_id: int,
        submission_id: int,
        version_id: int,
    ) -> Response:
        pdf, version = _staff_version(request, course_id, pdf_id, submission_id, version_id)
        return Response(
            _write_selection(
                request,
                pdf=pdf,
                version=version,
                source=PageSelectionEntry.Source.STAFF,
            )
        )
