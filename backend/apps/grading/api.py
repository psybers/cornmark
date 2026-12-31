"""Grading API (P06-01/P06-02).

``POST .../grading/score-preview/`` computes the authoritative score for
a candidate input set without persisting anything. ``POST/PATCH
.../grading/results/`` are the transactional save path: one current
result per (submission version, question), expected-revision
compare-and-swap, atomic input/score/audit writes, and graded-on-save
results. Scores are always recomputed server-side; clients
cannot submit one. Any course member may grade; non-members get 404.
"""

from typing import Any, cast

from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.openapi import AutoSchema
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses import permissions as course_permissions
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import GradingResult
from apps.lms.models import Assignment, Submission, SubmissionFile, SubmissionVersion
from config.api_schema import ErrorEnvelopeSerializer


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


class _StrictSerializer(serializers.Serializer[dict[str, Any]]):
    """Reject unknown keys instead of silently dropping them (PLAN.md §3)."""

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


class ScorePreviewRequestSerializer(_StrictSerializer):
    """Candidate grading inputs; ``score`` and other unknown keys are rejected."""

    question_id = serializers.IntegerField()
    selected_item_ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    manual_score = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    adjustment = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)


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


# --- Transactional result saves (P06-02) ------------------------------------


class GradingResultCreateSerializer(_StrictSerializer):
    """First save for a (version, question); ``score`` is never accepted."""

    expected_revision = serializers.IntegerField(min_value=0)
    submission_version_id = serializers.IntegerField()
    question_id = serializers.IntegerField()
    selected_item_ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    manual_score = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    adjustment = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)
    comment = serializers.CharField(allow_blank=True, required=False)


class GradingResultUpdateSerializer(_StrictSerializer):
    """Partial update under expected-revision CAS; ``score`` rejected."""

    expected_revision = serializers.IntegerField(min_value=1)
    selected_item_ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    manual_score = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    adjustment = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)
    comment = serializers.CharField(allow_blank=True, required=False)


class GradingResultSerializer(serializers.Serializer[dict[str, Any]]):
    """Current result document; decimals serialize as strings."""

    id = serializers.IntegerField(read_only=True)
    submission_version_id = serializers.IntegerField(read_only=True)
    question_id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    score = serializers.CharField(read_only=True)
    max_points = serializers.CharField(allow_null=True, read_only=True)
    selected_item_ids = serializers.ListField(child=serializers.IntegerField(), read_only=True)
    manual_score = serializers.CharField(allow_null=True, read_only=True)
    adjustment = serializers.CharField(read_only=True)
    comment = serializers.CharField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    first_grader_email = serializers.CharField(allow_null=True, read_only=True)
    last_grader_email = serializers.CharField(allow_null=True, read_only=True)
    graded_at = serializers.DateTimeField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class GradingResultConflictSerializer(serializers.Serializer[dict[str, Any]]):
    """409 envelope; ``result`` carries the current authorized result.

    PLAN.md requires stale grading writes to return the current
    authorized result/revision so clients can compare or reapply edits.
    ``result`` is absent on conflicts unrelated to an existing result
    (e.g. unpublished outline).
    """

    code = serializers.CharField(read_only=True)
    detail = serializers.CharField(read_only=True)
    request_id = serializers.CharField(read_only=True)
    # No read_only here: drf-spectacular force-requires readOnly response
    # properties, which would wrongly make ``result`` mandatory. This
    # serializer is response-only, so required=False alone suffices.
    result = GradingResultSerializer(required=False)


def _result_response(result: GradingResult) -> Response:
    return Response(GradingResultSerializer(services.result_document(result)).data)


