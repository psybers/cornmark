"""Quiz API (P25-01).

Every endpoint requires course membership; non-members — including
approved learners, who hold no ``CourseMember`` row (ADR 0038/0045) —
get the same 404 as unrelated users. This domain deliberately grants
instructors *and* TAs configuration rights (the M5 broadening,
ADR 0076); exam setup/membership/export permissions are unchanged.
Learner-facing quiz surfaces arrive in Phase 27.

Mutations return the fresh document so the editor never reconciles a
partial response. ``expected_revision`` is a compare-and-swap guard:
a stale value returns 409 with the current ``revision``.
"""

from typing import Any, cast

from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment
from apps.penalties import services as penalties_services
from apps.quizzes import export as quiz_export
from apps.quizzes import services
from apps.quizzes.models import Quiz, QuizAttempt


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


def _quiz(request: Request, course_id: str, quiz_id: int) -> tuple[Course, Quiz, CourseMember]:
    course, membership = _course_and_member(request, course_id)
    quiz = get_object_or_404(
        Quiz.objects.select_related("assignment", "course"),
        pk=quiz_id,
        course=course,
    )
    return course, quiz, membership


# --- Serializers ---


class QuizExportDestinationSerializer(serializers.Serializer[dict[str, Any]]):
    provider = serializers.CharField(read_only=True)
    base_url = serializers.CharField(read_only=True)
    external_course_id = serializers.CharField(read_only=True, allow_null=True)
    external_assignment_id = serializers.CharField(read_only=True, allow_null=True)
    name = serializers.CharField(read_only=True)


class QuizExportStateSerializer(serializers.Serializer[dict[str, Any]]):
    released = serializers.BooleanField(read_only=True)
    results_revision = serializers.IntegerField(read_only=True)
    destination = QuizExportDestinationSerializer(read_only=True, allow_null=True)


class QuizSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    assignment_name = serializers.CharField(read_only=True)
    external_assignment_id = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    lms_linked = serializers.BooleanField(read_only=True)
    lms_open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    lms_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    description = serializers.CharField(read_only=True)
    time_limit_minutes = serializers.IntegerField(read_only=True, allow_null=True)
    paginate_by_group = serializers.BooleanField(read_only=True)
    shuffle_questions = serializers.BooleanField(read_only=True)
    regrade_request_window_days = serializers.IntegerField(allow_null=True, read_only=True)
    regrade_request_window_unlimited = serializers.BooleanField(read_only=True)
    allow_late_submissions = serializers.BooleanField(read_only=True)
    late_cutoff_at = serializers.DateTimeField(allow_null=True, read_only=True)
    late_penalty = serializers.JSONField(read_only=True)
    late_acceptance_deadline = serializers.DateTimeField(allow_null=True, read_only=True)
    state = serializers.ChoiceField(choices=Quiz.State.choices, read_only=True)
    revision = serializers.IntegerField(read_only=True)
    export = QuizExportStateSerializer(read_only=True)
    can_delete = serializers.BooleanField(read_only=True)


class QuizListItemSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    assignment_name = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    state = serializers.ChoiceField(choices=Quiz.State.choices, read_only=True)
    revision = serializers.IntegerField(read_only=True)
    submitted_count = serializers.IntegerField(read_only=True)
    enrolled_count = serializers.IntegerField(read_only=True)


class _QuizFieldsMixin(serializers.Serializer[dict[str, Any]]):
    """Shared profile-config input fields."""

    open_at = serializers.DateTimeField(allow_null=True, required=False)
    due_at = serializers.DateTimeField(allow_null=True, required=False)
    description = serializers.CharField(allow_blank=True, required=False)
    time_limit_minutes = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    paginate_by_group = serializers.BooleanField(required=False)
    shuffle_questions = serializers.BooleanField(required=False)
    regrade_request_window_days = serializers.IntegerField(
        min_value=0, allow_null=True, required=False
    )
    regrade_request_window_unlimited = serializers.BooleanField(required=False)
    allow_late_submissions = serializers.BooleanField(required=False)
    late_cutoff_at = serializers.DateTimeField(allow_null=True, required=False)
    late_penalty = serializers.JSONField(allow_null=True, required=False)
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class QuizCreateSerializer(_QuizFieldsMixin):
    assignment_id = serializers.IntegerField()


