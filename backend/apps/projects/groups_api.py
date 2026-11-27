"""Project group membership API (ADR 0063).

Two scopes share this module:

- **Learner** (``/api/v1/learner/...``): approved students (ADR 0038)
  read their group state and add-member candidate list, add roster
  students to their group (auto-creating it on first add), and remove
  members — including themselves. Everyone else gets 404.
- **Staff** (``/api/v1/courses/...``): instructors *and* TAs (the M5
  broadening) list all project groups with the full active roster and
  create/replace/delete memberships — the correction path for
  mis-formed or abandoned groups.

Membership mutations bump ``results_revision`` (selection/export
fan-out depends on current members) and serialize on the project row
lock shared with submission intake.
"""

from typing import Any, cast

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses.models import Course
from apps.lms.models import Enrollment
from apps.projects import groups, submissions
from apps.projects.api import _project
from apps.projects.models import CodeProject, ProjectGroup


def _learner_scope(
    request: Request, course_id: str, project_id: int
) -> tuple[Course, CodeProject, Enrollment]:
    """Resolve course + project + caller enrollment inside learner scope."""
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    enrollment = submissions.learner_enrollment_for(cast(User, request.user), course)
    if enrollment is None:
        raise Http404
    project = get_object_or_404(
        CodeProject.objects.select_related("assignment", "course"),
        pk=project_id,
        course=course,
    )
    return course, project, enrollment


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


def _group_or_404(project: CodeProject, group_id: int) -> ProjectGroup:
    return get_object_or_404(ProjectGroup, pk=group_id, project=project)


# --- Learner views ---


class LearnerProjectGroupView(APIView):
    """GET the caller's group state and add-member candidates."""

    serializer_class = LearnerGroupDocumentSerializer

    @extend_schema(responses={200: LearnerGroupDocumentSerializer})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, enrollment = _learner_scope(request, course_id, project_id)
        return Response(groups.learner_group_document(project, enrollment))


class LearnerGroupMemberAddView(APIView):
    """POST add a roster student to the caller's group (creates it)."""

    serializer_class = LearnerGroupDocumentSerializer

    @extend_schema(request=MemberAddSerializer, responses={200: LearnerGroupDocumentSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, enrollment = _learner_scope(request, course_id, project_id)
        serializer = MemberAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        groups.learner_add_member(
            project=project,
            enrollment=enrollment,
            actor=cast(User, request.user),
            target_enrollment_id=data["enrollment_id"],
        )
        return Response(groups.learner_group_document(project, enrollment))


class LearnerGroupMemberRemoveView(APIView):
    """DELETE remove a member (self included) from the caller's group."""

    serializer_class = LearnerGroupDocumentSerializer

    @extend_schema(responses={200: LearnerGroupDocumentSerializer})
    def delete(
        self, request: Request, course_id: str, project_id: int, enrollment_id: int
    ) -> Response:
        _course, project, enrollment = _learner_scope(request, course_id, project_id)
        groups.learner_remove_member(
            project=project,
            enrollment=enrollment,
            target_enrollment_id=enrollment_id,
        )
        return Response(groups.learner_group_document(project, enrollment))


# --- Staff views ---


class StaffGroupListCreateView(APIView):
    """GET all project groups + roster; POST create a group (staff)."""

    serializer_class = StaffGroupsDocumentSerializer

    @extend_schema(responses={200: StaffGroupsDocumentSerializer})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        return Response(groups.staff_groups_document(project))

    @extend_schema(
        request=GroupCreateSerializer,
        responses={201: LearnerGroupSerializer},
    )
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = GroupCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        doc = groups.staff_create_group(
            project=project,
            member_enrollment_ids=data["member_enrollment_ids"],
            actor=cast(User, request.user),
        )
        return Response(doc["group"], status=status.HTTP_201_CREATED)


class StaffGroupMembersView(APIView):
    """PUT replace a group's member roster (staff correction path)."""

    serializer_class = LearnerGroupSerializer

    @extend_schema(request=GroupMembersUpdateSerializer, responses={200: LearnerGroupSerializer})
    def put(self, request: Request, course_id: str, project_id: int, group_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        group = _group_or_404(project, group_id)
        serializer = GroupMembersUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        doc = groups.staff_set_members(
            project=project,
            group=group,
            member_enrollment_ids=data["member_enrollment_ids"],
        )
        return Response(doc["group"])


class StaffGroupDetailView(APIView):
    """DELETE a group that has no attempts (staff)."""

    @extend_schema(responses={204: None})
    def delete(self, request: Request, course_id: str, project_id: int, group_id: int) -> Response:
        from django.db import transaction

        from apps.projects.models import CodeAttempt

        _course, project, _membership = _project(request, course_id, project_id)
        group = _group_or_404(project, group_id)
        with transaction.atomic():
            locked_group = ProjectGroup.objects.select_for_update().get(pk=group.pk)
            if CodeAttempt.objects.filter(group=locked_group).exists():
                raise exceptions.ValidationError(
                    {
                        "detail": (
                            "Groups with submissions cannot be deleted; "
                            "empty the member list instead."
                        )
                    }
                )
            locked_group.members.all().delete()
            locked_group.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