class GradingResultCreateView(APIView):
    """POST the first saved result for a version/question (members grade)."""

    serializer_class = GradingResultCreateSerializer

    @extend_schema(
        request=GradingResultCreateSerializer,
        responses={201: GradingResultSerializer, 409: GradingResultConflictSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        serializer = GradingResultCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        version = get_object_or_404(
            SubmissionVersion.objects.select_related("submission"),
            pk=data["submission_version_id"],
            submission__assignment=assignment,
        )
        question = get_object_or_404(Question, pk=data["question_id"], assignment=assignment)
        result = services.create_result(
            version=version,
            question=question,
            actor=cast(User, request.user),
            expected_revision=data["expected_revision"],
            selected_item_ids=data.get("selected_item_ids") or [],
            manual_score=data.get("manual_score"),
            adjustment=data.get("adjustment"),
            comment=data.get("comment", ""),
        )
        return Response(
            GradingResultSerializer(services.result_document(result)).data,
            status=status.HTTP_201_CREATED,
        )


class _ResultUpdateAutoSchema(AutoSchema):
    """Keep ``expected_revision`` required in the PATCH contract.

    drf-spectacular forces ``partial=True`` on PATCH request serializers,
    which makes every field optional and the request body non-required.
    This endpoint's PATCH is partial except for the CAS token, so the
    request schema is resolved as if the method were PUT.
    """

    def _get_request_for_media_type(self, serializer: Any, direction: str = "request") -> Any:
        if direction == "request" and self.method == "PATCH":
            self.method = "PUT"
            try:
                return super()._get_request_for_media_type(  # type: ignore[no-untyped-call]
                    serializer, direction
                )
            finally:
                self.method = "PATCH"
        return super()._get_request_for_media_type(  # type: ignore[no-untyped-call]
            serializer, direction
        )


class GradingResultDetailView(APIView):
    """PATCH one result under expected-revision CAS (members grade)."""

    serializer_class = GradingResultUpdateSerializer
    schema = _ResultUpdateAutoSchema()

    @extend_schema(
        request=GradingResultUpdateSerializer,
        responses={200: GradingResultSerializer, 409: GradingResultConflictSerializer},
    )
    def patch(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        result_id: int,
    ) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        result = get_object_or_404(
            GradingResult.objects.select_related("version__submission", "question"),
            pk=result_id,
            question__assignment=assignment,
        )
        serializer = GradingResultUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        updated = services.update_result(
            result=result,
            actor=cast(User, request.user),
            expected_revision=data["expected_revision"],
            selected_item_ids=data.get("selected_item_ids", services._UNSET),
            manual_score=data.get("manual_score", services._UNSET),
            adjustment=data.get("adjustment", services._UNSET),
            comment=data.get("comment", services._UNSET),
        )
        return _result_response(updated)


class ResultHistoryEntrySerializer(serializers.Serializer[Any]):
    """One append-only audit entry for a grading result (P08-03)."""

    id = serializers.IntegerField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    actor_email = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.CharField(read_only=True)
    before = serializers.DictField(allow_null=True, read_only=True)
    after = serializers.DictField(allow_null=True, read_only=True)


class GradingResultHistoryView(APIView):
    """GET the append-only save history for one result (members read)."""

    serializer_class = ResultHistoryEntrySerializer

    @extend_schema(responses={200: ResultHistoryEntrySerializer(many=True)})
    def get(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        result_id: int,
    ) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        result = get_object_or_404(
            GradingResult.objects.select_related("version__submission", "question"),
            pk=result_id,
            question__assignment=assignment,
        )
        entries = services.result_history(result)
        return Response(ResultHistoryEntrySerializer(entries, many=True).data)


# --- Eligibility, acknowledgment, exclusion, progress (P06-03) ---------------


class SubmissionExclusionSerializer(_StrictSerializer):
    """Exclude a submission; a recorded reason is required."""

    reason = serializers.CharField(max_length=500)


class SubmissionExclusionResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Submission state document after an exclusion mutation."""

    id = serializers.IntegerField(read_only=True)
    state = serializers.CharField(read_only=True)
    pending_replacement = serializers.BooleanField(read_only=True)
    excluded_reason = serializers.CharField(read_only=True)
    import_error = serializers.CharField(allow_null=True, read_only=True)


class GradingProgressQuestionSerializer(serializers.Serializer[dict[str, Any]]):
    """Per-leaf breakdown incl. first/last grader metadata (issue #38)."""

    question_id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    draft = serializers.IntegerField(read_only=True)
    graded = serializers.IntegerField(read_only=True)
    applicable = serializers.IntegerField(read_only=True)
    first_grader_emails = serializers.ListField(child=serializers.CharField(), read_only=True)
    last_grader_emails = serializers.ListField(child=serializers.CharField(), read_only=True)


class GradingProgressSerializer(serializers.Serializer[dict[str, Any]]):
    """Aggregate progress; ``percent_graded`` is null on an empty set."""

    refreshed_at = serializers.DateTimeField(read_only=True)
    leaf_question_count = serializers.IntegerField(read_only=True)
    eligible_version_count = serializers.IntegerField(read_only=True)
    total_cells = serializers.IntegerField(read_only=True)
    draft_count = serializers.IntegerField(read_only=True)
    graded_count = serializers.IntegerField(read_only=True)
    ungraded_count = serializers.IntegerField(read_only=True)
    percent_graded = serializers.CharField(allow_null=True, read_only=True)
    per_question = GradingProgressQuestionSerializer(many=True, read_only=True)
    submissions = serializers.DictField(read_only=True)


def _instructor_only(membership: CourseMember) -> None:
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied(
            "Only course instructors can manage submission eligibility."
        )


def _submission_or_404(assignment: Assignment, submission_id: int) -> Any:
    return get_object_or_404(Submission, pk=submission_id, assignment=assignment)


class GradingProgressView(APIView):
    """GET aggregate grading progress for the assignment (members read)."""

    serializer_class = GradingProgressSerializer

    @extend_schema(responses={200: GradingProgressSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        return Response(
            GradingProgressSerializer(services.grading_progress(assignment=assignment)).data
        )


class QueueVersionSerializer(serializers.Serializer[dict[str, Any]]):
    """One gradable version in the submission-navigation queue (P07-04)."""

    version_id = serializers.IntegerField(read_only=True)
    submission_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    attempt = serializers.IntegerField(read_only=True)
    graded_question_ids = serializers.ListField(child=serializers.IntegerField(), read_only=True)
    applicable_question_ids = serializers.ListField(
        child=serializers.IntegerField(), read_only=True, allow_null=True
    )


class GradingQueueSerializer(serializers.Serializer[dict[str, Any]]):
    versions = QueueVersionSerializer(many=True, read_only=True)


class GradingQueueView(APIView):
    """GET ordered gradable versions + per-leaf graded ids (members read)."""

    serializer_class = GradingQueueSerializer

    @extend_schema(responses={200: GradingQueueSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        return Response(GradingQueueSerializer(services.grading_queue(assignment=assignment)).data)


# --- Submission/question status matrix + advisory navigation (P08-01) ------


class MatrixQuestionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)


class MatrixRowSerializer(serializers.Serializer[dict[str, Any]]):
    """One submission row with status cells and graded-cell decimal scores."""

    submission_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    student_name_is_person = serializers.BooleanField(read_only=True)
    state = serializers.CharField(read_only=True)
    attempt = serializers.IntegerField(allow_null=True, read_only=True)
    version_id = serializers.IntegerField(allow_null=True, read_only=True)
    gradable = serializers.BooleanField(read_only=True)
    ungradable_reason = serializers.CharField(allow_null=True, read_only=True)
    import_error = serializers.CharField(allow_null=True, read_only=True)
    pending_replacement = serializers.BooleanField(read_only=True)
    excluded_reason = serializers.CharField(read_only=True)
    excluded_by_email = serializers.CharField(allow_null=True, read_only=True)
    excluded_at = serializers.DateTimeField(allow_null=True, read_only=True)
    first_ungraded_question_id = serializers.IntegerField(allow_null=True, read_only=True)
    cells = serializers.DictField(child=serializers.CharField(), read_only=True)
    cell_scores = serializers.DictField(child=serializers.CharField(), read_only=True)


class MatrixSummarySerializer(serializers.Serializer[dict[str, Any]]):
    leaf_question_count = serializers.IntegerField(read_only=True)
    eligible = serializers.IntegerField(read_only=True)
    missing = serializers.IntegerField(read_only=True)
    excluded = serializers.IntegerField(read_only=True)
    import_failed = serializers.IntegerField(read_only=True)
    pending_replacement = serializers.IntegerField(read_only=True)


class GradingMatrixSerializer(serializers.Serializer[dict[str, Any]]):
    count = serializers.IntegerField(read_only=True)
    page = serializers.IntegerField(read_only=True)
    page_size = serializers.IntegerField(read_only=True)
    supports_answer_groups = serializers.BooleanField(read_only=True)
    active_claimant_names = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()), read_only=True
    )
    questions = MatrixQuestionSerializer(many=True, read_only=True)
    summary = MatrixSummarySerializer(read_only=True)
    results = MatrixRowSerializer(many=True, read_only=True)


class NextUngradedSerializer(serializers.Serializer[dict[str, Any]]):
    """Advisory next-ungraded target; absent fields mean exhaustion."""

    exhausted = serializers.BooleanField(read_only=True)
    version_id = serializers.IntegerField(required=False, read_only=True)
    submission_id = serializers.IntegerField(required=False, read_only=True)
    student_name = serializers.CharField(required=False, read_only=True)
    attempt = serializers.IntegerField(required=False, read_only=True)
    question_id = serializers.IntegerField(required=False, read_only=True)
    question_title = serializers.CharField(required=False, read_only=True)
    position = serializers.IntegerField(required=False, read_only=True)
    total = serializers.IntegerField(read_only=True)
    claimed_ungraded_count = serializers.IntegerField(read_only=True)


class GradingClaimCreateSerializer(_StrictSerializer):
    """Acquire/renew the current member's soft claim on one grading cell."""

    submission_version_id = serializers.IntegerField()
    question_id = serializers.IntegerField()


class GradingClaimSerializer(serializers.Serializer[dict[str, Any]]):
    """Soft-claim lease; advisory only and never a grading-write lock."""

    submission_version_id = serializers.IntegerField(read_only=True)
    question_id = serializers.IntegerField(read_only=True)
    expires_at = serializers.DateTimeField(read_only=True)


class GradingClaimView(APIView):
    """POST create/renew a soft claim while applicable ungraded work remains."""

    serializer_class = GradingClaimCreateSerializer

    @extend_schema(
        request=GradingClaimCreateSerializer,
        responses={200: GradingClaimSerializer, 204: None},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        serializer = GradingClaimCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        version = get_object_or_404(
            SubmissionVersion.objects.select_related("submission"),
            pk=data["submission_version_id"],
            submission__assignment=assignment,
        )
        question = get_object_or_404(Question, pk=data["question_id"], assignment=assignment)
        claim = services.acquire_grading_claim(
            version=version, question=question, actor=cast(User, request.user)
        )
        if claim is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(
            GradingClaimSerializer(
                {
                    "submission_version_id": claim.version_id,
                    "question_id": claim.question_id,
                    "expires_at": claim.expires_at,
                }
            ).data
        )


def _positive_int_param(request: Request, name: str, default: int, maximum: int) -> int:
    raw = request.query_params.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise exceptions.ValidationError({name: "Must be an integer."}) from None
    if value < 1 or value > maximum:
        raise exceptions.ValidationError({name: f"Must be between 1 and {maximum}."})
    return value


class GradingMatrixView(APIView):
    """GET the paginated submission/question grading status matrix.

    ``state`` filters submission conditions (submitted, missing,
    excluded, import_failed, pending_replacement); ``result_status``
    keeps rows with a matching eligible cell state (draft, graded,
    ungraded, complete). ``search`` case-insensitively matches the
    visible student/group label across all pages without weakening
    anonymous-grading display boundaries; ``sort`` chooses one of four
    visible-label orderings: ascending or descending by either the first-last
    or last-first name representation. The response aggregates staff display names
    with unexpired soft claims by question while applicable ungraded answers
    remain. Members read; advisory only.
    """

    serializer_class = GradingMatrixSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="state",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                enum=sorted(services.MATRIX_STATE_FILTERS),
                description=(
                    "Submission-state filter: all (default), submitted, "
                    "missing, excluded, import_failed, pending_replacement."
                ),
            ),
            OpenApiParameter(
                name="result_status",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                enum=sorted(services.MATRIX_RESULT_FILTERS),
                description=(
                    "Result-state filter over gradable rows: all (default), "
                    "draft, graded, ungraded, complete."
                ),
            ),
            OpenApiParameter(
                name="search",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Case-insensitive substring match on the visible student/group "
                    "label across all matrix pages "
                    f"(max {services.MATRIX_SEARCH_MAX_LENGTH} characters)."
                ),
            ),
            OpenApiParameter(
                name="sort",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                pattern=services.MATRIX_SORT_PATTERN.pattern,
                description=(
                    "Matrix row sort: first_last_asc (default), first_last_desc, "
                    "last_first_asc, last_first_desc, status_asc/desc by graded "
                    "completion, or question_<leaf-id>_asc/desc by awarded score. "
                    "Rows without a score/completion value sort last."
                ),
            ),
            OpenApiParameter(
                name="page",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Page number (default 1).",
            ),
            OpenApiParameter(
                name="page_size",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description=f"Rows per page (default {services.MATRIX_PAGE_SIZE}, max 200).",
            ),
        ],
        responses={200: GradingMatrixSerializer},
    )
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        page = _positive_int_param(request, "page", 1, 10_000)
        page_size = _positive_int_param(request, "page_size", services.MATRIX_PAGE_SIZE, 200)
        matrix = services.grading_matrix(
            assignment=assignment,
            state=request.query_params.get("state", "all"),
            result_status=request.query_params.get("result_status", "all"),
            search=request.query_params.get("search", ""),
            sort=request.query_params.get("sort", "first_last_asc"),
            page=page,
            page_size=page_size,
        )
        return Response(GradingMatrixSerializer(matrix).data)


class NextUngradedView(APIView):
    """GET the advisory next-ungraded target (members read).

    ``question_id`` scopes to one scored leaf; omitted, returns the
    first queue submission's first ungraded leaf without an active
    claim by another grader. At head-of-queue matrix entry points,
    unfinished cells actively claimed by the caller are prioritized —
    including jointly claimed cells — so interrupted work can be finished;
    workspace searches using ``after_version_id`` keep cyclic forward order.
    ``exhausted``
    means no unclaimed target remains; ``claimed_ungraded_count`` reports
    how much ungraded work was skipped because of other graders' active
    soft claims. Claims are advisory only and never lock direct grading or
    result saves.
    """

    serializer_class = NextUngradedSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="question_id",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Scored leaf question to scope the search to; omit for "
                    "the first-ungraded entry point."
                ),
            ),
            OpenApiParameter(
                name="after_version_id",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Gradable queue version after which the cyclic search starts; "
                    "unknown or ineligible versions are ignored."
                ),
            ),
        ],
        responses={200: NextUngradedSerializer},
    )
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        raw_question = request.query_params.get("question_id")
        question_id: int | None = None
        if raw_question is not None:
            try:
                question_id = int(raw_question)
            except ValueError:
                raise exceptions.ValidationError({"question_id": "Must be an integer."}) from None
        raw_after = request.query_params.get("after_version_id")
        after_version_id: int | None = None
        if raw_after is not None:
            try:
                after_version_id = int(raw_after)
            except ValueError:
                raise exceptions.ValidationError(
                    {"after_version_id": "Must be an integer."}
                ) from None
        target = services.next_ungraded(
            assignment=assignment,
            actor=cast(User, request.user),
            question_id=question_id,
            after_version_id=after_version_id,
        )
        return Response(NextUngradedSerializer(target).data)