class QuizUpdateSerializer(_QuizFieldsMixin):
    points_possible = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)


class QuizDuplicateSerializer(serializers.Serializer[dict[str, Any]]):
    source_quiz_id = serializers.IntegerField(min_value=1)
    assignment_id = serializers.IntegerField(min_value=1)


class RevisionOnlySerializer(serializers.Serializer[dict[str, Any]]):
    expected_revision = serializers.IntegerField(min_value=0, required=False)


# --- Document builders ---


def _effective(quiz: Quiz) -> tuple[Any, Any]:
    return quiz.effective_window()


def quiz_document(quiz: Quiz) -> dict[str, Any]:
    """Full staff document: config, effective window, delete guard."""
    effective_open, effective_due = _effective(quiz)
    return {
        "id": quiz.id,
        "assignment_id": quiz.assignment_id,
        "assignment_name": quiz.assignment.name,
        "external_assignment_id": quiz.assignment.external_assignment_id,
        "points_possible": str(quiz.assignment.points_possible),
        "lms_linked": quiz.assignment.lms_linked,
        "lms_open_at": quiz.assignment.unlock_at,
        "lms_due_at": quiz.assignment.due_at,
        "open_at": quiz.open_at,
        "due_at": quiz.due_at,
        "effective_open_at": effective_open,
        "effective_due_at": effective_due,
        "description": quiz.description,
        "time_limit_minutes": quiz.time_limit_minutes,
        "paginate_by_group": quiz.paginate_by_group,
        "shuffle_questions": quiz.shuffle_questions,
        "regrade_request_window_days": quiz.regrade_request_window_days,
        "regrade_request_window_unlimited": quiz.regrade_request_window_unlimited,
        "allow_late_submissions": quiz.allow_late_submissions,
        "late_cutoff_at": quiz.late_cutoff_at,
        "late_penalty": quiz.late_penalty,
        "late_acceptance_deadline": penalties_services.acceptance_deadline(
            effective_due,
            allow_late=quiz.allow_late_submissions,
            cutoff=quiz.late_cutoff_at,
        ),
        "state": quiz.state,
        "revision": quiz.revision,
        "export": quiz_export.export_state(quiz),
        "can_delete": True,
    }


def _list_item(quiz: Quiz, submitted_count: int, enrolled_count: int) -> dict[str, Any]:
    effective_open, effective_due = _effective(quiz)
    return {
        "id": quiz.id,
        "assignment_id": quiz.assignment_id,
        "assignment_name": quiz.assignment.name,
        "points_possible": str(quiz.assignment.points_possible),
        "open_at": quiz.open_at,
        "due_at": quiz.due_at,
        "effective_open_at": effective_open,
        "effective_due_at": effective_due,
        "state": quiz.state,
        "revision": quiz.revision,
        "submitted_count": submitted_count,
        "enrolled_count": enrolled_count,
    }


# --- Views ---


