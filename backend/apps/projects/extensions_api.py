"""Course-level code-project extension endpoints (ADR 0069).

Staff (instructors and TAs) may list extensions; the course extension-management
policy controls who may create, edit, or delete them (ADR 0136). The tab is course-scoped because an
instructor typically reviews every project's accommodations together,
but each grant remains pinned to one ``CodeProject`` submission scope.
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
from apps.projects import extensions
from apps.projects.api import _course_and_member
from apps.projects.models import CodeProject, ProjectExtension


def _extension(
    request: Request, course_id: str, extension_id: int
) -> tuple[Course, ProjectExtension, CourseMember]:
    course, membership = _course_and_member(request, course_id)
    extension = get_object_or_404(
        ProjectExtension.objects.select_related(
            "project",
            "project__assignment",
            "project__course",
            "enrollment__student",
            "enrollment__course",
            "group",
            "created_by",
        ).prefetch_related(
            "group__members__enrollment__student",
            "group__members__enrollment__course",
        ),
        pk=extension_id,
        project__course=course,
    )
    return course, extension, membership


# --- Serializers ---


class ExtensionTargetMemberSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class ExtensionTargetSerializer(serializers.Serializer[dict[str, Any]]):
    type = serializers.ChoiceField(choices=ProjectExtension.TargetKind.choices, read_only=True)
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    members = ExtensionTargetMemberSerializer(many=True, read_only=True)


class ExtensionDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    project_id = serializers.IntegerField(read_only=True)
    project_name = serializers.CharField(read_only=True)
    project_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    project_attempt_limit = serializers.IntegerField(allow_null=True, read_only=True)
    target = ExtensionTargetSerializer(read_only=True)
    extra_attempts = serializers.IntegerField(allow_null=True, read_only=True)
    extended_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_attempt_limit = serializers.IntegerField(allow_null=True, read_only=True)
    effective_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    created_by_email = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class ExtensionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    project_id = serializers.IntegerField(min_value=1)
    # ``learner`` resolves to the student's current submission scope —
    # their group when grouped, otherwise the enrollment itself.
    target_type = serializers.ChoiceField(
        choices=[
            *ProjectExtension.TargetKind.choices,
            (extensions.LEARNER_TARGET_TYPE, "Learner"),
        ]
    )
    target_id = serializers.IntegerField(min_value=1)
    extra_attempts = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    extended_due_at = serializers.DateTimeField(allow_null=True, required=False)


class ExtensionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    extra_attempts = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    extended_due_at = serializers.DateTimeField(allow_null=True, required=False)


# --- Views ---


class CourseExtensionListCreateView(APIView):
    """GET lists course extensions; POST creates one (policy-gated)."""

    serializer_class = ExtensionDocumentSerializer

    @extend_schema(responses={200: ExtensionDocumentSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        return Response(
            [extensions.extension_document(ext) for ext in extensions.course_extensions(course)]
        )

    @extend_schema(request=ExtensionCreateSerializer, responses={201: ExtensionDocumentSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        course_permissions.require_extension_management(course=course, membership=membership)
        serializer = ExtensionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        project = get_object_or_404(CodeProject, pk=data["project_id"], course=course)
        extension = extensions.create_extension(
            project=project,
            target_type=data["target_type"],
            target_id=data["target_id"],
            extra_attempts=data.get("extra_attempts"),
            extended_due_at=data.get("extended_due_at"),
            actor=cast(User, request.user),
        )
        extension = get_object_or_404(
            ProjectExtension.objects.select_related(
                "project__assignment",
                "project__course",
                "enrollment__student",
                "enrollment__course",
                "group",
                "created_by",
            ).prefetch_related(
                "group__members__enrollment__student",
                "group__members__enrollment__course",
            ),
            pk=extension.pk,
        )
        return Response(extensions.extension_document(extension), status=status.HTTP_201_CREATED)


class CourseExtensionDetailView(APIView):
    """PATCH/DELETE one course extension (policy-gated)."""

    serializer_class = ExtensionDocumentSerializer

    @extend_schema(responses={200: ExtensionDocumentSerializer})
    def get(self, request: Request, course_id: str, extension_id: int) -> Response:
        _course, extension, _membership = _extension(request, course_id, extension_id)
        return Response(extensions.extension_document(extension))

    @extend_schema(request=ExtensionUpdateSerializer, responses={200: ExtensionDocumentSerializer})
    def patch(self, request: Request, course_id: str, extension_id: int) -> Response:
        course, extension, membership = _extension(request, course_id, extension_id)
        course_permissions.require_extension_management(course=course, membership=membership)
        serializer = ExtensionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        extension = extensions.update_extension(
            extension=extension,
            extra_attempts=data.get("extra_attempts"),
            extra_attempts_set="extra_attempts" in data,
            extended_due_at=data.get("extended_due_at"),
            extended_due_at_set="extended_due_at" in data,
        )
        return Response(extensions.extension_document(extension))

    @extend_schema(responses={204: None})
    def delete(self, request: Request, course_id: str, extension_id: int) -> Response:
        course, extension, membership = _extension(request, course_id, extension_id)
        course_permissions.require_extension_management(course=course, membership=membership)
        extensions.delete_extension(extension=extension)
        return Response(status=status.HTTP_204_NO_CONTENT)