class AcknowledgeAttemptView(APIView):
    """POST instructor acknowledgment of a pending replacement attempt."""

    @extend_schema(
        request=None,
        responses={200: SubmissionExclusionResponseSerializer},
    )
    def post(
        self, request: Request, course_id: str, assignment_id: int, submission_id: int
    ) -> Response:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        _instructor_only(membership)
        submission = _submission_or_404(assignment, submission_id)
        updated = services.acknowledge_attempt(
            submission=submission, actor=cast(User, request.user)
        )
        return Response(
            SubmissionExclusionResponseSerializer(
                {
                    "id": updated.pk,
                    "state": updated.state,
                    "pending_replacement": updated.pending_replacement,
                    "excluded_reason": updated.excluded_reason,
                    "import_error": updated.import_error,
                }
            ).data
        )


class SubmissionExclusionView(APIView):
    """POST exclude (reason required) / DELETE reinstate a submission."""

    serializer_class = SubmissionExclusionSerializer

    @extend_schema(
        request=SubmissionExclusionSerializer,
        responses={200: SubmissionExclusionResponseSerializer},
    )
    def post(
        self, request: Request, course_id: str, assignment_id: int, submission_id: int
    ) -> Response:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        _instructor_only(membership)
        submission = _submission_or_404(assignment, submission_id)
        serializer = SubmissionExclusionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        updated = services.set_submission_exclusion(
            submission=submission,
            actor=cast(User, request.user),
            excluded=True,
            reason=data["reason"],
        )
        return _exclusion_response(updated)

    @extend_schema(responses={200: SubmissionExclusionResponseSerializer})
    def delete(
        self, request: Request, course_id: str, assignment_id: int, submission_id: int
    ) -> Response:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        _instructor_only(membership)
        submission = _submission_or_404(assignment, submission_id)
        updated = services.set_submission_exclusion(
            submission=submission,
            actor=cast(User, request.user),
            excluded=False,
        )
        return _exclusion_response(updated)


