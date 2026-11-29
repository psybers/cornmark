"""Code-project Canvas-sync prompt API (ADR 0075).

Staff (instructors and TAs — the same roles that configure project
settings) list a course's pending prompts and resolve each one
individually: ``accept`` copies the provider value onto the project
setting (open/due dates only), ``dismiss`` records that the change was
seen and declined. Decisions are remembered per provider value, so a
resolved prompt only reappears when Canvas changes the field again.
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
from apps.courses.models import Course, CourseMember
from apps.projects import sync_prompts
from apps.projects.models import ProjectSyncPrompt


def _course_and_member(request: Request, course_id: str) -> tuple[Course, CourseMember]:
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    membership = course_services.membership_for(cast(User, request.user), course)
    if membership is None:
        raise Http404
    return course, membership


def _prompt(
    request: Request, course_id: str, prompt_id: int
) -> tuple[Course, ProjectSyncPrompt, CourseMember]:
    course, membership = _course_and_member(request, course_id)
    prompt = get_object_or_404(
        ProjectSyncPrompt.objects.select_related("project__course", "project__assignment"),
        pk=prompt_id,
        project__course=course,
    )
    return course, prompt, membership


class SyncPromptSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    project_id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    assignment_name = serializers.CharField(read_only=True)
    field = serializers.CharField(read_only=True)
    provider_value = serializers.JSONField(read_only=True, allow_null=True)
    previous_provider_value = serializers.JSONField(read_only=True, allow_null=True)
    project_value = serializers.JSONField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)


class SyncPromptResolveSerializer(serializers.Serializer[dict[str, Any]]):
    action = serializers.ChoiceField(choices=("accept", "dismiss"))


class SyncPromptListView(APIView):
    """GET the course's pending Canvas-change prompts (staff)."""

    serializer_class = SyncPromptSerializer

    @extend_schema(responses={200: SyncPromptSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        return Response(sync_prompts.pending_prompts_for_course(course.pk))


class SyncPromptResolveView(APIView):
    """POST accept/dismiss one pending prompt (staff)."""

    serializer_class = SyncPromptResolveSerializer

    @extend_schema(request=SyncPromptResolveSerializer, responses={200: SyncPromptSerializer})
    def post(self, request: Request, course_id: str, prompt_id: int) -> Response:
        _course, prompt, _membership = _prompt(request, course_id, prompt_id)
        serializer = SyncPromptResolveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        resolved = sync_prompts.resolve_sync_prompt(
            prompt=prompt,
            action=cast(str, serializer.validated_data["action"]),
            actor=cast(User, request.user),
        )
        return Response(sync_prompts.prompt_document(resolved), status=status.HTTP_200_OK)
