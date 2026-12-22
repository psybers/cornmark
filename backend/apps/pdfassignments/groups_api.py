"""PDF-assignment group membership API (P20-02, ADR 0073/0064).

Two scopes share this module:

- **Learner** (``/api/v1/learner/...``): approved students (ADR 0038)
  read their group state and add-member candidate list, add roster
  students to their group (auto-creating it on first add), and remove
  *other* members — self-removal is rejected so a member can only
  leave when someone else removes them. Everyone else gets 404.
- **Staff** (``/api/v1/courses/...``): instructors *and* TAs (the M5
  broadening) list all assignment groups with the full active roster
  and create/replace/delete memberships — the correction path for
  mis-formed or abandoned groups.

Membership mutations bump ``PdfAssignment.results_revision`` (group-aware
submission/review fan-out depends on current members) and serialize on
the ``PdfAssignment`` row lock shared with submission intake.
"""

from typing import Any, cast

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course
from apps.lms.models import Enrollment
from apps.pdfassignments import groups
from apps.pdfassignments.api import _pdf
from apps.pdfassignments.models import PdfAssignment, PdfAssignmentGroup


def _learner_scope(
    request: Request, course_id: str, pdf_id: int
) -> tuple[Course, PdfAssignment, Enrollment]:
    """Resolve course + published pdf assignment + caller enrollment.

    Draft assignments 404 for learners exactly like quizzes (ADR 0098):
    no existence leak, and every learner write (upload, group
    membership, page selections) funnels through this scope.
    """
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    enrollment = course_services.learner_enrollment_for_request(
        cast(User, request.user), course, request
    )
    if enrollment is None:
        raise Http404
    pdf = get_object_or_404(
        PdfAssignment.objects.select_related("assignment", "course"),
        pk=pdf_id,
        course=course,
        state=PdfAssignment.State.PUBLISHED,
    )
    return course, pdf, enrollment


# --- Serializers ---


class RosterMemberSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class LearnerGroupSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    members = RosterMemberSerializer(many=True, read_only=True)


class GroupCandidateSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class LearnerGroupDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    enabled = serializers.BooleanField(read_only=True)
    group_max_size = serializers.IntegerField(allow_null=True, read_only=True)
    enrollment_id = serializers.IntegerField(read_only=True)
    group = LearnerGroupSerializer(allow_null=True, read_only=True)
    candidates = GroupCandidateSerializer(many=True, read_only=True)


class StaffStudentSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    group_id = serializers.IntegerField(allow_null=True, read_only=True)


class StaffGroupsDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    groups = LearnerGroupSerializer(many=True, read_only=True)
    students = StaffStudentSerializer(many=True, read_only=True)


class MemberAddSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(min_value=1)


class GroupCreateSerializer(serializers.Serializer[dict[str, Any]]):
    member_enrollment_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=True
    )


class GroupMembersUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    member_enrollment_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=True
    )


def _group_or_404(pdf: PdfAssignment, group_id: int) -> PdfAssignmentGroup:
    return get_object_or_404(PdfAssignmentGroup, pk=group_id, pdf_assignment=pdf)


# --- Learner views ---


class LearnerPdfGroupView(APIView):
    """GET the caller's group state and add-member candidates."""

    serializer_class = LearnerGroupDocumentSerializer

    @extend_schema(responses={200: LearnerGroupDocumentSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        return Response(groups.learner_group_document(pdf, enrollment))


class LearnerPdfGroupMemberAddView(APIView):
    """POST add a roster student to the caller's group (creates it)."""

    serializer_class = LearnerGroupDocumentSerializer

    @extend_schema(request=MemberAddSerializer, responses={200: LearnerGroupDocumentSerializer})
    def post(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        serializer = MemberAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        groups.learner_add_member(
            pdf=pdf,
            enrollment=enrollment,
            actor=cast(User, request.user),
            target_enrollment_id=data["enrollment_id"],
        )
        return Response(groups.learner_group_document(pdf, enrollment))


class LearnerPdfGroupMemberRemoveView(APIView):
    """DELETE remove another member from the caller's group (no self-removal)."""

    serializer_class = LearnerGroupDocumentSerializer

    @extend_schema(responses={200: LearnerGroupDocumentSerializer})
    def delete(self, request: Request, course_id: str, pdf_id: int, enrollment_id: int) -> Response:
        _course, pdf, enrollment = _learner_scope(request, course_id, pdf_id)
        groups.learner_remove_member(
            pdf=pdf,
            enrollment=enrollment,
            target_enrollment_id=enrollment_id,
        )
        return Response(groups.learner_group_document(pdf, enrollment))


# --- Staff views ---


class StaffPdfGroupListCreateView(APIView):
    """GET all assignment groups + roster; POST create a group (staff)."""

    serializer_class = StaffGroupsDocumentSerializer

    @extend_schema(responses={200: StaffGroupsDocumentSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        return Response(groups.staff_groups_document(pdf))

    @extend_schema(
        request=GroupCreateSerializer,
        responses={201: LearnerGroupSerializer},
    )
    def post(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        serializer = GroupCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        doc = groups.staff_create_group(
            pdf=pdf,
            member_enrollment_ids=data["member_enrollment_ids"],
            actor=cast(User, request.user),
        )
        return Response(doc["group"], status=status.HTTP_201_CREATED)


class StaffPdfGroupMembersView(APIView):
    """PUT replace a group's member roster (staff correction path)."""

    serializer_class = LearnerGroupSerializer

    @extend_schema(request=GroupMembersUpdateSerializer, responses={200: LearnerGroupSerializer})
    def put(self, request: Request, course_id: str, pdf_id: int, group_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        group = _group_or_404(pdf, group_id)
        serializer = GroupMembersUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        doc = groups.staff_set_members(
            pdf=pdf,
            group=group,
            member_enrollment_ids=data["member_enrollment_ids"],
        )
        return Response(doc["group"])


class StaffPdfGroupDetailView(APIView):
    """DELETE a group that has no submissions (staff)."""

    @extend_schema(responses={204: None})
    def delete(self, request: Request, course_id: str, pdf_id: int, group_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        group = _group_or_404(pdf, group_id)
        groups.staff_delete_group(pdf=pdf, group=group)
        return Response(status=status.HTTP_204_NO_CONTENT)