def _exclusion_response(submission: Any) -> Response:
    return Response(
        SubmissionExclusionResponseSerializer(
            {
                "id": submission.pk,
                "state": submission.state,
                "pending_replacement": submission.pending_replacement,
                "excluded_reason": submission.excluded_reason,
                "import_error": submission.import_error,
            }
        ).data
    )


# --- grading workspace viewer state (P07-01) -------------------------------


class WorkspaceFileSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    filename = serializers.CharField(read_only=True)
    position = serializers.IntegerField(read_only=True)
    page_count = serializers.IntegerField(read_only=True, allow_null=True)
    status = serializers.CharField(read_only=True)


class WorkspaceVersionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt = serializers.IntegerField(read_only=True)
    source_type = serializers.CharField(read_only=True)
    superseded = serializers.BooleanField(read_only=True)
    excused = serializers.BooleanField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    state = serializers.CharField(read_only=True)


class WorkspaceResultSerializer(serializers.Serializer[dict[str, Any]]):
    """Per-leaf result status for the workspace status strip (P07-03)."""

    question_id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True, allow_null=True)


class WorkspaceQuestionRegionSerializer(serializers.Serializer[dict[str, Any]]):
    page = serializers.IntegerField(read_only=True)
    rect = serializers.ListField(child=serializers.FloatField(), read_only=True)


class PageSelectionItemSerializer(serializers.Serializer[dict[str, Any]]):
    """One leaf question's page selection on a version (ADR 0074)."""

    question_id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    pages = serializers.ListField(child=serializers.IntegerField(), read_only=True)


class GradingVersionWorkspaceSerializer(serializers.Serializer[dict[str, Any]]):
    version = WorkspaceVersionSerializer(read_only=True)
    files = WorkspaceFileSerializer(many=True, read_only=True)
    question_regions = serializers.DictField(
        child=WorkspaceQuestionRegionSerializer(many=True), read_only=True
    )
    results = WorkspaceResultSerializer(many=True, read_only=True)
    packet_id = serializers.IntegerField(read_only=True, allow_null=True)
    packet_page_count = serializers.IntegerField(read_only=True, allow_null=True)
    applicable_question_ids = serializers.ListField(
        child=serializers.IntegerField(), read_only=True, allow_null=True
    )
    page_selections = PageSelectionItemSerializer(many=True, read_only=True)


class ViewerStateSerializer(_StrictSerializer):
    """Saved view for (user, version, question); anchor is normalized 0..1."""

    question_id = serializers.IntegerField()
    file_id = serializers.IntegerField()
    page = serializers.IntegerField(min_value=1)
    zoom = serializers.DecimalField(max_digits=5, decimal_places=2)
    anchor_x = serializers.DecimalField(max_digits=5, decimal_places=4)
    anchor_y = serializers.DecimalField(max_digits=5, decimal_places=4)


