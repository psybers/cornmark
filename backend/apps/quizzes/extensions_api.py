"""Course-level quiz extension endpoints (ADRs 0114 and 0138).

Staff (instructors and TAs) may list extensions; the course extension-management
policy controls who may create, edit, or delete them (ADR 0136). Quizzes have no group
submissions, so every grant targets one roster ``Enrollment``.
"""

from typing import Any, cast

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import permissions as course_permissions
from apps.courses.models import Course, CourseMember
from apps.quizzes import extensions
from apps.quizzes.api import _course_and_member
from apps.quizzes.models import Quiz, QuizExtension


def _extension(
    request: Request, course_id: str, extension_id: int
) -> tuple[Course, QuizExtension, CourseMember]:
    course, membership = _course_and_member(request, course_id)
    extension = get_object_or_404(
        QuizExtension.objects.select_related(
            "quiz",
            "quiz__assignment",
            "quiz__course",
            "enrollment__student",
            "enrollment__course",
            "created_by",
        ),
        pk=extension_id,
        quiz__course=course,
    )
    return course, extension, membership


# --- Serializers ---


class QuizExtensionTargetSerializer(serializers.Serializer[dict[str, Any]]):
    type = serializers.CharField(read_only=True)
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    members = serializers.ListField(read_only=True)


class QuizExtensionDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    quiz_id = serializers.IntegerField(read_only=True)
    quiz_name = serializers.CharField(read_only=True)
    quiz_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    target = QuizExtensionTargetSerializer(read_only=True)
    extra_time_minutes = serializers.IntegerField(allow_null=True, read_only=True)
    extended_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    created_by_email = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class QuizExtensionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    quiz_id = serializers.IntegerField(min_value=1)
    # ``learner`` is accepted for symmetry with the other extension
    # endpoints; quizzes have no groups so it always means the student.
    target_type = serializers.ChoiceField(choices=["student", extensions.LEARNER_TARGET_TYPE])
    target_id = serializers.IntegerField(min_value=1)
    extra_time_minutes = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
        max_value=extensions.MAX_EXTRA_TIME_MINUTES,
    )
    extended_due_at = serializers.DateTimeField(required=False, allow_null=True)


class QuizExtensionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    # No maximum here: PATCH may echo an unchanged migrated legacy total
    # above the current edit bound. The service enforces the bound only
    # when the value actually changes.
    extra_time_minutes = serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=1,
    )
    extended_due_at = serializers.DateTimeField(required=False, allow_null=True)


# --- Views ---


class CourseQuizExtensionListCreateView(APIView):
    """GET lists course quiz extensions; POST creates one (policy-gated)."""

    serializer_class = QuizExtensionDocumentSerializer

    @extend_schema(responses={200: QuizExtensionDocumentSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        return Response(
            [extensions.extension_document(ext) for ext in extensions.course_extensions(course)]
        )

    @extend_schema(
        request=QuizExtensionCreateSerializer, responses={201: QuizExtensionDocumentSerializer}
    )
    def post(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        course_permissions.require_extension_management(course=course, membership=membership)
        serializer = QuizExtensionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        quiz = get_object_or_404(Quiz, pk=data["quiz_id"], course=course)
        extension = extensions.create_extension(
            quiz=quiz,
            target_type=data["target_type"],
            target_id=data["target_id"],
            extra_time_minutes=data.get("extra_time_minutes"),
            extended_due_at=data.get("extended_due_at"),
            actor=cast(User, request.user),
        )
        extension = get_object_or_404(
            QuizExtension.objects.select_related(
                "quiz__assignment",
                "quiz__course",
                "enrollment__student",
                "enrollment__course",
                "created_by",
            ),
            pk=extension.pk,
        )
        return Response(extensions.extension_document(extension), status=status.HTTP_201_CREATED)


class CourseQuizExtensionDetailView(APIView):
    """PATCH/DELETE one course quiz extension (policy-gated)."""

    serializer_class = QuizExtensionDocumentSerializer

    @extend_schema(responses={200: QuizExtensionDocumentSerializer})
    def get(self, request: Request, course_id: str, extension_id: int) -> Response:
        _course, extension, _membership = _extension(request, course_id, extension_id)
        return Response(extensions.extension_document(extension))

    @extend_schema(
        request=QuizExtensionUpdateSerializer, responses={200: QuizExtensionDocumentSerializer}
    )
    def patch(self, request: Request, course_id: str, extension_id: int) -> Response:
        course, extension, membership = _extension(request, course_id, extension_id)
        course_permissions.require_extension_management(course=course, membership=membership)
        serializer = QuizExtensionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        extension = extensions.update_extension(
            extension=extension,
            extra_time_minutes=data.get("extra_time_minutes"),
            extra_time_minutes_set="extra_time_minutes" in data,
            extended_due_at=data.get("extended_due_at"),
            extended_due_at_set="extended_due_at" in data,
            actor=cast(User, request.user),
        )
        return Response(extensions.extension_document(extension))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, course_id: str, extension_id: int) -> Response:
        course, extension, membership = _extension(request, course_id, extension_id)
        course_permissions.require_extension_management(course=course, membership=membership)
        extensions.delete_extension(extension=extension, actor=cast(User, request.user))
        return Response(status=status.HTTP_204_NO_CONTENT)
