"""Quiz question-tree API (Phase 26, PLAN.md §3 "Quizzes").

Staff-only (course membership — instructors and TAs per the M5
broadening, same as the quiz profile endpoints). Every mutation takes
``expected_revision`` against ``Quiz.revision`` for compare-and-swap
conflict detection; the quiz row lock serializes tree edits. Question
lists are returned as a flat depth-first document (same convention as
the exam outline API) so the editor always sees the post-mutation
tree plus the bumped revision.

Serializer names are quiz-prefixed: drf-spectacular dedupes schema
components by class name, and the exam outline API already owns the
unprefixed ``Question*Serializer`` names.
"""

from typing import Any, cast

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.quizzes import services
from apps.quizzes.api import QuizSerializer, RevisionOnlySerializer, _quiz, quiz_document
from apps.quizzes.models import Quiz, QuizQuestion


class QuizQuestionOptionOutSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    public_id = serializers.UUIDField(read_only=True)
    position = serializers.IntegerField(read_only=True)
    text = serializers.CharField(read_only=True)
    is_correct = serializers.BooleanField(read_only=True)


class QuizQuestionMatchItemOutSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    position = serializers.IntegerField(read_only=True)
    left = serializers.CharField(read_only=True)
    right = serializers.CharField(read_only=True)


class QuizQuestionNodeSerializer(serializers.Serializer[dict[str, Any]]):
    """Flat tree node in depth-first order; points are decimal strings."""

    id = serializers.IntegerField(read_only=True)
    parent_id = serializers.IntegerField(allow_null=True, read_only=True)
    position = serializers.IntegerField(read_only=True)
    depth = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    body = serializers.CharField(read_only=True)
    kind = serializers.ChoiceField(choices=("leaf", "group"), read_only=True)
    question_type = serializers.ChoiceField(
        choices=QuizQuestion.Type.choices, allow_null=True, read_only=True
    )
    selection_mode = serializers.ChoiceField(
        choices=QuizQuestion.SelectionMode.choices, allow_null=True, read_only=True
    )
    randomize_options = serializers.BooleanField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    expected = serializers.JSONField(allow_null=True, read_only=True)
    allowed_file_types = serializers.ListField(
        child=serializers.CharField(), allow_null=True, read_only=True
    )
    options = QuizQuestionOptionOutSerializer(many=True, read_only=True)
    match_items = QuizQuestionMatchItemOutSerializer(many=True, read_only=True)


class QuestionsDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    questions = QuizQuestionNodeSerializer(many=True, read_only=True)
    revision = serializers.IntegerField(read_only=True)


class QuizQuestionOptionInSerializer(serializers.Serializer[dict[str, Any]]):
    text = serializers.CharField()
    is_correct = serializers.BooleanField(required=False, default=False)


class QuizQuestionMatchItemInSerializer(serializers.Serializer[dict[str, Any]]):
    left = serializers.CharField()
    right = serializers.CharField()


class _QuizQuestionFieldsMixin(serializers.Serializer[dict[str, Any]]):
    """Shared question-node input fields (service layer re-validates)."""

    title = serializers.CharField(max_length=200, required=False)
    body = serializers.CharField(allow_blank=True, required=False)
    parent_id = serializers.IntegerField(allow_null=True, required=False)
    position = serializers.IntegerField(min_value=0, required=False)
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    question_type = serializers.ChoiceField(
        choices=QuizQuestion.Type.choices, required=False, allow_null=True
    )
    selection_mode = serializers.ChoiceField(
        choices=QuizQuestion.SelectionMode.choices, required=False, allow_null=True
    )
    randomize_options = serializers.BooleanField(required=False, allow_null=True)
    expected = serializers.JSONField(required=False, allow_null=True)
    allowed_file_types = serializers.ListField(
        child=serializers.CharField(), required=False, allow_null=True
    )
    options = serializers.ListField(
        child=QuizQuestionOptionInSerializer(),
        required=False,
        allow_empty=True,
    )
    match_items = serializers.ListField(
        child=QuizQuestionMatchItemInSerializer(),
        required=False,
        allow_empty=True,
    )
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class QuizQuestionCreateSerializer(_QuizQuestionFieldsMixin):
    title = serializers.CharField(max_length=200)


class QuizQuestionUpdateSerializer(_QuizQuestionFieldsMixin):
    pass