class ViewerStateResponseSerializer(serializers.Serializer[dict[str, Any]]):
    file_id = serializers.IntegerField(read_only=True)
    page = serializers.IntegerField(read_only=True)
    zoom = serializers.CharField(read_only=True)
    anchor_x = serializers.CharField(read_only=True)
    anchor_y = serializers.CharField(read_only=True)


class FileRotationSerializer(_StrictSerializer):
    rotation = serializers.ChoiceField(choices=[0, 90, 180, 270])


class FileRotationResponseSerializer(serializers.Serializer[dict[str, Any]]):
    rotation = serializers.IntegerField(read_only=True)


def _version_for_workspace(
    request: Request, course_id: str, assignment_id: int, version_id: int
) -> tuple[Course, Assignment, SubmissionVersion]:
    course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
    version = get_object_or_404(
        SubmissionVersion.objects.select_related(
            "submission__enrollment__student",
            "submission__enrollment__course",
            "submission__assignment",
            "exam_packet__batch__split_revision",
            "exam_packet__template__current_revision",
        ),
        pk=version_id,
        submission__assignment=assignment,
    )
    return course, assignment, version


class GradingVersionWorkspaceView(APIView):
    """GET the PDF workspace payload for one submission version."""

    @extend_schema(responses={200: GradingVersionWorkspaceSerializer})
    def get(
        self, request: Request, course_id: str, assignment_id: int, version_id: int
    ) -> Response:
        _course, _assignment, version = _version_for_workspace(
            request, course_id, assignment_id, version_id
        )
        return Response(
            GradingVersionWorkspaceSerializer(services.version_workspace(version=version)).data
        )


class GradingVersionSelectionWriteSerializer(_StrictSerializer):
    """Staff override of one leaf question's pages on a version."""

    question_id = serializers.IntegerField(min_value=1)
    pages = serializers.ListField(child=serializers.IntegerField(min_value=1))


class GradingVersionSelectionsResponseSerializer(serializers.Serializer[dict[str, Any]]):
    selections = PageSelectionItemSerializer(many=True, read_only=True)


class GradingVersionSelectionsView(APIView):
    """PUT a staff page-selection override from the grading workspace.

    ``student_upload`` versions of PDF assignments only (P23-01,
    ADR 0074): delegates to the shared ``selections.set_pages`` staff
    path so validation, page bounds, and the ``PageSelectionEntry``
    audit are identical to the submissions view. Any course member
    (instructor or TA) may grade, matching the workspace's
    authorization; staff overrides are allowed on any attempt,
    including superseded ones (display metadata only).
    """

    @extend_schema(
        request=GradingVersionSelectionWriteSerializer,
        responses={200: GradingVersionSelectionsResponseSerializer},
    )
    def put(
        self, request: Request, course_id: str, assignment_id: int, version_id: int
    ) -> Response:
        from apps.pdfassignments import selections as pdf_selections
        from apps.pdfassignments.models import PageSelectionEntry, PdfAssignment

        _course, assignment, version = _version_for_workspace(
            request, course_id, assignment_id, version_id
        )
        pdf = PdfAssignment.objects.filter(assignment=assignment).first()
        if pdf is None or version.source_type != SubmissionVersion.SourceType.STUDENT_UPLOAD:
            raise Http404
        serializer = GradingVersionSelectionWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        try:
            pdf_selections.set_pages(
                pdf=pdf,
                version=version,
                question_id=data["question_id"],
                pages=data["pages"],
                actor=cast(User, request.user),
                source=PageSelectionEntry.Source.STAFF,
            )
        except LookupError as exc:
            raise exceptions.ValidationError(
                {"detail": "Attempt does not belong to this assignment."}
            ) from exc
        return Response(
            {
                "selections": PageSelectionItemSerializer(
                    cast(Any, pdf_selections.selections_for_version(version)), many=True
                ).data
            }
        )


class ViewerStateView(APIView):
    """GET/PUT the caller's saved view for (version, question)."""

    def _question(self, request: Request, version: SubmissionVersion) -> Question:
        raw = (
            request.query_params.get("question_id")
            if request.method == "GET"
            else request.data.get("question_id")
            if isinstance(request.data, dict)
            else None
        )
        try:
            qid = int(cast(Any, raw))
        except (TypeError, ValueError):
            raise exceptions.ValidationError(
                {"question_id": "A question_id is required."}
            ) from None
        return get_object_or_404(Question, pk=qid, assignment_id=version.submission.assignment_id)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="question_id",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=True,
            )
        ],
        responses={200: ViewerStateResponseSerializer, 400: ErrorEnvelopeSerializer},
    )
    def get(
        self, request: Request, course_id: str, assignment_id: int, version_id: int
    ) -> Response:
        _c, _a, version = _version_for_workspace(request, course_id, assignment_id, version_id)
        question = self._question(request, version)
        state = services.get_viewer_state(
            user=cast(User, request.user), version=version, question=question
        )
        if state is None:
            return Response({"detail": "No saved view."}, status=status.HTTP_404_NOT_FOUND)
        return Response(ViewerStateResponseSerializer(state).data)

    @extend_schema(
        request=ViewerStateSerializer,
        responses={200: ViewerStateResponseSerializer},
    )
    def put(
        self, request: Request, course_id: str, assignment_id: int, version_id: int
    ) -> Response:
        _c, _a, version = _version_for_workspace(request, course_id, assignment_id, version_id)
        question = self._question(request, version)
        serializer = ViewerStateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        state = services.save_viewer_state(
            user=cast(User, request.user),
            version=version,
            question=question,
            file_id=data["file_id"],
            page=data["page"],
            zoom=data["zoom"],
            anchor_x=data["anchor_x"],
            anchor_y=data["anchor_y"],
        )
        return Response(ViewerStateResponseSerializer(state).data)


