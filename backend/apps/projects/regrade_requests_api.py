"""Regrade-request API (Phase 19, ADR 0071) — code projects.

Learners file disputes on their own visible-results attempts (own
submissions plus current group work); staff get a per-project queue,
detail, and resolve endpoints. Resolution authority mirrors ADR 0071:
instructors resolve anything; TAs only criterion items they last
graded (``ManualScore.last_grader``); test disputes are open to any
course staff; ``reexecute`` triggers the P19-03 forced re-execution
which settles the request adjusted/upheld when the re-run persists.
"""

from typing import Any, cast

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.projects import regrade_requests, submissions
from apps.projects.api import _project
from apps.projects.models import CodeAttempt, ProjectRegradeRequest
from apps.projects.results_api import _learner_attempt

# --- Serializers ---


class _StrictSerializer(serializers.Serializer[dict[str, Any]]):
    """Reject unknown keys instead of silently dropping them (PLAN.md §3)."""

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


class ProjectRegradeAttemptSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt_number = serializers.IntegerField(read_only=True)


class ProjectRegradeGroupMemberSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class ProjectRegradeGroupSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    members = ProjectRegradeGroupMemberSerializer(many=True, read_only=True)


class ProjectRegradeVersionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    version = serializers.IntegerField(read_only=True)


class ProjectRegradeRequestSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    status = serializers.ChoiceField(choices=ProjectRegradeRequest.Status.choices, read_only=True)
    reason = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    target_kind = serializers.CharField(read_only=True)
    target_ref = serializers.CharField(read_only=True)
    target_label = serializers.CharField(read_only=True)
    student_label = serializers.CharField(read_only=True)
    attempt = ProjectRegradeAttemptSerializer(read_only=True)
    group = ProjectRegradeGroupSerializer(read_only=True, allow_null=True)
    version = ProjectRegradeVersionSerializer(read_only=True)
    previous_request_id = serializers.IntegerField(read_only=True, allow_null=True)
    rerun_item_status = serializers.CharField(read_only=True, allow_null=True)
    resolved_by_email = serializers.CharField(read_only=True, allow_null=True)
    resolved_at = serializers.DateTimeField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class ProjectRegradeTargetContextSerializer(serializers.Serializer[dict[str, Any]]):
    superseded = serializers.BooleanField(read_only=True)
    version_id = serializers.IntegerField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    criterion_present = serializers.BooleanField(read_only=True, required=False)
    test_present = serializers.BooleanField(read_only=True, required=False)
    score = serializers.JSONField(read_only=True, allow_null=True, required=False)
    run = serializers.JSONField(read_only=True, allow_null=True, required=False)


class ProjectRegradeEventSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    kind = serializers.CharField(read_only=True)
    payload = serializers.JSONField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class ProjectRegradeRequestDetailSerializer(ProjectRegradeRequestSerializer):
    target = ProjectRegradeTargetContextSerializer(read_only=True)
    events = ProjectRegradeEventSerializer(many=True, read_only=True, required=False)


class ProjectRegradeRequestCreateSerializer(_StrictSerializer):
    target_kind = serializers.ChoiceField(choices=ProjectRegradeRequest.TargetKind.values)
    target_ref = serializers.CharField(max_length=64)
    reason = serializers.CharField()


class ProjectRegradeRequestResolveSerializer(_StrictSerializer):
    outcome = serializers.ChoiceField(
        choices=[
            ProjectRegradeRequest.Status.UPHELD,
            ProjectRegradeRequest.Status.ADJUSTED,
            ProjectRegradeRequest.Status.DENIED,
            "reexecute",
        ]
    )
    note = serializers.CharField()
    expected_revision = serializers.IntegerField(min_value=0, required=False)
    score = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    comment = serializers.CharField(required=False, allow_blank=True)


class LearnerProjectRegradeRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Learner-visible request summary embedded per disputed item."""

    id = serializers.IntegerField(read_only=True)
    reason = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    resolved_at = serializers.DateTimeField(read_only=True, allow_null=True)


# --- Staff views ---


class StaffRegradeRequestListView(APIView):
    """GET the project's regrade-request queue (instructor + TA)."""

    serializer_class = ProjectRegradeRequestSerializer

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
        responses={200: ProjectRegradeRequestSerializer(many=True)},
    )
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        status_filter = request.query_params.get("status") or None
        if status_filter is not None and status_filter not in ProjectRegradeRequest.Status.values:
            raise exceptions.ValidationError({"status": "Unknown request status."})
        rows = regrade_requests.regrade_request_list(project=project, status_filter=status_filter)
        return Response(rows)