def _questions_response(quiz: Quiz, status_code: int = status.HTTP_200_OK) -> Response:
    quiz.refresh_from_db(fields=["revision"])
    return Response(
        {"questions": services.questions_document(quiz), "revision": quiz.revision},
        status=status_code,
    )


class QuizQuestionsView(APIView):
    """GET the question tree; POST creates a node (staff)."""

    serializer_class = QuestionsDocumentSerializer

    @extend_schema(responses={200: QuestionsDocumentSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        return _questions_response(quiz)

    @extend_schema(
        request=QuizQuestionCreateSerializer, responses={201: QuestionsDocumentSerializer}
    )
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        serializer = QuizQuestionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.create_question(
            quiz=quiz,
            expected_revision=data.get("expected_revision"),
            title=data.get("title"),
            body=data.get("body"),
            parent_id=data.get("parent_id"),
            position=data.get("position"),
            points=data.get("points"),
            question_type=data.get("question_type"),
            selection_mode=data.get("selection_mode"),
            randomize_options=data.get("randomize_options"),
            expected=data.get("expected"),
            options=data.get("options") or None,
            match_items=data.get("match_items") or None,
            allowed_file_types=data.get("allowed_file_types"),
        )
        return _questions_response(quiz, status.HTTP_201_CREATED)


class QuizQuestionDetailView(APIView):
    """PATCH/DELETE one question node (staff)."""

    @extend_schema(
        request=QuizQuestionUpdateSerializer, responses={200: QuestionsDocumentSerializer}
    )
    def patch(
        self, request: Request, course_id: str, quiz_id: int, quiz_question_id: int
    ) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        question = get_object_or_404(QuizQuestion, pk=quiz_question_id, quiz=quiz)
        serializer = QuizQuestionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_question(
            quiz=quiz,
            question=question,
            expected_revision=data.get("expected_revision"),
            title=data.get("title"),
            title_set="title" in data,
            body=data.get("body"),
            body_set="body" in data,
            parent_id=data.get("parent_id"),
            parent_set="parent_id" in data,
            position=data.get("position"),
            position_set="position" in data,
            points=data.get("points"),
            points_set="points" in data,
            question_type=data.get("question_type"),
            question_type_set="question_type" in data,
            selection_mode=data.get("selection_mode"),
            selection_mode_set="selection_mode" in data,
            randomize_options=data.get("randomize_options"),
            randomize_options_set="randomize_options" in data,
            expected=data.get("expected"),
            expected_set="expected" in data,
            options=data.get("options"),
            options_set="options" in data,
            match_items=data.get("match_items"),
            match_items_set="match_items" in data,
            allowed_file_types=data.get("allowed_file_types"),
            allowed_file_types_set="allowed_file_types" in data,
        )
        return _questions_response(quiz)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="expected_revision",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Compare-and-swap revision guard; 409 on mismatch.",
            ),
            OpenApiParameter(
                name="confirm_subtree",
                type=bool,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Set true to confirm deleting the node's whole "
                    "subtree; required when the node has descendants."
                ),
            ),
        ],
        responses={200: QuestionsDocumentSerializer},
    )
    def delete(
        self, request: Request, course_id: str, quiz_id: int, quiz_question_id: int
    ) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        question = get_object_or_404(QuizQuestion, pk=quiz_question_id, quiz=quiz)
        raw_revision = request.query_params.get("expected_revision")
        try:
            expected_revision = int(raw_revision) if raw_revision not in (None, "") else None
        except ValueError:
            raise serializers.ValidationError(
                {"expected_revision": "Must be an integer."}
            ) from None
        confirm = request.query_params.get("confirm_subtree") in ("true", "1")
        services.delete_question(
            quiz=quiz,
            question=question,
            expected_revision=expected_revision,
            confirm_subtree=confirm,
        )
        return _questions_response(quiz)


class QuizPublishView(APIView):
    """POST publishes the quiz after whole-tree validation (staff)."""

    @extend_schema(request=RevisionOnlySerializer, responses={200: QuizSerializer})
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        quiz = services.publish_quiz(quiz=quiz, expected_revision=data.get("expected_revision"))
        return Response(quiz_document(services.quiz_for(quiz.course, quiz.id)))


class QuizUnpublishView(APIView):
    """POST returns a published quiz to draft (staff)."""

    @extend_schema(request=RevisionOnlySerializer, responses={200: QuizSerializer})
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        quiz = services.unpublish_quiz(quiz=quiz, expected_revision=data.get("expected_revision"))
        return Response(quiz_document(services.quiz_for(quiz.course, quiz.id)))