class FileRotationView(APIView):
    """GET/PUT the caller's rotation preference for one submission file."""

    def _file(
        self, request: Request, course_id: str, assignment_id: int, file_id: int
    ) -> SubmissionFile:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        return get_object_or_404(
            SubmissionFile.objects.select_related("version__submission__assignment"),
            pk=file_id,
            version__submission__assignment=assignment,
        )

    @extend_schema(responses={200: FileRotationResponseSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int, file_id: int) -> Response:
        file = self._file(request, course_id, assignment_id, file_id)
        return Response(
            FileRotationResponseSerializer(
                {"rotation": services.get_file_rotation(user=cast(User, request.user), file=file)}
            ).data
        )

    @extend_schema(request=FileRotationSerializer, responses={200: FileRotationResponseSerializer})
    def put(self, request: Request, course_id: str, assignment_id: int, file_id: int) -> Response:
        file = self._file(request, course_id, assignment_id, file_id)
        serializer = FileRotationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rotation = services.save_file_rotation(
            user=cast(User, request.user),
            file=file,
            rotation=serializer.validated_data["rotation"],
        )
        return Response(FileRotationResponseSerializer({"rotation": rotation}).data)


class GradingVersionResultView(APIView):
    """GET the current result for (version, question); 404 when absent."""

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="question_id",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=True,
            )
        ],
        responses={200: GradingResultSerializer, 400: ErrorEnvelopeSerializer},
    )
    def get(
        self, request: Request, course_id: str, assignment_id: int, version_id: int
    ) -> Response:
        _c, _a, version = _version_for_workspace(request, course_id, assignment_id, version_id)
        try:
            qid = int(cast(Any, request.query_params.get("question_id")))
        except (TypeError, ValueError):
            raise exceptions.ValidationError(
                {"question_id": "A question_id is required."}
            ) from None
        question = get_object_or_404(
            Question, pk=qid, assignment_id=version.submission.assignment_id
        )
        result = services.result_for_question(version=version, question=question)
        if result is None:
            raise exceptions.NotFound("No result for this question.")
        return Response(GradingResultSerializer(services.result_document(result)).data)


class SavedCommentSerializer(serializers.Serializer[Any]):
    id = serializers.IntegerField(read_only=True)
    text = serializers.CharField(read_only=True)
    usage_count = serializers.IntegerField(read_only=True)
    last_used_at = serializers.CharField(read_only=True)


