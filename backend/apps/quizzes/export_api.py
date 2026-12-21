"""Quiz LMS export + responses CSV API (P29-01, PLAN.md Phase 29).

Staff routes under ``courses/<id>/quizzes/<id>/...``: members read export
batch history and details; only instructors may start/reconcile/retry an
export (PLAN.md: TAs cannot export). The responses CSV is available to
all course staff (instructors and TAs) since it carries the same grade
data the attempts panel already shows them.
"""

from typing import Any, cast

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import permissions as course_permissions
from apps.courses.models import CourseMember
from apps.quizzes import export
from apps.quizzes.api import _quiz


def _instructor_only(membership: CourseMember) -> None:
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied("Only instructors may export grades.")


class QuizExportItemSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt_id = serializers.IntegerField(allow_null=True, read_only=True)
    enrollment_id = serializers.IntegerField(allow_null=True, read_only=True)
    student_name = serializers.CharField(read_only=True)
    provider_user_id = serializers.CharField(read_only=True)
    intended_total = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    attempts = serializers.IntegerField(read_only=True)
    error = serializers.CharField(allow_null=True, read_only=True)
    needs_reexport = serializers.BooleanField(read_only=True)


class QuizExportBatchSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    quiz_id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    results_revision = serializers.IntegerField(read_only=True)
    destination = serializers.DictField(read_only=True)
    requested_by_email = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    outcome_counts = serializers.DictField(read_only=True)
    snapshot_counts = serializers.DictField(read_only=True)
    needs_reexport_count = serializers.IntegerField(read_only=True)


class QuizExportBatchDetailSerializer(QuizExportBatchSerializer):
    job_status = serializers.CharField(read_only=True, allow_null=True)
    release_id = serializers.IntegerField(read_only=True, allow_null=True)
    items = QuizExportItemSerializer(many=True, read_only=True)


class QuizExportListCreateView(APIView):
    """GET export batches / POST start an export (instructor only).

    The batch binds ``results_revision``, destination, and immutable
    per-learner targets captured from the released grading state; the
    worker re-verifies all of it before each remote write.
    """

    serializer_class = QuizExportBatchSerializer

    @extend_schema(responses={200: QuizExportBatchSerializer(many=True)})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        return Response(export.export_batches(quiz=quiz))

    @extend_schema(
        request=None,
        responses={202: QuizExportBatchSerializer, 409: dict},
    )
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        course, quiz, membership = _quiz(request, course_id, quiz_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = export.start_export(quiz=quiz, actor=cast(User, request.user))
        payload = next(b for b in export.export_batches(quiz=quiz) if b["id"] == batch.pk)
        return Response(QuizExportBatchSerializer(payload).data, status=status.HTTP_202_ACCEPTED)


class QuizExportDetailView(APIView):
    """GET one export batch with per-learner outcomes (members read)."""

    serializer_class = QuizExportBatchDetailSerializer

    @extend_schema(responses={200: QuizExportBatchDetailSerializer, 404: dict})
    def get(self, request: Request, course_id: str, quiz_id: int, batch_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        detail = export.export_batch_detail(quiz=quiz, batch_id=batch_id)
        if detail is None:
            raise exceptions.NotFound()
        return Response(QuizExportBatchDetailSerializer(detail).data)


class QuizExportReconcileView(APIView):
    """POST reconcile a batch's uncertain items via provider read-back.

    Instructor-only. Reads the remote score back for each ``uncertain``
    item and reclassifies it ``accepted``/``failed``; it never triggers
    a remote write (ADR 0035).
    """

    serializer_class = QuizExportBatchDetailSerializer

    @extend_schema(
        request=None,
        responses={200: QuizExportBatchDetailSerializer, 404: dict},
    )
    def post(self, request: Request, course_id: str, quiz_id: int, batch_id: int) -> Response:
        course, quiz, membership = _quiz(request, course_id, quiz_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = export.reconcile_export(quiz=quiz, batch_id=batch_id)
        if batch is None:
            raise exceptions.NotFound()
        detail = export.export_batch_detail(quiz=quiz, batch_id=batch.pk)
        assert detail is not None
        return Response(QuizExportBatchDetailSerializer(detail).data)


class QuizExportRetryView(APIView):
    """POST retry a batch's definite-failure items.

    Instructor-only. Resets ``failed`` items to pending and re-enqueues
    them on the course export job — accepted/sent outcomes are never
    repeated. ``uncertain`` items must be reconciled first; a stale
    release, revision, destination, or active job returns 409.
    """

    serializer_class = QuizExportBatchSerializer

    @extend_schema(
        request=None,
        responses={202: QuizExportBatchSerializer, 404: dict, 409: dict},
    )
    def post(self, request: Request, course_id: str, quiz_id: int, batch_id: int) -> Response:
        course, quiz, membership = _quiz(request, course_id, quiz_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = export.retry_export(quiz=quiz, batch_id=batch_id, actor=cast(User, request.user))
        if batch is None:
            raise exceptions.NotFound()
        payload = next(b for b in export.export_batches(quiz=quiz) if b["id"] == batch.pk)
        return Response(QuizExportBatchSerializer(payload).data, status=status.HTTP_202_ACCEPTED)


class QuizResponsesCsvView(APIView):
    """GET the quiz's responses/scores as CSV (staff members)."""

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="format",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Ignored",
            )
        ],
        responses={(200, "text/csv"): OpenApiTypes.BINARY},
    )
    def get(self, request: Request, course_id: str, quiz_id: int) -> HttpResponse:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        body = export.attempts_csv(quiz=quiz)
        response = HttpResponse(body, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="quiz-{quiz.pk}-responses.csv"'
        return response
