"""Grading score-preview API (P06-01).

``POST .../grading/score-preview/`` computes the authoritative score for
a candidate input set without persisting anything — the grading UI uses
it to preview rubric selections before P06-02's transactional save
exists. Scores are always recomputed server-side; clients cannot submit
a score. Reads are open to any course member (TAs grade); non-members
get 404.
"""

from typing import Any, cast

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.grading import services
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


class ScorePreviewRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Candidate grading inputs; ``score`` and other unknown keys are rejected."""

    question_id = serializers.IntegerField()
    selected_item_ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    manual_score = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    adjustment = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, dict):
            known = {
                name
                for name, field in self.fields.items()
                if not field.read_only and not field.write_only
            }
            unknown = sorted(set(data) - known)
            if unknown:
                raise exceptions.ValidationError({key: "Unsupported field." for key in unknown})
        return cast(dict[str, Any], super().to_internal_value(data))


class ScorePreviewSerializer(serializers.Serializer[dict[str, Any]]):
    """Authoritative computation; decimal values serialize as strings."""

    score = serializers.CharField(read_only=True)
    max_points = serializers.CharField(read_only=True)
    scoring_mode = serializers.CharField(read_only=True)


class ScorePreviewView(APIView):
    """POST a candidate input set and return the computed score."""

    serializer_class = ScorePreviewRequestSerializer

    @extend_schema(
        request=ScorePreviewRequestSerializer,
        responses={200: ScorePreviewSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        serializer = ScorePreviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        question = get_object_or_404(Question, pk=data["question_id"], assignment=assignment)
        computation = services.compute_score(
            question,
            selected_item_ids=data.get("selected_item_ids") or [],
            manual_score=data.get("manual_score"),
            adjustment=data.get("adjustment"),
        )
        return Response(
            ScorePreviewSerializer(
                {
                    "score": str(computation.score),
                    "max_points": str(computation.max_points),
                    "scoring_mode": computation.scoring_mode,
                }
            ).data
        )
