"""Course-level quiz extension endpoints (ADR 0114).

Staff (instructors and TAs) may list extensions; only instructors may
create, edit, or delete them — same rule as code-project and
PDF-assignment extensions (ADR 0069/0114). Quizzes have no group
submissions, so every grant targets one roster ``Enrollment``.
"""

from typing import Any, cast

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.quizzes import extensions
from apps.quizzes.api import _course_and_member
from apps.quizzes.models import Quiz, QuizExtension


def _instructor_only(membership: CourseMember) -> None:
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied("Only course instructors can manage extensions.")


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
    extended_due_at = serializers.DateTimeField(read_only=True)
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
    extended_due_at = serializers.DateTimeField()


class QuizExtensionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    extended_due_at = serializers.DateTimeField(required=False)


# --- Views ---


class CourseQuizExtensionListCreateView(APIView):
    """GET lists course quiz extensions; POST creates one (instructor only)."""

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
        _instructor_only(membership)
        serializer = QuizExtensionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        quiz = get_object_or_404(Quiz, pk=data["quiz_id"], course=course)
        extension = extensions.create_extension(
            quiz=quiz,
            target_type=data["target_type"],
            target_id=data["target_id"],
            extended_due_at=data["extended_due_at"],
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
    """PATCH/DELETE one course quiz extension (instructor only)."""

    serializer_class = QuizExtensionDocumentSerializer

    @extend_schema(responses={200: QuizExtensionDocumentSerializer})
    def get(self, request: Request, course_id: str, extension_id: int) -> Response:
        _course, extension, _membership = _extension(request, course_id, extension_id)
        return Response(extensions.extension_document(extension))

    @extend_schema(
        request=QuizExtensionUpdateSerializer, responses={200: QuizExtensionDocumentSerializer}
    )
    def patch(self, request: Request, course_id: str, extension_id: int) -> Response:
        _course, extension, membership = _extension(request, course_id, extension_id)
        _instructor_only(membership)
        serializer = QuizExtensionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        extension = extensions.update_extension(
            extension=extension,
            extended_due_at=data.get("extended_due_at"),
            extended_due_at_set="extended_due_at" in data,
        )
        return Response(extensions.extension_document(extension))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, course_id: str, extension_id: int) -> Response:
        _course, extension, membership = _extension(request, course_id, extension_id)
        _instructor_only(membership)
        extensions.delete_extension(extension=extension)
        return Response(status=status.HTTP_204_NO_CONTENT)
