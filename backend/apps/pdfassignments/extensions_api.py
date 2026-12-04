"""Course-level PDF-assignment extension endpoints (ADR 0114).

Staff (instructors and TAs) may list extensions; only instructors may
create, edit, or delete them — same rule as code-project extensions
(ADR 0069). The tab is course-scoped because an instructor typically
reviews every assignment's accommodations together, but each grant
remains pinned to one ``PdfAssignment`` submission scope.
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
from apps.pdfassignments import extensions
from apps.pdfassignments.api import _course_and_member
from apps.pdfassignments.models import PdfAssignment, PdfAssignmentExtension


def _instructor_only(membership: CourseMember) -> None:
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied("Only course instructors can manage extensions.")


def _extension(
    request: Request, course_id: str, extension_id: int
) -> tuple[Course, PdfAssignmentExtension, CourseMember]:
    course, membership = _course_and_member(request, course_id)
    extension = get_object_or_404(
        PdfAssignmentExtension.objects.select_related(
            "pdf_assignment",
            "pdf_assignment__assignment",
            "pdf_assignment__course",
            "enrollment__student",
            "enrollment__course",
            "group",
            "created_by",
        ).prefetch_related(
            "group__members__enrollment__student",
            "group__members__enrollment__course",
        ),
        pk=extension_id,
        pdf_assignment__course=course,
    )
    return course, extension, membership


# --- Serializers ---


class PdfExtensionTargetMemberSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class PdfExtensionTargetSerializer(serializers.Serializer[dict[str, Any]]):
    type = serializers.ChoiceField(
        choices=PdfAssignmentExtension.TargetKind.choices, read_only=True
    )
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    members = PdfExtensionTargetMemberSerializer(many=True, read_only=True)


class PdfExtensionDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    pdf_assignment_id = serializers.IntegerField(read_only=True)
    pdf_assignment_name = serializers.CharField(read_only=True)
    pdf_assignment_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    target = PdfExtensionTargetSerializer(read_only=True)
    extended_due_at = serializers.DateTimeField(read_only=True)
    effective_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    created_by_email = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class PdfExtensionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    pdf_assignment_id = serializers.IntegerField(min_value=1)
    # ``learner`` resolves to the student's current submission scope —
    # their group when grouped, otherwise the enrollment itself.
    target_type = serializers.ChoiceField(
        choices=[
            *PdfAssignmentExtension.TargetKind.choices,
            (extensions.LEARNER_TARGET_TYPE, "Learner"),
        ]
    )
    target_id = serializers.IntegerField(min_value=1)
    extended_due_at = serializers.DateTimeField()


class PdfExtensionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    extended_due_at = serializers.DateTimeField(required=False)


# --- Views ---


class CoursePdfExtensionListCreateView(APIView):
    """GET lists course PDF extensions; POST creates one (instructor only)."""

    serializer_class = PdfExtensionDocumentSerializer

    @extend_schema(responses={200: PdfExtensionDocumentSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        return Response(
            [extensions.extension_document(ext) for ext in extensions.course_extensions(course)]
        )

    @extend_schema(
        request=PdfExtensionCreateSerializer, responses={201: PdfExtensionDocumentSerializer}
    )
    def post(self, request: Request, course_id: str) -> Response:
        course, membership = _course_and_member(request, course_id)
        _instructor_only(membership)
        serializer = PdfExtensionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        pdf = get_object_or_404(PdfAssignment, pk=data["pdf_assignment_id"], course=course)
        extension = extensions.create_extension(
            pdf=pdf,
            target_type=data["target_type"],
            target_id=data["target_id"],
            extended_due_at=data["extended_due_at"],
            actor=cast(User, request.user),
        )
        extension = get_object_or_404(
            PdfAssignmentExtension.objects.select_related(
                "pdf_assignment__assignment",
                "pdf_assignment__course",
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


class CoursePdfExtensionDetailView(APIView):
    """PATCH/DELETE one course PDF extension (instructor only)."""

    serializer_class = PdfExtensionDocumentSerializer

    @extend_schema(responses={200: PdfExtensionDocumentSerializer})
    def get(self, request: Request, course_id: str, extension_id: int) -> Response:
        _course, extension, _membership = _extension(request, course_id, extension_id)
        return Response(extensions.extension_document(extension))

    @extend_schema(
        request=PdfExtensionUpdateSerializer, responses={200: PdfExtensionDocumentSerializer}
    )
    def patch(self, request: Request, course_id: str, extension_id: int) -> Response:
        _course, extension, membership = _extension(request, course_id, extension_id)
        _instructor_only(membership)
        serializer = PdfExtensionUpdateSerializer(data=request.data, partial=True)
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
