"""PDF-assignment grade-release, learner grade, and regrade APIs (ADR 0115).

- **Staff** (``/api/v1/courses/...``): instructors *and* TAs read the
  per-assignment regrade-request queue and resolve pending requests.
  Instructors resolve any request; a TA may resolve only items they
  last saved (enforced in ``pdfassignments.regrade``).
- **Learner** (``/api/v1/learner/...``): approved students read their
  released per-question grade document and file regrade requests on
  graded leaf questions. Both 404 until staff release grades, matching
  the exam learner-surface no-existence-leak rule (ADR 0038/0070/0115).
"""

from typing import Any, cast

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.grading.api import _StrictSerializer
from apps.pdfassignments import grades as grade_services
from apps.pdfassignments import regrade as regrade_services
from apps.pdfassignments.api import _pdf
from apps.pdfassignments.groups_api import _learner_scope
from apps.pdfassignments.models import PdfAssignment, PdfAssignmentRegradeRequest

# --- Serializers (staff queue) ----------------------------------------------


class PdfRegradeRequestSerializer(serializers.Serializer[Any]):
    """Staff-facing request document; decimals/dates serialize as strings."""

    id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    reason = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    student_label = serializers.CharField(read_only=True)
    filed_by_label = serializers.CharField(read_only=True, allow_null=True)
    question = serializers.DictField(read_only=True)
    version = serializers.DictField(read_only=True)
    previous_request_id = serializers.IntegerField(read_only=True, allow_null=True)
    resolved_by_email = serializers.CharField(read_only=True, allow_null=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)
    created_at = serializers.CharField(read_only=True)
    updated_at = serializers.CharField(read_only=True)


class PdfRegradeRequestEventSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    kind = serializers.CharField(read_only=True)
    payload = serializers.DictField(read_only=True)
    created_at = serializers.CharField(read_only=True)


class PdfRegradeRequestDetailSerializer(PdfRegradeRequestSerializer):
    superseded = serializers.BooleanField(read_only=True)
    target = serializers.DictField(read_only=True)
    events = PdfRegradeRequestEventSerializer(many=True, read_only=True)


class PdfRegradeRequestResolveSerializer(_StrictSerializer):
    """Resolution payload; grading fields apply only to ``adjusted``.

    ``expected_revision`` is the CAS token for the result on the
    submission's current active version: the current ``revision`` when a
    result exists, ``0`` when staff must create it. ``score`` is never
    accepted — the save path recomputes it.
    """

    outcome = serializers.ChoiceField(
        choices=[
            PdfAssignmentRegradeRequest.Status.UPHELD,
            PdfAssignmentRegradeRequest.Status.ADJUSTED,
            PdfAssignmentRegradeRequest.Status.DENIED,
        ]
    )
    note = serializers.CharField()
    expected_revision = serializers.IntegerField(min_value=0, required=False)
    selected_item_ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    manual_score = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    adjustment = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)
    comment = serializers.CharField(allow_blank=True, required=False)


# --- Staff views ------------------------------------------------------------


class PdfRegradeRequestListView(APIView):
    """GET the PDF assignment's regrade-request queue (course members)."""

    serializer_class = PdfRegradeRequestSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "status",
                str,
                OpenApiParameter.QUERY,
                required=False,
                description="Filter by request status.",
            )
        ],
        responses={200: PdfRegradeRequestSerializer(many=True)},
    )
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        status_filter = request.query_params.get("status") or None
        if status_filter is not None and status_filter not in (
            PdfAssignmentRegradeRequest.Status.values
        ):
            raise exceptions.ValidationError({"status": "Unsupported status filter."})
        rows = regrade_services.regrade_request_list(pdf=pdf, status_filter=status_filter)
        return Response(PdfRegradeRequestSerializer(rows, many=True).data)


