"""Assignment outline API (P04-01).

Reads are open to any course member (instructors and TAs both need the
outline for grading); every mutation is instructor-only — TAs grade
confirmed submissions but do not edit setup (PLAN.md §3, AGENTS.md).
Non-members get the same 404 as unrelated users; TA writes get 403.

Mutations return the fresh outline document (``questions`` tree +
``summary`` with the LMS-total comparison) so the editor never has to
reconcile a partial response.
"""

from typing import Any, cast

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.assignments import services
from apps.assignments.models import Question
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment


def _course_assignment(
    request: Request, course_id: str, assignment_id: int
) -> tuple[Course, Assignment, CourseMember]:
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    membership = course_services.membership_for(cast(User, request.user), course)
    if membership is None:
        raise Http404
    assignment = get_object_or_404(Assignment, pk=assignment_id, course=course)
    return course, assignment, membership


def _outline_response(assignment: Assignment) -> dict[str, Any]:
    questions, summary = services.outline_document(assignment)
    publication = services.publication_for(assignment)
    return {
        "questions": questions,
        "summary": summary,
        "published_at": publication.published_at.isoformat() if publication else None,
        "published_by_email": (
            publication.published_by.email if publication and publication.published_by else None
        ),
    }


class OutlineQuestionSerializer(serializers.Serializer[dict[str, Any]]):
    """Flat outline node in depth-first order; points are decimal strings."""

    id = serializers.IntegerField(read_only=True)
    parent_id = serializers.IntegerField(allow_null=True, read_only=True)
    title = serializers.CharField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    position = serializers.IntegerField(read_only=True)
    depth = serializers.IntegerField(read_only=True)
    total_points = serializers.CharField(read_only=True)
    descendant_count = serializers.IntegerField(read_only=True)


class OutlineSummarySerializer(serializers.Serializer[dict[str, Any]]):
    leaf_total = serializers.CharField(read_only=True)
    leaf_count = serializers.IntegerField(read_only=True)
    question_count = serializers.IntegerField(read_only=True)
    points_possible = serializers.CharField(allow_null=True, read_only=True)
    points_match = serializers.BooleanField(read_only=True)


class OutlineSerializer(serializers.Serializer[dict[str, Any]]):
    questions = OutlineQuestionSerializer(many=True, read_only=True)
    summary = OutlineSummarySerializer(read_only=True)
    published_at = serializers.DateTimeField(allow_null=True, read_only=True)
    published_by_email = serializers.CharField(allow_null=True, read_only=True)


class QuestionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    title = serializers.CharField(max_length=200)
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    parent_id = serializers.IntegerField(allow_null=True, required=False)
    position = serializers.IntegerField(min_value=0, required=False)


class QuestionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    title = serializers.CharField(max_length=200, required=False)
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    parent_id = serializers.IntegerField(allow_null=True, required=False)
    position = serializers.IntegerField(min_value=0, required=False)


class OutlineView(APIView):
    """GET the assignment's draft outline tree and LMS-total summary."""

    serializer_class = OutlineSerializer

    @extend_schema(responses={200: OutlineSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        return Response(_outline_response(assignment))


class QuestionCreateView(APIView):
    """POST a new outline node (instructor only)."""

    serializer_class = QuestionCreateSerializer

    @extend_schema(request=QuestionCreateSerializer, responses={201: OutlineSerializer})
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        if membership.role != CourseMember.Role.INSTRUCTOR:
            raise exceptions.PermissionDenied("Only course instructors can edit the outline.")
        serializer = QuestionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.create_question(
            assignment=assignment,
            title=data["title"],
            points=data.get("points"),
            parent_id=data.get("parent_id"),
            position=data.get("position"),
        )
        return Response(_outline_response(assignment), status=status.HTTP_201_CREATED)


class _QuestionScopedMixin:
    """Resolve ``question_id`` inside the URL's course/assignment scope.

    Instructor-only: every detail mutation rejects TA writes before
    touching the question row.
    """

    def _question(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> tuple[Assignment, Question]:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        if membership.role != CourseMember.Role.INSTRUCTOR:
            raise exceptions.PermissionDenied("Only course instructors can edit the outline.")
        question = get_object_or_404(Question, pk=question_id, assignment=assignment)
        return assignment, question


class QuestionDetailView(_QuestionScopedMixin, APIView):
    """PATCH/DELETE one outline node (instructor only).

    DELETE removes the node's whole subtree; pass
    ``?confirm_subtree=true`` to confirm the impact when descendants
    exist (otherwise 400; per-node ``descendant_count`` in the outline
    payload supports the deletion preview).
    """

    serializer_class = QuestionUpdateSerializer

    @extend_schema(request=QuestionUpdateSerializer, responses={200: OutlineSerializer})
    def patch(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        question_id: int,
    ) -> Response:
        assignment, question = self._question(request, course_id, assignment_id, question_id)
        serializer = QuestionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_question(
            question=question,
            title=data.get("title"),
            points=data.get("points"),
            points_set="points" in data,
            parent_id=data.get("parent_id"),
            parent_set="parent_id" in data,
            position=data.get("position"),
            position_set="position" in data,
        )
        return Response(_outline_response(assignment))

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="confirm_subtree",
                type=bool,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Set true to confirm deleting the node's whole "
                    "subtree; required when the node has descendants."
                ),
            )
        ],
        responses={200: OutlineSerializer},
    )
    def delete(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        question_id: int,
    ) -> Response:
        assignment, question = self._question(request, course_id, assignment_id, question_id)
        confirm = request.query_params.get("confirm_subtree") in ("true", "1")
        services.delete_question(question=question, confirm_subtree=confirm)
        return Response(_outline_response(assignment))


class OutlinePublishView(APIView):
    """POST publishes / DELETE unpublishes grading setup (instructor only).

    Publishing validates the whole outline and rejects LMS-total
    mismatches, missing leaf points, empty outlines, and non-positive
    leaf totals (the Phase 4 gate criterion). While published, outline
    mutations are locked until unpublish; immutable revisions and
    rubric readiness are P05-03 scope (ADR 0026).
    """

    serializer_class = OutlineSerializer

    def _assignment(self, request: Request, course_id: str, assignment_id: int) -> Assignment:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        if membership.role != CourseMember.Role.INSTRUCTOR:
            raise exceptions.PermissionDenied("Only course instructors can publish grading setup.")
        return assignment

    @extend_schema(responses={200: OutlineSerializer})
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        assignment = self._assignment(request, course_id, assignment_id)
        services.publish_outline(assignment=assignment, actor=cast(User, request.user))
        return Response(_outline_response(assignment))

    @extend_schema(responses={200: OutlineSerializer})
    def delete(self, request: Request, course_id: str, assignment_id: int) -> Response:
        assignment = self._assignment(request, course_id, assignment_id)
        services.unpublish_outline(assignment=assignment)
        return Response(_outline_response(assignment))
