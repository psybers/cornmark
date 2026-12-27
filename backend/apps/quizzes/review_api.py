"""Quiz review/export readiness API."""

from typing import Any

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.quizzes.api import _quiz
from apps.quizzes.review import review_readiness


class QuizReviewReadinessSerializer(serializers.Serializer[dict[str, Any]]):
    active_enrollments = serializers.IntegerField(read_only=True)
    submitted_attempts = serializers.IntegerField(read_only=True)
    in_progress_attempts = serializers.IntegerField(read_only=True)
    no_attempts = serializers.IntegerField(read_only=True)
    fully_graded_submitted_attempts = serializers.IntegerField(read_only=True)
    incomplete_submitted_attempts = serializers.IntegerField(read_only=True)
    ungraded_items = serializers.IntegerField(read_only=True)
    open_regrade_requests = serializers.IntegerField(read_only=True)
    provider_ineligible_exportable_totals = serializers.IntegerField(read_only=True)


class QuizReviewReadinessView(APIView):
    """GET compact quiz release/export readiness counts (course members)."""

    @extend_schema(responses={200: QuizReviewReadinessSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        return Response(QuizReviewReadinessSerializer(review_readiness(quiz=quiz)).data)
