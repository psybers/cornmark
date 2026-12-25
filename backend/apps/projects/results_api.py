"""Results/manual-score/annotation/release API (P17-01).

Staff (instructor + TA, the M5 broadening) get full run details,
per-criterion manual scores with revision-checked upserts, audit
history, source annotations, and the course-wide release control.
Learners get visibility-filtered per-test results on their own
attempts — available pre-release with automated outcomes only, and
post-release with manual scores, combined totals, and annotations.
Manual scores, annotations, and source files re-check
``ProjectRelease`` server-side and return 404 before release so no
manual grade or feedback leaks (PLAN.md §3/§5, ADR 0046).
"""

import json
from typing import Any, cast
from uuid import UUID

from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import permissions as course_permissions
from apps.courses.models import Course
from apps.projects import results, submissions
from apps.projects.api import RevisionOnlySerializer, _project
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ProjectVersion,
    SourceAnnotation,
    TestRun,
)
from apps.projects.submissions_api import (
    TestRunSerializer,
    _learner_attempts_qs,
    _learner_project,
)
from apps.storage import UnsafeObjectKeyError, default_store

# --- Serializers ---


class ReleaseStateSerializer(serializers.Serializer[dict[str, Any]]):
    released = serializers.BooleanField(read_only=True)
    released_at = serializers.DateTimeField(allow_null=True, read_only=True)
    released_by_email = serializers.CharField(allow_null=True, read_only=True)


class ManualScoreSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt_id = serializers.IntegerField(read_only=True)
    criterion_key = serializers.UUIDField(read_only=True)
    criterion_name = serializers.CharField(read_only=True)
    max_points = serializers.CharField(read_only=True)
    score = serializers.CharField(allow_null=True, read_only=True)
    comment = serializers.CharField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    graded_by_name = serializers.CharField(allow_null=True, read_only=True)
    graded_by_email = serializers.CharField(allow_null=True, read_only=True)
    last_grader_email = serializers.CharField(allow_null=True, read_only=True)
    graded_at = serializers.DateTimeField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class ManualScoreUpsertSerializer(serializers.Serializer[dict[str, Any]]):
    score = serializers.DecimalField(max_digits=8, decimal_places=2, allow_null=True, required=True)
    comment = serializers.CharField(allow_blank=True, required=True)
    expected_revision = serializers.IntegerField(min_value=0, required=True)


class ManualScoreEntrySerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    actor_email = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    before = serializers.JSONField(read_only=True)
    after = serializers.JSONField(read_only=True)


class StaffCriterionScoreSerializer(serializers.Serializer[dict[str, Any]]):
    """One version criterion merged with its ManualScore (score_revision 0 = ungraded)."""

    stable_key = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    max_points = serializers.CharField(read_only=True)
    position = serializers.IntegerField(allow_null=True, read_only=True)
    score = serializers.CharField(allow_null=True, read_only=True)
    comment = serializers.CharField(read_only=True)
    score_revision = serializers.IntegerField(read_only=True)
    graded_by_name = serializers.CharField(allow_null=True, read_only=True)
    graded_by_email = serializers.CharField(allow_null=True, read_only=True)
    graded_at = serializers.DateTimeField(allow_null=True, read_only=True)
    needs_regrade = serializers.BooleanField(read_only=True)


class ResultsVersionRefSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    version = serializers.IntegerField(read_only=True)


class ResultsTotalsSerializer(serializers.Serializer[dict[str, Any]]):
    automated_total = serializers.CharField(read_only=True)
    manual_total = serializers.CharField(read_only=True)
    combined_total = serializers.CharField(read_only=True)
    manual_complete = serializers.BooleanField(read_only=True)
    automated_complete = serializers.BooleanField(read_only=True)
    complete = serializers.BooleanField(read_only=True)


