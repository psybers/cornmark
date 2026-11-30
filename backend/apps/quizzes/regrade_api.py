"""Quiz regrade-request API (ADR 0085).

Staff routes (``courses/<id>/quizzes/<id>/regrade-requests/...``) are
course-member scoped like every other quiz surface; instructors resolve
any request while a TA may resolve only items they last saved (enforced
in ``quizzes.regrade``). The learner route is enrollment-scoped and
release-gated exactly like the learner attempt document — 404 for
unreleased quizzes, non-learners, and out-of-window targets.
"""

from decimal import Decimal, InvalidOperation
from typing import Any, cast

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.lms.models import Enrollment
from apps.quizzes import grading
from apps.quizzes import regrade as regrade_services
from apps.quizzes.api import _quiz
from apps.quizzes.attempts_api import _learner_scope
from apps.quizzes.models import QuizAttempt, QuizQuestion, QuizRegradeRequest


class _StrictSerializer(serializers.Serializer[dict[str, Any]]):
    """Reject unknown keys instead of silently dropping them."""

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


class QuizRegradeRequestSerializer(serializers.Serializer[Any]):
    """Staff-facing request document; decimals/dates serialize as strings."""

    id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    reason = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    student_label = serializers.CharField(read_only=True)
    question = serializers.DictField(read_only=True)
    attempt = serializers.DictField(read_only=True)
    previous_request_id = serializers.IntegerField(read_only=True, allow_null=True)
    resolved_by_email = serializers.CharField(read_only=True, allow_null=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)
    created_at = serializers.CharField(read_only=True)
    updated_at = serializers.CharField(read_only=True)


class QuizRegradeRequestEventSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    kind = serializers.CharField(read_only=True)
    payload = serializers.DictField(read_only=True)
    created_at = serializers.CharField(read_only=True)


class QuizRegradeRequestDetailSerializer(QuizRegradeRequestSerializer):
    target = serializers.DictField(read_only=True)
    events = QuizRegradeRequestEventSerializer(many=True, read_only=True)


class QuizRegradeRequestListView(APIView):
    """GET the quiz's regrade-request queue (course members)."""

    serializer_class = QuizRegradeRequestSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "status",
                str,
                OpenApiParameter.QUERY,
                required=False,
                description="Filter by request status.",
            )
        ],
        responses={200: QuizRegradeRequestSerializer(many=True)},
    )
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        status_filter = request.query_params.get("status") or None
        if status_filter is not None and status_filter not in QuizRegradeRequest.Status.values:
            raise exceptions.ValidationError({"status": "Unsupported status filter."})
        rows = regrade_services.regrade_request_list(quiz=quiz, status_filter=status_filter)
        return Response(QuizRegradeRequestSerializer(rows, many=True).data)


