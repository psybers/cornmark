"""Quiz attempt/response API (P27-01, PLAN.md Phase 27).

Learner routes (``learner/courses/<id>/quizzes/...``) resolve the
caller's roster-linked approved ``Enrollment`` — everyone else gets
404. Staff routes reuse the quiz membership check. Learner payloads
never contain expected answers, correctness flags, points, or scores
pre-release; after release on a submitted attempt they may carry the
configured auto-grading answer keys (ADR 0087). Staff attempt payloads
carry grades per Phase 28.
"""

from typing import Any, cast

from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course
from apps.lms.models import Enrollment
from apps.quizzes import attempts, grading
from apps.quizzes import extensions as quiz_extensions
from apps.quizzes.api import _quiz
from apps.quizzes.models import Quiz, QuizAttempt, QuizRelease, QuizResponse

_UPLOAD_FRAMING_ALLOWANCE = 64 * 1024

_UPLOAD_REQUEST = {
    "multipart/form-data": {
        "type": "object",
        "properties": {"file": {"type": "string", "format": "binary"}},
        "required": ["file"],
    }
}


class LearnerQuizSummarySerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    opens_at = serializers.DateTimeField(read_only=True, allow_null=True)
    due_at = serializers.DateTimeField(read_only=True, allow_null=True)
    allow_late_submissions = serializers.BooleanField(read_only=True)
    late_acceptance_deadline = serializers.DateTimeField(read_only=True, allow_null=True)
    attempt_state = serializers.CharField(read_only=True, allow_null=True)
    released = serializers.BooleanField(read_only=True)
    grade_released = serializers.BooleanField(read_only=True)
    time_zone = serializers.CharField(read_only=True, allow_null=True)


class LearnerQuizListSerializer(serializers.Serializer[dict[str, Any]]):
    quizzes = LearnerQuizSummarySerializer(many=True, read_only=True)


class QuizResponseSaveSerializer(serializers.Serializer[dict[str, Any]]):
    payload = serializers.DictField(required=True)
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class LearnerQuizRegradeRequestSummarySerializer(serializers.Serializer[dict[str, Any]]):
    """One regrade request on a question (ADR 0085); the attempt's
    ``regrade_requests`` map carries the full history per question."""

    id = serializers.IntegerField(read_only=True)
    reason = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    created_at = serializers.CharField(read_only=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)
    score_before = serializers.CharField(read_only=True, allow_null=True)
    score_after = serializers.CharField(read_only=True, allow_null=True)


class QuizLearnerAttemptSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    state = serializers.CharField(read_only=True)
    submitted_at = serializers.DateTimeField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    writable = serializers.BooleanField(read_only=True)
    student_writable = serializers.BooleanField(read_only=True)
    opens_at = serializers.DateTimeField(read_only=True, allow_null=True)
    due_at = serializers.DateTimeField(read_only=True, allow_null=True)
    started_at = serializers.DateTimeField(read_only=True, allow_null=True)
    auto_submit_at = serializers.DateTimeField(read_only=True, allow_null=True)
    extra_time_minutes = serializers.IntegerField(read_only=True)
    responses = serializers.DictField(read_only=True)
    released = serializers.BooleanField(read_only=True)
    grades = serializers.DictField(read_only=True)
    correct_answers = serializers.DictField(read_only=True)
    answer_feedback = serializers.DictField(read_only=True)
    grade_totals = serializers.DictField(read_only=True, allow_null=True)
    regrade_requests = serializers.DictField(
        child=serializers.ListField(child=LearnerQuizRegradeRequestSummarySerializer()),
        read_only=True,
    )
    regrade_requests_enabled = serializers.BooleanField(read_only=True)
    regrade_request_deadline = serializers.CharField(read_only=True, allow_null=True)
    time_zone = serializers.CharField(read_only=True, allow_null=True)


class QuizLearnerAttemptEnvelopeSerializer(serializers.Serializer[dict[str, Any]]):
    attempt = QuizLearnerAttemptSerializer(read_only=True, allow_null=True)


class QuizLearnerDetailSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    opens_at = serializers.DateTimeField(read_only=True, allow_null=True)
    due_at = serializers.DateTimeField(read_only=True, allow_null=True)
    allow_late_submissions = serializers.BooleanField(read_only=True)
    late_acceptance_deadline = serializers.DateTimeField(read_only=True, allow_null=True)
    time_limit_minutes = serializers.IntegerField(read_only=True, allow_null=True)
    extra_time_minutes = serializers.IntegerField(read_only=True)
    max_file_upload_bytes = serializers.IntegerField(read_only=True)
    paginate_by_group = serializers.BooleanField(read_only=True)
    grade_released = serializers.BooleanField(read_only=True)
    time_zone = serializers.CharField(read_only=True, allow_null=True)
    questions = serializers.ListField(child=serializers.DictField(), read_only=True)


class QuizStaffAttemptSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    state = serializers.CharField(read_only=True)
    submitted_at = serializers.DateTimeField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    enrollment_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    anon_id = serializers.CharField(read_only=True)
    extra_time_minutes = serializers.IntegerField(read_only=True)
    auto_submit_at = serializers.DateTimeField(read_only=True, allow_null=True)
    responses = serializers.ListField(read_only=True)
    grades = serializers.DictField(read_only=True)
    grade_totals = serializers.DictField(read_only=True)
    answer_feedback = serializers.DictField(read_only=True)


class QuizNonAttemptSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    anon_id = serializers.CharField(read_only=True)


class QuizStaffAttemptListSerializer(serializers.Serializer[dict[str, Any]]):
    attempts = QuizStaffAttemptSerializer(many=True, read_only=True)
    non_attempts = QuizNonAttemptSerializer(many=True, read_only=True)


# --- scope helpers ---------------------------------------------------------


def _learner_scope(request: Request, course_id: str, quiz_id: int) -> tuple[Course, Quiz, Any]:
    """Course + published quiz + caller's active learner enrollment (404 else)."""
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    quiz = get_object_or_404(
        Quiz.objects.select_related("course", "assignment"), pk=quiz_id, course=course
    )
    if quiz.state != Quiz.State.PUBLISHED:
        raise Http404
    enrollment = course_services.learner_enrollment_for_request(
        cast(User, request.user), course, request
    )
    if enrollment is None:
        raise Http404
    return course, quiz, enrollment


def _staff_quiz(request: Request, course_id: str, quiz_id: int) -> tuple[Course, Quiz, Any]:
    course, quiz, membership = _quiz(request, course_id, quiz_id)
    return course, quiz, membership


def _attempt_or_404(quiz: Quiz, enrollment_id: int) -> QuizAttempt:
    attempt = attempts.attempt_for(quiz, enrollment_id)
    if attempt is None:
        raise Http404
    return attempt


def _reject_oversized_upload_request(request: Request) -> None:
    length = request.META.get("CONTENT_LENGTH")
    try:
        total = int(length) if length else None
    except ValueError:
        total = None
    if total is None or total < 0:
        raise serializers.ValidationError(
            {"file": "A valid Content-Length header is required for uploads."}
        )
    if total > attempts.MAX_FILE_UPLOAD_BYTES + _UPLOAD_FRAMING_ALLOWANCE:
        raise serializers.ValidationError(
            {
                "file": (
                    "Upload exceeds the "
                    f"{attempts.file_size_limit_label(attempts.MAX_FILE_UPLOAD_BYTES)} limit. "
                    "Choose a smaller file or compress it."
                )
            }
        )


def _safe_download_filename(name: str | None) -> str:
    """Basename safe for a quoted Content-Disposition value."""
    base = (name or "answer").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(c for c in base if c not in '"\r\n\\') or "_"
    return (cleaned or "answer")[:200]


def _file_response(response: QuizResponse, data: bytes) -> HttpResponse:
    http_response = HttpResponse(
        data, content_type=response.file_content_type or "application/octet-stream"
    )
    http_response["Content-Disposition"] = (
        f'attachment; filename="{_safe_download_filename(response.file_filename)}"'
    )
    http_response["Cache-Control"] = "private, no-store"
    http_response["X-Content-Type-Options"] = "nosniff"
    return http_response