class QuestionCommentsView(APIView):
    """GET recent saved-comment suggestions for a leaf question (P07-02)."""

    @extend_schema(responses={200: SavedCommentSerializer(many=True)})
    def get(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        question = get_object_or_404(Question, pk=question_id, assignment=assignment)
        rows = services.comment_suggestions(course=course, question=question)
        return Response(SavedCommentSerializer(rows, many=True).data)


# --- review totals/statistics + CSV (P09-01) ---------------------------------


class ReviewDistributionSerializer(serializers.Serializer[Any]):
    """count/mean/median/population-stddev/min/max; stats are decimal strings."""

    count = serializers.IntegerField(read_only=True)
    mean = serializers.CharField(allow_null=True, read_only=True)
    median = serializers.CharField(allow_null=True, read_only=True)
    stddev = serializers.CharField(allow_null=True, read_only=True)
    min = serializers.CharField(allow_null=True, read_only=True)
    max = serializers.CharField(allow_null=True, read_only=True)


class ReviewQuestionSerializer(ReviewDistributionSerializer):
    """Per-question distribution and graded/applicable denominator.

    Distribution values are present only when ``complete`` is true;
    incomplete questions expose their graded/applicable denominator with
    a zero distribution count and null statistics rather than presenting
    partial grading as final.
    """

    question_id = serializers.IntegerField(read_only=True)
    title = serializers.CharField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    graded = serializers.IntegerField(read_only=True)
    applicable = serializers.IntegerField(read_only=True)
    complete = serializers.BooleanField(read_only=True)


class ReviewHistogramBucketSerializer(serializers.Serializer[Any]):
    lower = serializers.CharField(read_only=True)
    upper = serializers.CharField(read_only=True)
    count = serializers.IntegerField(read_only=True)


class ReviewStudentSerializer(serializers.Serializer[Any]):
    submission_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    student_name_is_person = serializers.BooleanField(read_only=True)
    state = serializers.CharField(read_only=True)
    scores = serializers.DictField(read_only=True)
    total = serializers.CharField(allow_null=True, read_only=True)
    version_id = serializers.IntegerField(read_only=True)
    first_ungraded_question_id = serializers.IntegerField(allow_null=True, read_only=True)


class ReviewCountsSerializer(serializers.Serializer[Any]):
    eligible = serializers.IntegerField(read_only=True)
    incomplete = serializers.IntegerField(read_only=True)
    missing = serializers.IntegerField(read_only=True)
    excluded = serializers.IntegerField(read_only=True)
    import_failed = serializers.IntegerField(read_only=True)
    pending_replacement = serializers.IntegerField(read_only=True)


class ReviewTotalsSerializer(serializers.Serializer[Any]):
    """Review document: fully graded submissions score totals.

    Per-question distributions use complete question populations.
    """

    assignment_id = serializers.IntegerField(read_only=True)
    leaf_question_count = serializers.IntegerField(read_only=True)
    counts = ReviewCountsSerializer(read_only=True)
    complete_count = serializers.IntegerField(read_only=True)
    totals = ReviewDistributionSerializer(read_only=True)
    per_question = ReviewQuestionSerializer(many=True, read_only=True)
    histogram = ReviewHistogramBucketSerializer(many=True, read_only=True)
    students = ReviewStudentSerializer(many=True, read_only=True)


class ReviewTotalsView(APIView):
    """GET authoritative review totals for the assignment (members read).

    Total-score statistics cover only fully graded eligible active
    submissions; per-question statistics cover a question once every
    eligible applicable answer for that question is graded. The response
    labels the eligible denominator and the incomplete/missing/excluded
    counts. The same dataset backs the CSV export so UI and file totals
    cannot diverge.
    """

    serializer_class = ReviewTotalsSerializer

    @extend_schema(responses={200: ReviewTotalsSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        dataset = services.review_dataset(assignment=assignment)
        return Response(ReviewTotalsSerializer(dataset).data)


class ReviewExportView(APIView):
    """GET the formula-escaped review CSV (members read)."""

    @extend_schema(responses={(200, "text/csv"): OpenApiTypes.BINARY})
    def get(self, request: Request, course_id: str, assignment_id: int) -> HttpResponse:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        dataset = services.review_dataset(assignment=assignment)
        body = services.review_csv(assignment=assignment, dataset=dataset)
        response = HttpResponse(body, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="review-{assignment.pk}-totals.csv"'
        )
        return response


class GradebookExportView(APIView):
    """GET the Canvas gradebook-import CSV (course members read).

    Carries real student names and identifiers for Canvas's gradebook
    importer. Downloading the file grants no LMS write access; starting
    or reconciling an LMS grade export follows the course grade-export
    policy (ADR 0136).
    """

    @extend_schema(responses={(200, "text/csv"): OpenApiTypes.BINARY})
    def get(self, request: Request, course_id: str, assignment_id: int) -> HttpResponse:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        dataset = services.review_dataset(assignment=assignment)
        body = services.gradebook_csv(assignment=assignment, dataset=dataset)
        response = HttpResponse(body, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = (
            f'attachment; filename="canvas-gradebook-{assignment.pk}.csv"'
        )
        return response


class ReviewBlockerSerializer(serializers.Serializer[Any]):
    """One unresolved exam-match blocker (P09-02).

    Only batch-level blockers remain: queued/processing or failed
    batches. Candidate packets are ignored for grading and never
    appear here.
    """

    packet_id = serializers.IntegerField(read_only=True, allow_null=True)
    batch_id = serializers.IntegerField(read_only=True)
    packet_index = serializers.IntegerField(read_only=True, allow_null=True)
    code = serializers.CharField(read_only=True)
    match_status = serializers.CharField(read_only=True)


class ReviewApprovalSerializer(serializers.Serializer[Any]):
    """Persisted instructor approval bound to a grading revision."""

    id = serializers.IntegerField(read_only=True)
    approved_by_email = serializers.SerializerMethodField()
    grading_revision = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    snapshot = serializers.DictField(read_only=True)

    def get_approved_by_email(self, obj: Any) -> str | None:
        return obj.approved_by.email if obj.approved_by is not None else None


class ReviewApprovalStateSerializer(serializers.Serializer[Any]):
    """Current revision, latest approval, its currency, and blockers."""

    grading_revision = serializers.IntegerField(read_only=True)
    approval = ReviewApprovalSerializer(read_only=True, allow_null=True)
    approval_current = serializers.BooleanField(read_only=True)
    blockers = ReviewBlockerSerializer(many=True, read_only=True)


class ReviewApprovalStateView(APIView):
    """GET review-approval state and identity blockers (members read)."""

    serializer_class = ReviewApprovalStateSerializer

    @extend_schema(responses={200: ReviewApprovalStateSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        state = services.review_approval_state(assignment=assignment)
        return Response(ReviewApprovalStateSerializer(state).data)


class ReviewApproveView(APIView):
    """POST instructor review approval bound to the current revision.

    Returns 409 with the blocker list while scan batches remain
    unresolved; any later grading-relevant mutation makes the approval
    stale without deleting the audit record.
    """

    serializer_class = ReviewApprovalSerializer

    @extend_schema(
        request=None,
        responses={201: ReviewApprovalSerializer, 409: ErrorEnvelopeSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        _instructor_only(membership)
        approval = services.approve_review(assignment=assignment, actor=cast(User, request.user))
        return Response(ReviewApprovalSerializer(approval).data, status=status.HTTP_201_CREATED)


class ExportDestinationSerializer(serializers.Serializer[Any]):
    provider = serializers.CharField(read_only=True)
    base_url = serializers.CharField(read_only=True)
    external_assignment_id = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)


class ExportPreviewStudentSerializer(serializers.Serializer[Any]):
    submission_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    total = serializers.CharField(read_only=True)


class ExportPreviewSerializer(serializers.Serializer[Any]):
    """Bound export preview: destination, snapshot, approval, blockers."""

    assignment_id = serializers.IntegerField(read_only=True)
    grading_revision = serializers.IntegerField(read_only=True)
    destination = ExportDestinationSerializer(read_only=True, allow_null=True)
    approval = ReviewApprovalSerializer(read_only=True, allow_null=True)
    approval_current = serializers.BooleanField(read_only=True)
    blockers = ReviewBlockerSerializer(many=True, read_only=True)
    counts = ReviewCountsSerializer(read_only=True)
    complete_count = serializers.IntegerField(read_only=True)
    students = ExportPreviewStudentSerializer(many=True, read_only=True)
    needs_reexport = serializers.IntegerField(read_only=True)


class ExportPreviewView(APIView):
    """GET the bound export preview (members read).

    Carries the current ``grading_revision``, approval state, LMS
    destination, per-student totals for fully graded eligible
    submissions, and assignment-wide blockers so the later export can
    verify the reviewed revision before any remote write.
    """

    serializer_class = ExportPreviewSerializer

    @extend_schema(responses={200: ExportPreviewSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        preview = services.export_preview(assignment=assignment)
        return Response(ExportPreviewSerializer(preview).data)


# --- exam grade release to learners (ADR 0070) ------------------------------


class GradeReleaseSerializer(serializers.Serializer[Any]):
    """Release state for one assignment's learner-visible grades."""

    released = serializers.BooleanField(read_only=True)
    released_at = serializers.CharField(read_only=True, allow_null=True)
    released_by_email = serializers.CharField(read_only=True, allow_null=True)
    supported = serializers.BooleanField(read_only=True)
    pdf_id = serializers.IntegerField(read_only=True, allow_null=True)


class GradeReleaseView(APIView):
    """GET release state; POST permanently releases grades to learners.

    Instructors may always release; TAs may release when the course
    grade-release policy delegates the action to all staff (ADR 0136).
    Release is course-wide and permanent-open: it
    exposes each approved learner's own per-question results, rubric
    selections, and feedback on the learner grade view, independent of
    LMS export. Exam-mapped and PDF-assignment-mapped assignments both
    support release (ADR 0115); the document's ``pdf_id`` identifies the
    PDF profile when present. There is no unrelease path; POST is
    idempotent.
    """

    serializer_class = GradeReleaseSerializer

    @extend_schema(responses={200: GradeReleaseSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        return Response(
            GradeReleaseSerializer(services.grade_release_document(assignment=assignment)).data
        )

    @extend_schema(responses={200: GradeReleaseSerializer})
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        course_permissions.require_grade_release(course=course, membership=membership)
        if not services.supports_grade_release(assignment=assignment):
            raise exceptions.ValidationError(
                {"detail": "Grades can only be released for exam-mapped or PDF assignments."}
            )
        services.release_grades(assignment=assignment, actor=cast(User, request.user))
        return Response(
            GradeReleaseSerializer(services.grade_release_document(assignment=assignment)).data
        )


# --- controlled grade export (P09-04) ---------------------------------------


class ExportItemSerializer(serializers.Serializer[Any]):
    id = serializers.IntegerField(read_only=True)
    submission_id = serializers.IntegerField(read_only=True, allow_null=True)
    version_id = serializers.IntegerField(read_only=True, allow_null=True)
    student_name = serializers.CharField(read_only=True)
    provider_user_id = serializers.CharField(read_only=True)
    intended_total = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    attempts = serializers.IntegerField(read_only=True)
    error = serializers.CharField(read_only=True, allow_null=True)
    needs_reexport = serializers.BooleanField(read_only=True)


class ExportBatchSerializer(serializers.Serializer[Any]):
    """Export batch summary with derived status and outcome counts."""

    id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    grading_revision = serializers.IntegerField(read_only=True)
    destination = ExportDestinationSerializer(read_only=True)
    requested_by_email = serializers.CharField(read_only=True, allow_null=True)
    created_at = serializers.DateTimeField(read_only=True)
    outcome_counts = serializers.DictField(read_only=True)
    reexport = serializers.BooleanField(read_only=True)


class ExportBatchDetailSerializer(ExportBatchSerializer):
    job_status = serializers.CharField(read_only=True, allow_null=True)
    approval_id = serializers.IntegerField(read_only=True, allow_null=True)
    items = ExportItemSerializer(many=True, read_only=True)


class GradeExportListCreateView(APIView):
    """GET export batches / POST start an approved export (P09-04).

    Members read batch history; staff permitted by the course grade-export
    policy may start an export, and only against a current review approval
    with no blockers. The
    batch binds revision, destination, and immutable per-student
    targets; the Celery worker re-verifies all of it before each
    remote write.
    """

    serializer_class = ExportBatchSerializer

    @extend_schema(responses={200: ExportBatchSerializer(many=True)})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        batches = services.export_batches(assignment=assignment)
        return Response(ExportBatchSerializer(batches, many=True).data)

    @extend_schema(
        request=None,
        responses={202: ExportBatchSerializer, 409: ErrorEnvelopeSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = services.start_export(assignment=assignment, actor=cast(User, request.user))
        payload = next(
            b for b in services.export_batches(assignment=assignment) if b["id"] == batch.pk
        )
        return Response(ExportBatchSerializer(payload).data, status=status.HTTP_202_ACCEPTED)


class GradeExportReexportView(APIView):
    """POST start a targeted re-export of diverged students (ADR 0072).

    Policy-gated, with the same current-approval requirement as a full export.
    Writes only the students whose latest accepted export total differs
    from the approved snapshot total — never the full roster. Students
    absent from the approved complete set stay marked: the divergence
    remains explicit, never silent.
    """

    serializer_class = ExportBatchSerializer

    @extend_schema(
        request=None,
        responses={202: ExportBatchSerializer, 409: ErrorEnvelopeSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int) -> Response:
        course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = services.start_reexport(assignment=assignment, actor=cast(User, request.user))
        payload = next(
            b for b in services.export_batches(assignment=assignment) if b["id"] == batch.pk
        )
        return Response(ExportBatchSerializer(payload).data, status=status.HTTP_202_ACCEPTED)


class GradeExportDetailView(APIView):
    """GET one export batch with per-student outcomes (members read)."""

    serializer_class = ExportBatchDetailSerializer

    @extend_schema(responses={200: ExportBatchDetailSerializer, 404: ErrorEnvelopeSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int, batch_id: int) -> Response:
        _course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        detail = services.export_batch_detail(assignment=assignment, batch_id=batch_id)
        if detail is None:
            raise Http404
        return Response(ExportBatchDetailSerializer(detail).data)


class GradeExportReconcileView(APIView):
    """POST reconcile a batch's uncertain items via provider read-back.

    Policy-gated. Reads the remote score back for each ``uncertain``
    item and reclassifies it ``accepted``/``failed``; it never triggers
    a remote write, so it is safe while other export work runs (ADR
    0035 — reconciliation before any retry of an uncertain write).
    """

    serializer_class = ExportBatchDetailSerializer

    @extend_schema(
        request=None,
        responses={200: ExportBatchDetailSerializer, 404: ErrorEnvelopeSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int, batch_id: int) -> Response:
        course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = services.reconcile_export(assignment=assignment, batch_id=batch_id)
        if batch is None:
            raise Http404
        detail = services.export_batch_detail(assignment=assignment, batch_id=batch.pk)
        assert detail is not None
        return Response(ExportBatchDetailSerializer(detail).data)


class GradeExportRetryView(APIView):
    """POST retry a batch's definite-failure items (P09-05).

    Policy-gated. Resets ``failed`` items to pending and re-enqueues
    them on the course export job — accepted/sent outcomes are never
    repeated. ``uncertain`` items must be reconciled first; a stale
    approval, revision, destination, or active job returns 409.
    """

    serializer_class = ExportBatchSerializer

    @extend_schema(
        request=None,
        responses={
            202: ExportBatchSerializer,
            404: ErrorEnvelopeSerializer,
            409: ErrorEnvelopeSerializer,
        },
    )
    def post(self, request: Request, course_id: str, assignment_id: int, batch_id: int) -> Response:
        course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = services.retry_export(
            assignment=assignment, batch_id=batch_id, actor=cast(User, request.user)
        )
        if batch is None:
            raise Http404
        payload = next(
            b for b in services.export_batches(assignment=assignment) if b["id"] == batch.pk
        )
        return Response(ExportBatchSerializer(payload).data, status=status.HTTP_202_ACCEPTED)