class QuizRegradeRequestDetailView(APIView):
    """GET one request with its event history and current grade (members)."""

    serializer_class = QuizRegradeRequestDetailSerializer

    @extend_schema(responses={200: QuizRegradeRequestDetailSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int, request_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        regrade_request = regrade_services.regrade_request_or_404(quiz=quiz, request_id=request_id)
        document = regrade_services.regrade_request_document(regrade_request, include_events=True)
        return Response(QuizRegradeRequestDetailSerializer(document).data)


class QuizRegradeRequestResolveSerializer(_StrictSerializer):
    """Resolution payload; grading fields apply only to ``adjusted``.

    ``expected_revision`` is the CAS token for the grade on the pinned
    attempt: the current ``revision`` when a grade exists, ``0`` when
    staff must create it. ``points`` absent preserves the current score
    so a comment-only adjustment cannot wipe it; explicit ``null``
    clears back to ``ungraded``. ``excluded`` absent preserves the
    current exclusion state. ``score`` is never accepted — the save
    path recomputes state.
    """

    outcome = serializers.ChoiceField(
        choices=[
            QuizRegradeRequest.Status.UPHELD,
            QuizRegradeRequest.Status.ADJUSTED,
            QuizRegradeRequest.Status.DENIED,
        ]
    )
    note = serializers.CharField()
    expected_revision = serializers.IntegerField(min_value=0, required=False)
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    comment = serializers.CharField(allow_blank=True, required=False, max_length=5000)
    excluded = serializers.BooleanField(required=False)


class QuizRegradeRequestResolveView(APIView):
    """POST the terminal resolution for one pending request."""

    serializer_class = QuizRegradeRequestResolveSerializer

    @extend_schema(
        request=QuizRegradeRequestResolveSerializer,
        responses={200: QuizRegradeRequestDetailSerializer},
    )
    def post(self, request: Request, course_id: str, quiz_id: int, request_id: int) -> Response:
        _course, quiz, membership = _quiz(request, course_id, quiz_id)
        regrade_request = regrade_services.regrade_request_or_404(quiz=quiz, request_id=request_id)
        serializer = QuizRegradeRequestResolveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        points = data.get("points")
        if points is not None:
            try:
                points = Decimal(str(points))
            except (InvalidOperation, ValueError):
                raise serializers.ValidationError({"points": "Must be a decimal."}) from None
        points_provided = "points" in data
        resolved = regrade_services.resolve_quiz_regrade_request(
            request=regrade_request,
            actor=cast(User, request.user),
            membership=membership,
            outcome=data["outcome"],
            note=data["note"],
            expected_revision=data.get("expected_revision"),
            points=points if points_provided else regrade_services._UNSET,
            comment=data.get("comment", regrade_services._UNSET),
            excluded=data.get("excluded", regrade_services._UNSET),
        )
        document = regrade_services.regrade_request_document(resolved, include_events=True)
        return Response(QuizRegradeRequestDetailSerializer(document).data)


# --- learner ---------------------------------------------------------------


class LearnerQuizRegradeRequestCreateSerializer(_StrictSerializer):
    """File a regrade request on one leaf question of the learner's quiz.

    ``reason`` is required and student-visible to staff; the request
    pins the learner's submitted attempt (ADR 0085).
    """

    question_id = serializers.IntegerField()
    reason = serializers.CharField()


class LearnerQuizRegradeRequestSerializer(serializers.Serializer[dict[str, Any]]):
    """Created request echo; status fields only — no staff internals."""

    id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    reason = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    created_at = serializers.CharField(read_only=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)


class LearnerQuizRegradeRequestCreateView(APIView):
    """POST a regrade request on the caller's own released quiz item.

    Same 404 scope as the learner attempt document — approved
    enrollment, published quiz, course-wide grade release — plus a
    submitted attempt, so unreleased or out-of-scope targets never
    reveal existence.
    """

    serializer_class = LearnerQuizRegradeRequestCreateSerializer

    @extend_schema(
        request=LearnerQuizRegradeRequestCreateSerializer,
        responses={201: LearnerQuizRegradeRequestSerializer},
    )
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        if grading.release_for(quiz) is None:
            raise exceptions.NotFound()
        attempt = QuizAttempt.objects.filter(quiz=quiz, enrollment_id=enrollment.id).first()
        if attempt is None:
            raise exceptions.NotFound()
        serializer = LearnerQuizRegradeRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        question = get_object_or_404(
            QuizQuestion, pk=data["question_id"], quiz=quiz, question_type__isnull=False
        )
        regrade_request = regrade_services.file_quiz_regrade_request(
            quiz=quiz,
            attempt=attempt,
            enrollment_id=cast(Enrollment, enrollment).id,
            user=cast(User, request.user),
            question=question,
            reason=data["reason"],
        )
        return Response(
            LearnerQuizRegradeRequestSerializer(
                {
                    "id": regrade_request.pk,
                    "status": regrade_request.status,
                    "reason": regrade_request.reason,
                    "resolution_note": regrade_request.resolution_note,
                    "created_at": regrade_request.created_at.isoformat(),
                    "resolved_at": (
                        regrade_request.resolved_at.isoformat()
                        if regrade_request.resolved_at
                        else None
                    ),
                }
            ).data,
            status=status.HTTP_201_CREATED,
        )