class PdfRegradeRequestDetailView(APIView):
    """GET one request with its event history and current target (members)."""

    serializer_class = PdfRegradeRequestDetailSerializer

    @extend_schema(responses={200: PdfRegradeRequestDetailSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int, request_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        regrade_request = regrade_services.regrade_request_or_404(pdf=pdf, request_id=request_id)
        document = regrade_services.regrade_request_document(regrade_request, include_events=True)
        return Response(PdfRegradeRequestDetailSerializer(document).data)


class PdfRegradeRequestResolveView(APIView):
    """POST the terminal resolution for one pending request."""

    serializer_class = PdfRegradeRequestResolveSerializer

    @extend_schema(
        request=PdfRegradeRequestResolveSerializer,
        responses={200: PdfRegradeRequestDetailSerializer},
    )
    def post(self, request: Request, course_id: str, pdf_id: int, request_id: int) -> Response:
        _course, pdf, membership = _pdf(request, course_id, pdf_id)
        regrade_request = regrade_services.regrade_request_or_404(pdf=pdf, request_id=request_id)
        serializer = PdfRegradeRequestResolveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        from apps.grading import services as grading_services

        resolved = regrade_services.resolve_pdf_regrade_request(
            request=regrade_request,
            actor=cast(User, request.user),
            membership=membership,
            outcome=data["outcome"],
            note=data["note"],
            expected_revision=data.get("expected_revision"),
            selected_item_ids=data.get("selected_item_ids", grading_services._UNSET),
            manual_score=data.get("manual_score", grading_services._UNSET),
            adjustment=data.get("adjustment", grading_services._UNSET),
            comment=data.get("comment", grading_services._UNSET),
        )
        document = regrade_services.regrade_request_document(resolved, include_events=True)
        return Response(PdfRegradeRequestDetailSerializer(document).data)


# --- Learner serializers + views --------------------------------------------


class LearnerPdfRegradeRequestSummarySerializer(serializers.Serializer[dict[str, Any]]):
    """One regrade request on a question (ADR 0115); the question's
    ``regrade_requests`` list carries the full history."""

    id = serializers.IntegerField(read_only=True)
    reason = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    created_at = serializers.CharField(read_only=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)
    score_before = serializers.CharField(read_only=True, allow_null=True)
    score_after = serializers.CharField(read_only=True, allow_null=True)


class LearnerPdfResultItemSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    points = serializers.CharField(read_only=True, allow_null=True)
    group = serializers.CharField(read_only=True, allow_null=True)


class LearnerPdfResultSerializer(serializers.Serializer[dict[str, Any]]):
    status = serializers.CharField(read_only=True)
    score = serializers.CharField(read_only=True)
    adjustment = serializers.CharField(read_only=True)
    comment = serializers.CharField(read_only=True)
    items = LearnerPdfResultItemSerializer(many=True, read_only=True)


class LearnerPdfGradeQuestionSerializer(serializers.Serializer[dict[str, Any]]):
    """One leaf question on the learner's PDF assignment with its result."""

    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    points = serializers.CharField(read_only=True, allow_null=True)
    scoring_mode = serializers.CharField(read_only=True)
    answer_crop_available = serializers.BooleanField(read_only=True)
    regrade_requests = LearnerPdfRegradeRequestSummarySerializer(many=True, read_only=True)
    result = LearnerPdfResultSerializer(read_only=True, allow_null=True)


class LearnerPdfGradeVersionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt = serializers.IntegerField(read_only=True)


class LearnerPdfGradesSerializer(serializers.Serializer[dict[str, Any]]):
    """Released grade document for the caller's own PDF assignment."""

    pdf_id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    time_zone = serializers.CharField(read_only=True, allow_null=True)
    released_at = serializers.CharField(read_only=True, allow_null=True)
    regrade_requests_enabled = serializers.BooleanField(read_only=True)
    regrade_request_deadline = serializers.CharField(read_only=True, allow_null=True)
    version = LearnerPdfGradeVersionSerializer(read_only=True, allow_null=True)
    questions = LearnerPdfGradeQuestionSerializer(many=True, read_only=True)
    total = serializers.CharField(read_only=True, allow_null=True)
    late = serializers.BooleanField(read_only=True)
    late_penalty = serializers.CharField(read_only=True)
    adjusted_total = serializers.CharField(read_only=True, allow_null=True)
    late_detail = serializers.JSONField(read_only=True)
    all_graded = serializers.BooleanField(read_only=True)


class LearnerPdfRegradeRequestCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """File a regrade request on one leaf question of the learner's PDF
    assignment. ``reason`` is required and student-visible to staff; the
    request pins the learner's active submission version (ADR 0115)."""

    question_id = serializers.IntegerField()
    reason = serializers.CharField()


class LearnerPdfRegradeRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Created request echo; status fields only — no staff internals."""

    id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    reason = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    created_at = serializers.CharField(read_only=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)


def _released_pdf_or_404(pdf: PdfAssignment) -> None:
    """404 until staff release this PDF assignment's grades (ADR 0115)."""
    if grade_services.pdf_grade_release(pdf=pdf) is None:
        raise Http404


class LearnerPdfGradesView(APIView):
    """GET the released grade document for the caller's own work.

    Same 404 scope as every learner surface — approved enrollment,
    published assignment, course-wide grade release — so unreleased or
    out-of-scope targets never reveal existence (ADR 0038/0070/0115).
    """

    serializer_class = LearnerPdfGradesSerializer

    @extend_schema(responses={200: LearnerPdfGradesSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        _released_pdf_or_404(pdf)
        document = grade_services.learner_pdf_grade_document(pdf=pdf, enrollment=enrollment)
        return Response(LearnerPdfGradesSerializer(document).data)


class LearnerPdfRegradeRequestCreateView(APIView):
    """POST a regrade request on the caller's own released PDF item."""

    serializer_class = LearnerPdfRegradeRequestCreateSerializer

    @extend_schema(
        request=LearnerPdfRegradeRequestCreateSerializer,
        responses={201: LearnerPdfRegradeRequestSerializer},
    )
    def post(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        _released_pdf_or_404(pdf)
        serializer = LearnerPdfRegradeRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        question = get_object_or_404(Question, pk=data["question_id"], assignment=pdf.assignment)
        regrade_request = regrade_services.file_pdf_regrade_request(
            pdf=pdf,
            enrollment=enrollment,
            user=cast(User, request.user),
            question=question,
            reason=data["reason"],
        )
        return Response(
            LearnerPdfRegradeRequestSerializer(
                {
                    "id": regrade_request.pk,
                    "status": regrade_request.status,
                    "reason": regrade_request.reason,
                    "resolution_note": regrade_request.resolution_note,
                    "created_at": regrade_request.created_at.isoformat(),
                    "resolved_at": (
                        regrade_request.resolved_at.isoformat()
                        if regrade_request.resolved_at
                        else None
                    ),
                }
            ).data,
            status=status.HTTP_201_CREATED,
        )