def _read_upload_bounded(upload: Any) -> bytes:
    limit = attempts.MAX_FILE_UPLOAD_BYTES
    message = (
        f"File exceeds the {attempts.file_size_limit_label(limit)} limit. "
        "Choose a smaller file or compress it."
    )
    size = getattr(upload, "size", None)
    if size is not None and size > limit:
        raise serializers.ValidationError({"file": message})
    data: bytes = upload.read(limit + 1)
    if len(data) > limit:
        raise serializers.ValidationError({"file": message})
    return data


# --- learner views ---------------------------------------------------------


class LearnerQuizListView(APIView):
    """GET published quizzes visible to the learner (window-aware)."""

    @extend_schema(responses={200: LearnerQuizListSerializer})
    def get(self, request: Request, course_id: str) -> Response:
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
        quizzes = list(
            Quiz.objects.filter(course=course, state=Quiz.State.PUBLISHED).select_related(
                "assignment"
            )
        )
        released_ids = set(
            QuizRelease.objects.filter(quiz__in=quizzes).values_list("quiz_id", flat=True)
        )
        # ADR 0114: one batch query resolves each learner's due extension.
        ext_by_quiz = quiz_extensions.extensions_by_quiz(quizzes, enrollment)
        rows = []
        for quiz in quizzes:
            open_at, _base_due = quiz.effective_window()
            due_at = quiz_extensions.effective_due_for_extension(quiz, ext_by_quiz.get(quiz.id))
            attempt = attempts.attempt_for(quiz, enrollment.id)
            rows.append(
                {
                    "id": quiz.id,
                    "title": quiz.assignment.name,
                    "description": quiz.description,
                    "state": quiz.state,
                    "points_possible": str(quiz.assignment.points_possible),
                    "opens_at": open_at,
                    "due_at": due_at,
                    "allow_late_submissions": quiz.allow_late_submissions,
                    "late_acceptance_deadline": attempts._acceptance_deadline(quiz, due_at),
                    "attempt_state": attempt.state if attempt else None,
                    # Mirrors learner_attempt_document: scores are visible
                    # only for a submitted attempt after grade release.
                    "released": (
                        quiz.id in released_ids
                        and attempt is not None
                        and attempt.state == QuizAttempt.State.SUBMITTED
                    ),
                    "grade_released": quiz.id in released_ids,
                    "time_zone": course.lms_time_zone,
                }
            )
        return Response({"quizzes": rows})


def _learner_shuffle_seed(request: Request, enrollment: Any) -> str:
    """Stable question-order seed matching the observed student's own view.

    Normal learner access is keyed by the login user. Delegated observer
    access must reuse the backing student account's seed when one exists;
    roster-only learners have no login ordering to reproduce, so their
    enrollment provides a stable fallback.
    """
    if request.query_params.get("observed_enrollment") in (None, ""):
        return f"user:{cast(User, request.user).id}"
    join = enrollment.join_requests.filter(status="approved").select_related("registration").first()
    if join is not None:
        return f"user:{join.registration.user_id}"
    return f"enrollment:{enrollment.pk}"


def _learner_detail_document(
    quiz: Quiz, *, shuffle_seed: str | None = None, enrollment_id: int | None = None
) -> dict[str, Any]:
    open_at, _base_due = quiz.effective_window()
    # Staff preview passes no enrollment and sees the base window; the
    # learner view resolves their scope extension (ADR 0114).
    due_at = (
        quiz_extensions.effective_due_at(quiz, enrollment_id)
        if enrollment_id is not None
        else _base_due
    )
    return {
        "id": quiz.id,
        "title": quiz.assignment.name,
        "description": quiz.description,
        "state": quiz.state,
        "points_possible": str(quiz.assignment.points_possible),
        "opens_at": open_at,
        "due_at": due_at,
        "allow_late_submissions": quiz.allow_late_submissions,
        "late_acceptance_deadline": attempts._acceptance_deadline(quiz, due_at),
        "time_limit_minutes": quiz.time_limit_minutes,
        "max_file_upload_bytes": attempts.MAX_FILE_UPLOAD_BYTES,
        # The learner's current extension-granted extra minutes, exposed
        # pre-start so a timed accommodation is confirmable before the
        # single attempt commits (staff preview passes no enrollment).
        "extra_time_minutes": (
            quiz_extensions.extra_time_for_extension(
                quiz_extensions.extension_for(quiz, enrollment_id)
            )
            if enrollment_id is not None
            else 0
        ),
        "paginate_by_group": quiz.paginate_by_group,
        "grade_released": grading.release_for(quiz) is not None,
        "time_zone": quiz.course.lms_time_zone,
        "questions": attempts.learner_questions_document(quiz, shuffle_seed=shuffle_seed),
    }


