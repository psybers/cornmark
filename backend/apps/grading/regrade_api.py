"""Staff regrade-request API (Phase 19, ADR 0071).

Course members read the per-assignment request queue and resolve
pending requests. Instructors resolve any request; a TA may resolve
only items they last saved (enforced in ``grading.regrade``). Learners
never reach these endpoints — they hold no ``CourseMember`` row, so
the shared ``_course_assignment`` scope returns 404 as everywhere else.
"""

from typing import Any, cast

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.grading import regrade as regrade_services
from apps.grading import services as grading_services
from apps.grading.api import _course_assignment, _StrictSerializer
from apps.grading.models import ExamRegradeRequest


class RegradeRequestSerializer(serializers.Serializer[Any]):
    """Staff-facing request document; decimals/dates serialize as strings."""

    id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    reason = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    student_label = serializers.CharField(read_only=True)
    question = serializers.DictField(read_only=True)
    version = serializers.DictField(read_only=True)
    previous_request_id = serializers.IntegerField(read_only=True, allow_null=True)
    resolved_by_email = serializers.CharField(read_only=True, allow_null=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)
    created_at = serializers.CharField(read_only=True)
    updated_at = serializers.CharField(read_only=True)


class RegradeRequestEventSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    kind = serializers.CharField(read_only=True)
    payload = serializers.DictField(read_only=True)
    created_at = serializers.CharField(read_only=True)


class RegradeRequestDetailSerializer(RegradeRequestSerializer):
    superseded = serializers.BooleanField(read_only=True)
    target = serializers.DictField(read_only=True)
    events = RegradeRequestEventSerializer(many=True, read_only=True)


class RegradeRequestListView(APIView):
    """GET the assignment's regrade-request queue (course members)."""

    serializer_class = RegradeRequestSerializer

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
        responses={200: RegradeRequestSerializer(many=True)},
    )
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        status_filter = request.query_params.get("status") or None
        if status_filter is not None and status_filter not in ExamRegradeRequest.Status.values:
            raise exceptions.ValidationError({"status": "Unsupported status filter."})
        rows = regrade_services.regrade_request_list(
            assignment=assignment, status_filter=status_filter
        )
        return Response(RegradeRequestSerializer(rows, many=True).data)


class RegradeRequestDetailView(APIView):
    """GET one request with its event history and current target (members)."""

    serializer_class = RegradeRequestDetailSerializer

    @extend_schema(responses={200: RegradeRequestDetailSerializer})
    def get(
        self, request: Request, course_id: str, assignment_id: int, request_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        regrade_request = regrade_services.regrade_request_or_404(
            assignment=assignment, request_id=request_id
        )
        document = regrade_services.regrade_request_document(regrade_request, include_events=True)
        return Response(RegradeRequestDetailSerializer(document).data)


class RegradeRequestResolveSerializer(_StrictSerializer):
    """Resolution payload; grading fields apply only to ``adjusted``.

    ``expected_revision`` is the CAS token for the result on the
    submission's current active version: the current ``revision`` when a
    result exists, ``0`` when staff must create it. ``score`` is never
    accepted — the save path recomputes it.
    """

    outcome = serializers.ChoiceField(
        choices=[
            ExamRegradeRequest.Status.UPHELD,
            ExamRegradeRequest.Status.ADJUSTED,
            ExamRegradeRequest.Status.DENIED,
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


class RegradeRequestResolveView(APIView):
    """POST the terminal resolution for one pending request."""

    serializer_class = RegradeRequestResolveSerializer

    @extend_schema(
        request=RegradeRequestResolveSerializer,
        responses={200: RegradeRequestDetailSerializer},
    )
    def post(
        self, request: Request, course_id: str, assignment_id: int, request_id: int
    ) -> Response:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        regrade_request = regrade_services.regrade_request_or_404(
            assignment=assignment, request_id=request_id
        )
        serializer = RegradeRequestResolveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        resolved = regrade_services.resolve_exam_regrade_request(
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
        return Response(RegradeRequestDetailSerializer(document).data)