class QuizListCreateView(APIView):
    """GET lists a course's quizzes; POST creates one (staff)."""

    serializer_class = QuizSerializer

    @extend_schema(responses={200: QuizListItemSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        quizzes = list(
            Quiz.objects.filter(course=course).select_related("assignment").order_by("id")
        )
        # Distinct active learners with a submitted attempt over the
        # course's active roster enrollments — in-progress autosaves are
        # work in progress, not submissions.
        submitted = {
            row["quiz_id"]: row["n"]
            for row in QuizAttempt.objects.filter(
                quiz__in=quizzes,
                state=QuizAttempt.State.SUBMITTED,
                enrollment__state=Enrollment.State.ACTIVE,
            )
            .values("quiz_id")
            .annotate(n=Count("enrollment", distinct=True))
        }
        enrolled_count = Enrollment.objects.filter(
            course=course, state=Enrollment.State.ACTIVE
        ).count()
        return Response([_list_item(q, submitted.get(q.id, 0), enrolled_count) for q in quizzes])

    @extend_schema(request=QuizCreateSerializer, responses={201: QuizSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        serializer = QuizCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        assignment = get_object_or_404(Assignment, pk=data["assignment_id"], course=course)
        quiz = services.create_quiz(
            course=course,
            assignment=assignment,
            open_at=data.get("open_at"),
            due_at=data.get("due_at"),
            description=data.get("description"),
            time_limit_minutes=data.get("time_limit_minutes"),
            paginate_by_group=bool(data.get("paginate_by_group")),
            shuffle_questions=bool(data.get("shuffle_questions")),
            regrade_request_window_days=data.get("regrade_request_window_days"),
            regrade_request_window_unlimited=bool(
                data.get("regrade_request_window_unlimited") or False
            ),
            allow_late_submissions=bool(data.get("allow_late_submissions") or False),
            late_cutoff_at=data.get("late_cutoff_at"),
            late_penalty=data.get("late_penalty"),
        )
        quiz = services.quiz_for(course, quiz.id)
        return Response(quiz_document(quiz), status=status.HTTP_201_CREATED)


class QuizDuplicateView(APIView):
    """POST clones another quiz's settings and question tree into this course.

    The requester must be course staff on the target side and an instructor
    in the source quiz's course. Only draft configuration is copied — never
    attempts, responses, grades, releases, or history.
    """

    serializer_class = QuizSerializer

    @extend_schema(request=QuizDuplicateSerializer, responses={201: QuizSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        serializer = QuizDuplicateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        source = get_object_or_404(
            Quiz.objects.select_related("course", "assignment"),
            pk=data["source_quiz_id"],
        )
        source_membership = course_services.membership_for(cast(User, request.user), source.course)
        if source_membership is None:
            raise Http404
        if source_membership.role != CourseMember.Role.INSTRUCTOR:
            raise exceptions.PermissionDenied(
                "Duplication sources require instructor membership in the source course."
            )
        assignment = get_object_or_404(Assignment, pk=data["assignment_id"], course=course)
        quiz = services.duplicate_quiz(
            source=source, course=course, assignment=assignment, actor=request.user
        )
        quiz = services.quiz_for(course, quiz.id)
        return Response(quiz_document(quiz), status=status.HTTP_201_CREATED)


class QuizDetailView(APIView):
    """GET/PATCH/DELETE one quiz (staff)."""

    serializer_class = QuizSerializer

    @extend_schema(responses={200: QuizSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        return Response(quiz_document(quiz))

    @extend_schema(request=QuizUpdateSerializer, responses={200: QuizSerializer})
    def patch(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        serializer = QuizUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_quiz(
            quiz=quiz,
            expected_revision=data.get("expected_revision"),
            open_at=data.get("open_at"),
            open_at_set="open_at" in data,
            due_at=data.get("due_at"),
            due_at_set="due_at" in data,
            description=data.get("description"),
            description_set="description" in data,
            time_limit_minutes=data.get("time_limit_minutes"),
            time_limit_minutes_set="time_limit_minutes" in data,
            paginate_by_group=data.get("paginate_by_group"),
            paginate_by_group_set="paginate_by_group" in data,
            shuffle_questions=data.get("shuffle_questions"),
            shuffle_questions_set="shuffle_questions" in data,
            regrade_request_window_days=data.get("regrade_request_window_days"),
            regrade_request_window_days_set="regrade_request_window_days" in data,
            regrade_request_window_unlimited=data.get("regrade_request_window_unlimited"),
            regrade_request_window_unlimited_set=("regrade_request_window_unlimited" in data),
            allow_late_submissions=data.get("allow_late_submissions"),
            allow_late_submissions_set=("allow_late_submissions" in data),
            late_cutoff_at=data.get("late_cutoff_at"),
            late_cutoff_at_set=("late_cutoff_at" in data),
            late_penalty=data.get("late_penalty"),
            late_penalty_set=("late_penalty" in data),
            points_possible=data.get("points_possible"),
            points_possible_set="points_possible" in data,
        )
        return Response(quiz_document(services.quiz_for(quiz.course, quiz.id)))

    @extend_schema(request=RevisionOnlySerializer, responses={204: None})
    def delete(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.delete_quiz(quiz=quiz, expected_revision=data.get("expected_revision"))
        return Response(status=status.HTTP_204_NO_CONTENT)