class LearnerQuizDetailView(APIView):
    """GET learner-safe quiz detail + question tree (no answers/keys)."""

    @extend_schema(responses={200: QuizLearnerDetailSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        return Response(
            _learner_detail_document(
                quiz,
                shuffle_seed=_learner_shuffle_seed(request, enrollment),
                enrollment_id=enrollment.id,
            )
        )


class LearnerAttemptView(APIView):
    """GET the caller's attempt (or null); POST starts one."""

    @extend_schema(responses={200: QuizLearnerAttemptEnvelopeSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        attempt = attempts.attempt_for(quiz, enrollment.id)
        observer_mode = request.query_params.get("observed_enrollment") not in (None, "")
        if attempt is not None and not observer_mode:
            # Opening a re-opened attempt starts its extension clock.
            attempt = attempts.mark_attempt_resumed(attempt=attempt)
            # Lazy auto-submit: a returning learner past the time limit
            # sees the closed attempt even before the beat sweep runs.
            attempt = attempts.expire_attempt_if_due(quiz=quiz, attempt=attempt)
        document = attempts.learner_attempt_document(quiz, attempt)
        if observer_mode and document["attempt"] is not None:
            # Delegated access is strictly read-only even when the underlying
            # student attempt is still writable (ADR 0137).
            document["attempt"]["writable"] = False
        return Response(document)

    @extend_schema(request=None, responses={200: QuizLearnerAttemptEnvelopeSerializer})
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        attempt, _created = attempts.get_or_create_attempt(quiz=quiz, enrollment_id=enrollment.id)
        attempt = attempts.mark_attempt_resumed(attempt=attempt)
        attempt = attempts.expire_attempt_if_due(quiz=quiz, attempt=attempt)
        return Response(attempts.learner_attempt_document(quiz, attempt))


class LearnerAttemptSubmitView(APIView):
    """POST finalizes the caller's attempt."""

    @extend_schema(request=None, responses={200: QuizLearnerAttemptEnvelopeSerializer})
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        attempt = _attempt_or_404(quiz, enrollment.id)
        was_in_progress = attempt.state == QuizAttempt.State.IN_PROGRESS
        attempt = attempts.expire_attempt_if_due(quiz=quiz, attempt=attempt)
        if attempt.state == QuizAttempt.State.IN_PROGRESS or not was_in_progress:
            # Still open → finalize; already submitted → the service's
            # 409 is preserved. (A deadline auto-close returns below.)
            attempts.submit_attempt(quiz=quiz, attempt=attempt)
        attempt.refresh_from_db()
        return Response(attempts.learner_attempt_document(quiz, attempt))


class LearnerResponseView(APIView):
    """PUT autosaves one leaf response (JSON payload + CAS revision)."""

    @extend_schema(
        request=QuizResponseSaveSerializer, responses={200: QuizLearnerAttemptEnvelopeSerializer}
    )
    def put(self, request: Request, course_id: str, quiz_id: int, question_id: int) -> Response:
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        attempt = _attempt_or_404(quiz, enrollment.id)
        serializer = QuizResponseSaveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        attempts.save_response(
            quiz=quiz,
            attempt=attempt,
            question_id=question_id,
            payload=data["payload"],
            expected_revision=data.get("expected_revision"),
        )
        attempt.refresh_from_db()
        return Response(attempts.learner_attempt_document(quiz, attempt))


class LearnerResponseFileView(APIView):
    """POST uploads a file-upload answer; DELETE clears it."""

    @extend_schema(
        request={"multipart/form-data": _UPLOAD_REQUEST["multipart/form-data"]},
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request: Request, course_id: str, quiz_id: int, question_id: int) -> Response:
        _reject_oversized_upload_request(request)
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        attempt = _attempt_or_404(quiz, enrollment.id)
        upload = request.FILES.get("file")
        if upload is None:
            raise serializers.ValidationError({"file": "A file is required."})
        response = attempts.save_response_file(
            quiz=quiz,
            attempt=attempt,
            question_id=question_id,
            data=_read_upload_bounded(upload),
            filename=getattr(upload, "name", "") or "",
            content_type=getattr(upload, "content_type", "") or "",
        )
        return Response(
            {
                "question_id": response.question_id,
                "revision": response.revision,
                "has_file": True,
                "file_filename": response.file_filename,
            }
        )

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def delete(self, request: Request, course_id: str, quiz_id: int, question_id: int) -> Response:
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        attempt = _attempt_or_404(quiz, enrollment.id)
        response = attempts.clear_response_file(quiz=quiz, attempt=attempt, question_id=question_id)
        return Response(
            {
                "question_id": response.question_id,
                "revision": response.revision,
                "has_file": False,
                "file_filename": None,
            }
        )


class LearnerResponseFileDownloadView(APIView):
    """GET streams the caller's own file answer (private bytes)."""

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request: Request, course_id: str, quiz_id: int, question_id: int) -> HttpResponse:
        _course, quiz, enrollment = _learner_scope(request, course_id, quiz_id)
        attempt = _attempt_or_404(quiz, enrollment.id)
        response, data = attempts.answer_file_for(attempt, question_id)
        return _file_response(response, data)


# --- staff views -----------------------------------------------------------


class QuizPreviewView(APIView):
    """GET the learner-safe quiz document for staff preview (read-only)."""

    @extend_schema(
        description=(
            "Returns the same learner-safe detail/questions document used by "
            "students, including for draft quizzes. It never creates an "
            "attempt or exposes per-question answer keys/points."
        ),
        responses={200: QuizLearnerDetailSerializer},
    )
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _staff_quiz(request, course_id, quiz_id)
        return Response(_learner_detail_document(quiz))


class StaffAttemptListView(APIView):
    """GET all attempts for a quiz (staff; no scores pre-release)."""

    @extend_schema(responses={200: QuizStaffAttemptListSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _staff_quiz(request, course_id, quiz_id)
        attempts_qs = (
            QuizAttempt.objects.filter(quiz=quiz)
            .select_related("enrollment__student", "enrollment__course", "quiz__assignment")
            .prefetch_related("responses__question", "grades__question")
        )
        feedback_questions = grading.leaf_questions(quiz)
        attempt_rows = list(attempts_qs)
        extension_map = quiz_extensions.extensions_by_enrollment_ids(
            quiz, [attempt.enrollment_id for attempt in attempt_rows]
        )
        attempted_enrollment_ids = {attempt.enrollment_id for attempt in attempt_rows}
        non_attempts = list(
            Enrollment.objects.filter(
                course=quiz.course,
                state=Enrollment.State.ACTIVE,
            )
            .exclude(pk__in=attempted_enrollment_ids)
            .select_related("student", "course")
        )
        non_attempts.sort(key=lambda e: (e.display_name.casefold(), e.pk))
        return Response(
            {
                "attempts": [
                    attempts.staff_attempt_document(
                        a,
                        feedback_questions=feedback_questions,
                        extension_map=extension_map,
                    )
                    for a in attempt_rows
                ],
                "non_attempts": [
                    {
                        "enrollment_id": enrollment.pk,
                        "student_name": enrollment.display_name,
                        "anon_id": enrollment.anon_id or "",
                    }
                    for enrollment in non_attempts
                ],
            }
        )


class StaffAttemptFileView(APIView):
    """GET streams one learner's file answer for staff review."""

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(
        self,
        request: Request,
        course_id: str,
        quiz_id: int,
        attempt_id: int,
        question_id: int,
    ) -> HttpResponse:
        _course, quiz, _membership = _staff_quiz(request, course_id, quiz_id)
        attempt = get_object_or_404(QuizAttempt, pk=attempt_id, quiz=quiz)
        response, data = attempts.answer_file_for(attempt, question_id)
        return _file_response(response, data)
