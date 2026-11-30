"""Quiz grading + release API (P28-01, PLAN.md Phase 28).

Staff-only routes under ``courses/<id>/quizzes/<id>/...``: manual grade
writes are revision-checked and append ``QuizGradeEntry`` audit rows;
release is a permanent-open course-wide event (ProjectRelease parity).
Learner surfaces expose scores only through the release-gated fields in
``attempts.learner_attempt_document`` — nothing here is learner-visible.
"""

from decimal import Decimal, InvalidOperation
from typing import Any

from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.quizzes import grading
from apps.quizzes.api import _quiz
from apps.quizzes.models import Quiz, QuizAttempt, QuizQuestion


class QuizGradeSaveSerializer(serializers.Serializer[dict[str, Any]]):
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, required=False, allow_null=True
    )
    comment = serializers.CharField(required=False, allow_blank=True, max_length=5000)
    excluded = serializers.BooleanField(required=False, default=False)
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class QuizGradeSerializer(serializers.Serializer[dict[str, Any]]):
    state = serializers.CharField(read_only=True)
    points = serializers.CharField(read_only=True, allow_null=True)
    max_points = serializers.CharField(read_only=True)
    source = serializers.CharField(read_only=True, allow_null=True)  # type: ignore[assignment]
    comment = serializers.CharField(read_only=True)
    revision = serializers.IntegerField(read_only=True)


class QuizAttemptGradeView(APIView):
    """PUT sets one leaf grade (score/comment/exclude) with CAS."""

    @extend_schema(request=QuizGradeSaveSerializer, responses={200: QuizGradeSerializer})
    def put(
        self,
        request: Request,
        course_id: str,
        quiz_id: int,
        attempt_id: int,
        question_id: int,
    ) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        attempt = get_object_or_404(QuizAttempt, pk=attempt_id, quiz=quiz)
        question = get_object_or_404(
            QuizQuestion, pk=question_id, quiz=quiz, question_type__isnull=False
        )
        serializer = QuizGradeSaveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        points = data.get("points")
        if points is not None:
            try:
                points = Decimal(str(points))
            except (InvalidOperation, ValueError):
                raise serializers.ValidationError({"points": "Must be a decimal."}) from None
        grade = grading.set_manual_grade(
            quiz=quiz,
            attempt=attempt,
            question=question,
            points=points,
            points_provided="points" in data,
            comment=data.get("comment", ""),
            excluded=bool(data.get("excluded")),
            expected_revision=data.get("expected_revision"),
            actor=request.user,  # type: ignore[arg-type]
        )
        return Response(
            {
                "state": grade.state,
                "points": str(grade.points) if grade.points is not None else None,
                "max_points": str(grade.max_points),
                "source": grade.source,
                "comment": grade.comment,
                "revision": grade.revision,
            }
        )


class QuizGradeTargetSerializer(serializers.Serializer[dict[str, Any]]):
    attempt_id = serializers.IntegerField()
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class QuizGroupGradeApplySerializer(serializers.Serializer[dict[str, Any]]):
    targets = serializers.ListField(child=QuizGradeTargetSerializer(), min_length=1, max_length=500)
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, required=False, allow_null=True
    )
    comment = serializers.CharField(required=False, allow_blank=True, max_length=5000)
    excluded = serializers.BooleanField(required=False, default=False)


class QuizGroupGradeResultSerializer(serializers.Serializer[dict[str, Any]]):
    attempt_id = serializers.IntegerField(read_only=True, allow_null=True)
    status = serializers.CharField(read_only=True)
    revision = serializers.IntegerField(read_only=True, allow_null=True, required=False)
    detail = serializers.CharField(read_only=True, allow_null=True, required=False)
    grade = serializers.DictField(read_only=True, required=False)


class QuizGroupGradeApplyResultSerializer(serializers.Serializer[dict[str, Any]]):
    results = QuizGroupGradeResultSerializer(many=True, read_only=True)


class QuizGradingGroupsView(APIView):
    """GET one leaf question's attempts grouped by identical answer."""

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request: Request, course_id: str, quiz_id: int, question_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        question = get_object_or_404(
            QuizQuestion, pk=question_id, quiz=quiz, question_type__isnull=False
        )
        return Response(grading.question_grading_groups(quiz=quiz, question=question))


class QuizGroupGradeApplyView(APIView):
    """POST apply one grade (points/comment/exclude) to many attempts.

    Same semantics as the single-grade PUT, fanned out per target with
    independent CAS checks — a stale target reports ``conflict`` without
    aborting the rest.
    """

    @extend_schema(
        request=QuizGroupGradeApplySerializer,
        responses={200: QuizGroupGradeApplyResultSerializer},
    )
    def post(self, request: Request, course_id: str, quiz_id: int, question_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        question = get_object_or_404(
            QuizQuestion, pk=question_id, quiz=quiz, question_type__isnull=False
        )
        serializer = QuizGroupGradeApplySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        points = data.get("points")
        if points is not None:
            try:
                points = Decimal(str(points))
            except (InvalidOperation, ValueError):
                raise serializers.ValidationError({"points": "Must be a decimal."}) from None
        results = grading.apply_group_grade(
            quiz=quiz,
            question=question,
            targets=list(data["targets"]),
            points=points,
            points_provided="points" in data,
            comment=data.get("comment", ""),
            excluded=bool(data.get("excluded")),
            actor=request.user,  # type: ignore[arg-type]
        )
        return Response({"results": results})


class QuizReleaseStateSerializer(serializers.Serializer[dict[str, Any]]):
    released = serializers.BooleanField(read_only=True)
    released_at = serializers.DateTimeField(read_only=True, allow_null=True)
    released_by = serializers.CharField(read_only=True, allow_null=True)


class QuizReleaseView(APIView):
    """GET release state; POST finalizes grade release (idempotent)."""

    @extend_schema(responses={200: QuizReleaseStateSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        return Response(_release_document(quiz))

    @extend_schema(request=None, responses={200: QuizReleaseStateSerializer})
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        grading.release_quiz(quiz=quiz, actor=request.user)  # type: ignore[arg-type]
        quiz.refresh_from_db()
        return Response(_release_document(quiz))


def _release_document(quiz: Quiz) -> dict[str, Any]:
    release = grading.release_for(quiz)
    if release is None:
        return {"released": False, "released_at": None, "released_by": None}
    released_by = release.released_by
    return {
        "released": True,
        "released_at": release.released_at,
        "released_by": released_by.get_full_name() or released_by.email if released_by else None,
    }