class StaffAttemptResultsSerializer(serializers.Serializer[dict[str, Any]]):
    attempt_id = serializers.IntegerField(read_only=True)
    version = ResultsVersionRefSerializer(read_only=True)
    state = serializers.ChoiceField(choices=CodeAttempt.State.choices, read_only=True)
    tests = TestRunSerializer(many=True, read_only=True)
    manual_criteria = StaffCriterionScoreSerializer(many=True, read_only=True)
    totals = ResultsTotalsSerializer(read_only=True)


class StudentRegradeRequestSummarySerializer(serializers.Serializer[dict[str, Any]]):
    """One regrade request on a test or manual criterion (P19); the
    item's ``regrade_requests`` list carries the full history."""

    id = serializers.IntegerField(read_only=True)
    reason = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    resolution_note = serializers.CharField(read_only=True)
    created_at = serializers.CharField(read_only=True)
    resolved_at = serializers.CharField(read_only=True, allow_null=True)
    score_before = serializers.CharField(read_only=True, allow_null=True)
    score_after = serializers.CharField(read_only=True, allow_null=True)


class StudentTestResultSerializer(serializers.Serializer[dict[str, Any]]):
    # ``id`` is the snapshot test ref — the regrade-request target handle.
    id = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    score = serializers.CharField(read_only=True)
    passed = serializers.BooleanField(read_only=True)
    # Every key is always emitted; unrevealed/hidden detail fields carry
    # null or empty placeholders (see results._STUDENT_DETAIL_DEFAULTS).
    kind = serializers.CharField(read_only=True, allow_null=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    status = serializers.CharField(read_only=True, allow_null=True)
    exit_code = serializers.IntegerField(allow_null=True, read_only=True)
    stdout = serializers.CharField(read_only=True)
    stderr = serializers.CharField(read_only=True)
    truncated = serializers.BooleanField(read_only=True)
    # ``source`` collides with Field.source at the type level; at runtime
    # the field reads instance["source"] and is skipped when absent.
    source = serializers.CharField(read_only=True)  # type: ignore[assignment]
    target_function = serializers.CharField(read_only=True)
    cases = serializers.ListField(child=serializers.JSONField(), read_only=True)
    # P19-02: full dispute history for this item (oldest-first).
    regrade_requests = StudentRegradeRequestSummarySerializer(many=True, read_only=True)


class StudentManualEntrySerializer(serializers.Serializer[dict[str, Any]]):
    stable_key = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    max_points = serializers.CharField(read_only=True)
    score = serializers.CharField(allow_null=True, read_only=True)
    comment = serializers.CharField(read_only=True)
    regrade_requests = StudentRegradeRequestSummarySerializer(many=True, read_only=True)


class StudentAttemptResultsSerializer(serializers.Serializer[dict[str, Any]]):
    attempt_id = serializers.IntegerField(read_only=True)
    attempt_number = serializers.IntegerField(read_only=True)
    state = serializers.ChoiceField(choices=CodeAttempt.State.choices, read_only=True)
    failure_kind = serializers.ChoiceField(
        choices=CodeAttempt.FailureKind.choices, allow_null=True, read_only=True
    )
    version = serializers.IntegerField(read_only=True)
    released = serializers.BooleanField(read_only=True)
    time_zone = serializers.CharField(read_only=True, allow_null=True)
    regrade_requests_enabled = serializers.BooleanField(read_only=True)
    regrade_request_deadline = serializers.CharField(read_only=True, allow_null=True)
    tests = StudentTestResultSerializer(many=True, read_only=True)
    manual = StudentManualEntrySerializer(many=True, read_only=True)
    automated_total = serializers.CharField(read_only=True)
    manual_total = serializers.CharField(allow_null=True, read_only=True)
    combined_total = serializers.CharField(allow_null=True, read_only=True)
    late = serializers.BooleanField(allow_null=True, read_only=True)
    late_penalty = serializers.CharField(allow_null=True, read_only=True)
    adjusted_total = serializers.CharField(allow_null=True, read_only=True)
    late_detail = serializers.JSONField(read_only=True)
    complete = serializers.BooleanField(allow_null=True, read_only=True)
    selected_attempt_id = serializers.IntegerField(allow_null=True, read_only=True)
    submitted_at = serializers.DateTimeField(read_only=True)
    finished_at = serializers.DateTimeField(allow_null=True, read_only=True)


class AnnotationSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt_id = serializers.IntegerField(read_only=True)
    file_path = serializers.CharField(read_only=True)
    start_offset = serializers.IntegerField(read_only=True)
    end_offset = serializers.IntegerField(read_only=True)
    body = serializers.CharField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    author_name = serializers.CharField(allow_null=True, read_only=True)
    author_email = serializers.CharField(allow_null=True, read_only=True)
    deleted = serializers.BooleanField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class StudentAnnotationSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    file_path = serializers.CharField(read_only=True)
    start_offset = serializers.IntegerField(read_only=True)
    end_offset = serializers.IntegerField(read_only=True)
    body = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    updated_at = serializers.DateTimeField(read_only=True)


class SourceFileSerializer(serializers.Serializer[dict[str, Any]]):
    path = serializers.CharField(read_only=True)
    size = serializers.IntegerField(read_only=True)
    text = serializers.CharField(allow_null=True, read_only=True)


class SourceFilesDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    files = SourceFileSerializer(many=True, read_only=True)


class AnnotationCreateSerializer(serializers.Serializer[dict[str, Any]]):
    file_path = serializers.CharField(max_length=500)
    start_offset = serializers.IntegerField(min_value=0)
    end_offset = serializers.IntegerField(min_value=1)
    body = serializers.CharField()


class AnnotationUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    body = serializers.CharField(required=False)
    start_offset = serializers.IntegerField(min_value=0, required=False)
    end_offset = serializers.IntegerField(min_value=1, required=False)
    expected_revision = serializers.IntegerField(min_value=0, required=True)


class AnnotationEntrySerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    action = serializers.CharField(read_only=True)
    revision = serializers.IntegerField(read_only=True)
    actor_email = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    before = serializers.JSONField(read_only=True)
    after = serializers.JSONField(read_only=True)


# --- Shared resolution helpers ---


def _staff_attempt(
    request: Request, course_id: str, project_id: int, attempt_id: int
) -> tuple[CodeProject, CodeAttempt]:
    _course, project, _membership = _project(request, course_id, project_id)
    attempt = get_object_or_404(
        CodeAttempt.objects.select_related(
            "project", "project_version", "enrollment__student", "submitted_by"
        ).prefetch_related("runs", "manual_scores", "annotations"),
        pk=attempt_id,
        project=project,
    )
    return project, attempt


def _learner_attempt(
    request: Request,
    course_id: str,
    project_id: int,
    attempt_id: int,
    *,
    require_release: bool = True,
) -> tuple[Course, CodeProject, CodeAttempt]:
    course, project = _learner_project(request, course_id, project_id)
    if require_release and not results.is_released(project):
        # Pre-release students see no manual grades, feedback, or
        # annotations — 404 like any out-of-scope record. Per-test
        # automated outcomes are served by LearnerAttemptResultsView,
        # which passes require_release=False (ADR 0046).
        raise Http404
    enrollment = submissions.learner_enrollment_for(cast(User, request.user), course, request)
    attempt = get_object_or_404(
        _learner_attempts_qs(project, enrollment).prefetch_related("runs", "manual_scores"),
        pk=attempt_id,
    )
    return course, project, attempt


def _version_for_request(project: CodeProject, attempt: CodeAttempt, raw: Any) -> ProjectVersion:
    """Resolve ``?version=<n>`` for staff results; default = current."""
    if raw in (None, ""):
        return results.results_version(project, attempt)
    try:
        number = int(raw)
    except (TypeError, ValueError):
        raise Http404 from None
    version = ProjectVersion.objects.filter(project=project, version=number).first()
    if version is None:
        raise Http404
    return version


# --- Staff views ---


class ProjectReleaseView(APIView):
    """GET release state; POST performs the permanent course-wide release."""

    serializer_class = ReleaseStateSerializer

    @extend_schema(responses={200: ReleaseStateSerializer})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        return Response(results.release_state_document(project))

    @extend_schema(responses={200: ReleaseStateSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        course, project, membership = _project(request, course_id, project_id)
        course_permissions.require_grade_release(course=course, membership=membership)
        results.release_project(project=project, actor=cast(User, request.user))
        project.refresh_from_db()
        return Response(results.release_state_document(project))


class StaffAttemptResultsView(APIView):
    """GET per-attempt results under one version (staff, full detail)."""

    serializer_class = StaffAttemptResultsSerializer

    @extend_schema(responses={200: StaffAttemptResultsSerializer})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        project, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        version = _version_for_request(project, attempt, request.query_params.get("version"))
        return Response(results.attempt_results_document(attempt, version))


class StaffAttemptFilesView(APIView):
    """GET the attempt's source files for the read-only IDE-like viewer.

    Staff (instructor + TA) only: bounded text members from the
    immutable stored archive that annotation offsets anchor to.
    """

    serializer_class = SourceFilesDocumentSerializer

    @extend_schema(responses={200: SourceFilesDocumentSerializer})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        return Response(results.archive_files_document(attempt))


class StaffRunOutputView(APIView):
    """GET the offloaded full result payload for one run (staff only).

    ``TestRun.details`` inlines bounded payloads; oversized results are
    stored in private storage under ``output_object_key``. This endpoint
    is the staff path to that output — students never reach it.
    """

    @extend_schema(responses={200: dict})
    def get(
        self, request: Request, course_id: str, project_id: int, attempt_id: int, run_id: int
    ) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        run = get_object_or_404(TestRun, pk=run_id, attempt=attempt)
        if not run.output_object_key:
            raise Http404
        try:
            payload = default_store.open(run.output_object_key).read()
        except (OSError, UnsafeObjectKeyError):
            raise Http404 from None
        try:
            return Response(json.loads(payload))
        except (ValueError, UnicodeDecodeError):
            raise Http404 from None


class StaffManualScoreListView(APIView):
    """GET the graded-version criteria merged with their ManualScores."""

    serializer_class = StaffCriterionScoreSerializer

    @extend_schema(responses={200: StaffCriterionScoreSerializer(many=True)})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        doc = results.attempt_results_document(attempt)
        return Response(doc["manual_criteria"])


class StaffManualScoreDetailView(APIView):
    """PUT upsert one criterion score; GET its audit history."""

    serializer_class = ManualScoreSerializer

    def _score_or_404(self, attempt: CodeAttempt, criterion_key: UUID) -> ManualScore | None:
        return (
            ManualScore.objects.filter(attempt=attempt, criterion_key=criterion_key)
            .select_related("graded_by", "last_grader")
            .first()
        )

    @extend_schema(responses={200: ManualScoreSerializer})
    def get(
        self,
        request: Request,
        course_id: str,
        project_id: int,
        attempt_id: int,
        criterion_key: UUID,
    ) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        score = self._score_or_404(attempt, criterion_key)
        if score is None:
            raise Http404
        return Response(results.manual_score_document(score))

    @extend_schema(request=ManualScoreUpsertSerializer, responses={200: ManualScoreSerializer})
    def put(
        self,
        request: Request,
        course_id: str,
        project_id: int,
        attempt_id: int,
        criterion_key: UUID,
    ) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        serializer = ManualScoreUpsertSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        score = results.upsert_manual_score(
            attempt=attempt,
            actor=cast(User, request.user),
            criterion_key=criterion_key,
            score=data["score"],
            comment=data["comment"],
            expected_revision=data["expected_revision"],
        )
        score = ManualScore.objects.select_related("graded_by", "last_grader").get(pk=score.pk)
        return Response(results.manual_score_document(score))


class StaffManualScoreHistoryView(APIView):
    """GET the append-only audit trail for one criterion score."""

    serializer_class = ManualScoreEntrySerializer

    @extend_schema(responses={200: ManualScoreEntrySerializer(many=True)})
    def get(
        self,
        request: Request,
        course_id: str,
        project_id: int,
        attempt_id: int,
        criterion_key: UUID,
    ) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        score = get_object_or_404(
            ManualScore.objects.select_related("graded_by", "last_grader"),
            attempt=attempt,
            criterion_key=criterion_key,
        )
        return Response(results.manual_score_history(score))


class StaffAnnotationListCreateView(APIView):
    """GET all annotations on an attempt; POST a new one (staff)."""

    serializer_class = AnnotationSerializer

    @extend_schema(responses={200: AnnotationSerializer(many=True)})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        annotations = (
            SourceAnnotation.objects.filter(attempt=attempt)
            .select_related("author")
            .order_by("file_path", "start_offset", "id")
        )
        return Response([results.annotation_document(a, staff=True) for a in annotations])

    @extend_schema(request=AnnotationCreateSerializer, responses={201: AnnotationSerializer})
    def post(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        serializer = AnnotationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        annotation = results.create_annotation(
            attempt=attempt,
            actor=cast(User, request.user),
            file_path=data["file_path"],
            start_offset=data["start_offset"],
            end_offset=data["end_offset"],
            body=data["body"],
        )
        annotation = SourceAnnotation.objects.select_related("author").get(pk=annotation.pk)
        return Response(
            results.annotation_document(annotation, staff=True),
            status=status.HTTP_201_CREATED,
        )


class StaffAnnotationDetailView(APIView):
    """GET/PATCH/DELETE one annotation; edits/deletes are author-only."""

    serializer_class = AnnotationSerializer

    def _annotation(
        self, request: Request, course_id: str, project_id: int, attempt_id: int, annotation_id: int
    ) -> SourceAnnotation:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        return get_object_or_404(
            SourceAnnotation.objects.select_related("author"),
            pk=annotation_id,
            attempt=attempt,
        )

    @extend_schema(responses={200: AnnotationSerializer})
    def get(
        self,
        request: Request,
        course_id: str,
        project_id: int,
        attempt_id: int,
        annotation_id: int,
    ) -> Response:
        annotation = self._annotation(request, course_id, project_id, attempt_id, annotation_id)
        return Response(results.annotation_document(annotation, staff=True))

    @extend_schema(request=AnnotationUpdateSerializer, responses={200: AnnotationSerializer})
    def patch(
        self,
        request: Request,
        course_id: str,
        project_id: int,
        attempt_id: int,
        annotation_id: int,
    ) -> Response:
        annotation = self._annotation(request, course_id, project_id, attempt_id, annotation_id)
        serializer = AnnotationUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        has_start = "start_offset" in data
        has_end = "end_offset" in data
        if has_start != has_end:
            raise exceptions.ValidationError(
                {"detail": "start_offset and end_offset must be supplied together."}
            )
        if "body" not in data and not has_start:
            raise exceptions.ValidationError({"detail": "Nothing to update."})
        annotation = results.update_annotation(
            annotation=annotation,
            actor=cast(User, request.user),
            expected_revision=data["expected_revision"],
            body=data.get("body"),
            start_offset=data.get("start_offset"),
            end_offset=data.get("end_offset"),
            body_set="body" in data,
            range_set=has_start,
        )
        annotation = SourceAnnotation.objects.select_related("author").get(pk=annotation.pk)
        return Response(results.annotation_document(annotation, staff=True))

    @extend_schema(request=RevisionOnlySerializer, responses={200: AnnotationSerializer})
    def delete(
        self,
        request: Request,
        course_id: str,
        project_id: int,
        attempt_id: int,
        annotation_id: int,
    ) -> Response:
        annotation = self._annotation(request, course_id, project_id, attempt_id, annotation_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        expected = data.get("expected_revision")
        if expected is None:
            raise exceptions.ValidationError({"expected_revision": "This field is required."})
        annotation = results.delete_annotation(
            annotation=annotation,
            actor=cast(User, request.user),
            expected_revision=expected,
        )
        annotation = SourceAnnotation.objects.select_related("author").get(pk=annotation.pk)
        return Response(results.annotation_document(annotation, staff=True))


class StaffAnnotationHistoryView(APIView):
    """GET the append-only audit trail for one annotation."""

    serializer_class = AnnotationEntrySerializer

    @extend_schema(responses={200: AnnotationEntrySerializer(many=True)})
    def get(
        self,
        request: Request,
        course_id: str,
        project_id: int,
        attempt_id: int,
        annotation_id: int,
    ) -> Response:
        _project_obj, attempt = _staff_attempt(request, course_id, project_id, attempt_id)
        annotation = get_object_or_404(SourceAnnotation, pk=annotation_id, attempt=attempt)
        return Response(results.annotation_history(annotation))


# --- Learner views ---


class LearnerAttemptFilesView(APIView):
    """GET own attempt's source files post-release (own attempts only)."""

    serializer_class = SourceFilesDocumentSerializer

    @extend_schema(responses={200: SourceFilesDocumentSerializer})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _course, _project_obj, attempt = _learner_attempt(
            request, course_id, project_id, attempt_id
        )
        return Response(results.archive_files_document(attempt))


class LearnerAttemptResultsView(APIView):
    """GET own attempt's visibility-filtered results.

    Available before release (automated outcomes + automated total
    only); release adds manual scores, combined totals, and the
    best-attempt marker (ADR 0046).
    """

    serializer_class = StudentAttemptResultsSerializer

    @extend_schema(responses={200: StudentAttemptResultsSerializer})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _course, project, attempt = _learner_attempt(
            request, course_id, project_id, attempt_id, require_release=False
        )
        released = results.is_released(project)
        doc = results.student_results_document(attempt, released=released)
        if released:
            # P19-02: embed per-item dispute status/notes on the grade view.
            from apps.projects import regrade_requests_api

            doc = regrade_requests_api.annotate_learner_results(doc, attempt)
            # P17-02: mark the learner's currently selected (best)
            # attempt so the UI can badge it; selection stays
            # unresolved while relevant regrades are pending
            # (selected_attempt_id None for everyone).
            from apps.projects import selection

            doc["selected_attempt_id"] = selection.selected_attempt_id_for(attempt)
        else:
            # The contract marks per-item ``regrade_requests`` as always
            # present: pre-release entries carry empty lists. Filing is
            # release-gated, and even if staff later unrelease a project
            # with live disputes, the empty placeholder keeps dispute
            # state from leaking before release (same gate as
            # annotations).
            for entry in doc.get("tests") or []:
                entry["regrade_requests"] = []
            for entry in doc.get("manual") or []:
                entry["regrade_requests"] = []
        return Response(doc)


class LearnerAttemptAnnotationsView(APIView):
    """GET own attempt's post-release annotations (non-deleted only)."""

    serializer_class = StudentAnnotationSerializer

    @extend_schema(responses={200: StudentAnnotationSerializer(many=True)})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _course, _project_obj, attempt = _learner_attempt(
            request, course_id, project_id, attempt_id
        )
        annotations = attempt.annotations.filter(deleted_at__isnull=True).order_by(
            "file_path", "start_offset", "id"
        )
        return Response(
            [
                {
                    "id": a.id,
                    "file_path": a.file_path,
                    "start_offset": a.start_offset,
                    "end_offset": a.end_offset,
                    "body": a.body,
                    "created_at": a.created_at,
                    "updated_at": a.updated_at,
                }
                for a in annotations
            ]
        )
