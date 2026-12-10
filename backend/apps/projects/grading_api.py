"""Code-project grading-matrix API."""

from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.projects import grading
from apps.projects.api import _project


class ProjectMatrixTestSerializer(serializers.Serializer[dict[str, Any]]):
    test_ref = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    kind = serializers.CharField(read_only=True)
    points = serializers.CharField(read_only=True)
    position = serializers.IntegerField(allow_null=True, read_only=True)


class ProjectMatrixCriterionSerializer(serializers.Serializer[dict[str, Any]]):
    criterion_key = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    max_points = serializers.CharField(read_only=True)
    position = serializers.IntegerField(allow_null=True, read_only=True)


class ProjectMatrixTestCellSerializer(serializers.Serializer[dict[str, Any]]):
    test_ref = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    status = serializers.CharField(allow_null=True, read_only=True)
    score = serializers.CharField(allow_null=True, read_only=True)
    run_id = serializers.IntegerField(allow_null=True, read_only=True)


class ProjectMatrixManualCellSerializer(serializers.Serializer[dict[str, Any]]):
    criterion_key = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    score = serializers.CharField(allow_null=True, read_only=True)
    revision = serializers.IntegerField(read_only=True)
    needs_regrade = serializers.BooleanField(read_only=True)


class ProjectMatrixRowSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    provider_user_id = serializers.CharField(read_only=True)
    enrollment_state = serializers.CharField(read_only=True)
    group_id = serializers.IntegerField(allow_null=True, read_only=True)
    state = serializers.CharField(read_only=True)
    selected_attempt_id = serializers.IntegerField(allow_null=True, read_only=True)
    attempt_number = serializers.IntegerField(allow_null=True, read_only=True)
    automated_total = serializers.CharField(allow_null=True, read_only=True)
    manual_total = serializers.CharField(allow_null=True, read_only=True)
    combined_total = serializers.CharField(allow_null=True, read_only=True)
    adjusted_total = serializers.CharField(allow_null=True, read_only=True)
    late = serializers.BooleanField(read_only=True)
    late_penalty = serializers.CharField(read_only=True)
    complete = serializers.BooleanField(read_only=True)
    attempts_considered = serializers.IntegerField(read_only=True)
    pending_regrade_attempts = serializers.IntegerField(read_only=True)
    test_cells = ProjectMatrixTestCellSerializer(many=True, read_only=True)
    manual_cells = ProjectMatrixManualCellSerializer(many=True, read_only=True)


class ProjectGradingMatrixSerializer(serializers.Serializer[dict[str, Any]]):
    project_id = serializers.IntegerField(read_only=True)
    results_revision = serializers.IntegerField(read_only=True)
    version = serializers.DictField(allow_null=True, read_only=True)
    tests = ProjectMatrixTestSerializer(many=True, read_only=True)
    criteria = ProjectMatrixCriterionSerializer(many=True, read_only=True)
    rows = ProjectMatrixRowSerializer(many=True, read_only=True)
    summary = serializers.DictField(read_only=True)


class ProjectGradingMatrixView(APIView):
    """GET the roster-by-grading-item matrix (course staff only)."""

    serializer_class = ProjectGradingMatrixSerializer

    @extend_schema(responses={200: ProjectGradingMatrixSerializer})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        return Response(ProjectGradingMatrixSerializer(grading.grading_matrix(project)).data)