class StaffRegradeRequestDetailView(APIView):
    """GET one request with events and current resolution context."""

    serializer_class = ProjectRegradeRequestDetailSerializer

    @extend_schema(responses={200: ProjectRegradeRequestDetailSerializer})
    def get(self, request: Request, course_id: str, project_id: int, request_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        obj = regrade_requests.regrade_request_or_404(project=project, request_id=request_id)
        return Response(regrade_requests.regrade_request_document(obj, include_events=True))


class StaffRegradeRequestResolveView(APIView):
    """POST resolve a pending request (instructor any; TA last-grader only)."""

    serializer_class = ProjectRegradeRequestDetailSerializer

    @extend_schema(
        request=ProjectRegradeRequestResolveSerializer,
        responses={200: ProjectRegradeRequestDetailSerializer},
    )
    def post(self, request: Request, course_id: str, project_id: int, request_id: int) -> Response:
        _course, project, membership = _project(request, course_id, project_id)
        obj = regrade_requests.regrade_request_or_404(project=project, request_id=request_id)
        serializer = ProjectRegradeRequestResolveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        _UNSET = regrade_requests._UNSET
        obj = regrade_requests.resolve_project_regrade_request(
            request=obj,
            actor=cast(User, request.user),
            membership=membership,
            outcome=data["outcome"],
            note=data["note"],
            expected_revision=data.get("expected_revision", _UNSET),
            score=data.get("score", _UNSET),
            comment=data.get("comment", _UNSET),
        )
        obj = regrade_requests.regrade_request_or_404(project=project, request_id=obj.pk)
        return Response(regrade_requests.regrade_request_document(obj, include_events=True))


# --- Learner view ---


class LearnerAttemptRegradeRequestCreateView(APIView):
    """POST file a dispute on one item of a visible attempt.

    Release-gated like every other results surface: pre-release
    attempts 404. The attempt must be visible to the caller — their own
    submission or a current group membership (ADR 0064) — and completed.
    """

    serializer_class = LearnerProjectRegradeRequestSerializer

    @extend_schema(
        request=ProjectRegradeRequestCreateSerializer,
        responses={201: LearnerProjectRegradeRequestSerializer},
    )
    def post(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        course, project, attempt = _learner_attempt(request, course_id, project_id, attempt_id)
        enrollment = submissions.learner_enrollment_for(cast(User, request.user), course, request)
        assert enrollment is not None  # _learner_attempt already resolved it
        serializer = ProjectRegradeRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        obj = regrade_requests.file_project_regrade_request(
            project=project,
            attempt=attempt,
            enrollment=enrollment,
            user=cast(User, request.user),
            target_kind=data["target_kind"],
            target_ref=data["target_ref"],
            reason=data["reason"],
        )
        return Response(
            {
                "id": obj.pk,
                "reason": obj.reason,
                "status": obj.status,
                "resolution_note": obj.resolution_note,
                "created_at": obj.created_at,
                "resolved_at": obj.resolved_at,
            },
            status=status.HTTP_201_CREATED,
        )


def annotate_learner_results(doc: dict[str, Any], attempt: CodeAttempt) -> dict[str, Any]:
    """Embed per-item regrade-request history into a student results doc.

    Tests key on ``test:<test_ref>`` and manual criteria on
    ``criterion:<stable_key>`` — the same refs the filing endpoint
    accepts. Each entry's ``regrade_requests`` list carries the full
    dispute chain oldest-first.
    """
    summaries = regrade_requests.learner_request_summaries(attempt=attempt)
    for entry in doc.get("tests") or []:
        run_id = entry.get("id")
        if run_id is not None:
            entry["regrade_requests"] = summaries.get(f"test:{run_id}", [])
    for entry in doc.get("manual") or []:
        key = entry.get("stable_key")
        if key is not None:
            entry["regrade_requests"] = summaries.get(f"criterion:{key}", [])
    return doc


__all__ = [
    "LearnerAttemptRegradeRequestCreateView",
    "StaffRegradeRequestDetailView",
    "StaffRegradeRequestListView",
    "StaffRegradeRequestResolveView",
    "annotate_learner_results",
]
