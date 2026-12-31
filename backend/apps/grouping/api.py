"""Similar-answer grouping API (P12-02, PLAN.md Phase 12).

Every endpoint is course-scoped and restricted to instructors and TAs
(contract §6 / PLAN.md §5 "Answer groups"): per-question configuration,
run lifecycle (list/create/detail/cancel/retry), groups and memberships,
per-answer recognition evidence, and private answer-crop reads.

Manual group edits (merge/split/move/label/create/finalize/delete) are Phase 13
scope (P13-01): revision-checked, atomic, audited, and open to
instructors and TAs per contract §6/§7. Group grade propagation is
#134. Recognition
evidence (recognized text, crops) follows the same private,
course-authorized read rules as identity evidence — never exposed to
students or other courses.
"""

from typing import Any, ClassVar, cast

from django.db.models import QuerySet
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.exams.render import MAX_DPI
from apps.grading.api import GradingResultSerializer, _StrictSerializer
from apps.grouping import services
from apps.grouping.models import (
    AnswerGroup,
    AnswerGroupMember,
    AnswerGroupRun,
    AnswerKind,
    AnswerQuestionConfig,
    AnswerRecognition,
    AnswerStatus,
    CasePolicy,
)
from apps.jobs.api import JobSerializer
from apps.lms.models import Assignment
from apps.storage import default_store


def _course_assignment_analysis(
    request: Request, course_id: str, assignment_id: int
) -> tuple[Course, Assignment, CourseMember]:
    """Course + assignment + membership, restricted to grouping roles.

    Non-members (including students and other-course users) get 404;
    members whose role cannot analyze get 403.
    """
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    membership = course_services.membership_for(cast(User, request.user), course)
    if membership is None:
        raise Http404
    if membership.role not in services.ANALYSIS_ROLES:
        raise exceptions.PermissionDenied(
            "Only course instructors and TAs can access answer grouping."
        )
    assignment = get_object_or_404(Assignment, pk=assignment_id, course=course)
    return course, assignment, membership


def _question_for(assignment: Assignment, question_id: int) -> Question:
    """The leaf question on this assignment, or 404."""
    question = get_object_or_404(Question.objects.filter(assignment=assignment), pk=question_id)
    return services.leaf_question(assignment, question)


def _run_for(assignment: Assignment, run_id: int) -> AnswerGroupRun:
    return get_object_or_404(
        AnswerGroupRun.objects.select_related("job", "question", "assignment__course"),
        pk=run_id,
        assignment=assignment,
    )


# --- Serializers -------------------------------------------------------------


class AnswerQuestionConfigSerializer(serializers.Serializer[dict[str, Any]]):
    """Effective per-question configuration (defaults when unconfigured)."""

    id = serializers.IntegerField(allow_null=True)
    question_id = serializers.IntegerField()
    answer_kind = serializers.CharField()
    options = serializers.ListField(child=serializers.CharField())
    option_regions = serializers.ListField(child=serializers.DictField(), allow_empty=True)
    allow_multiple = serializers.BooleanField()
    case_policy = serializers.CharField()
    recognizer = serializers.CharField()
    revision = serializers.IntegerField()
    configured = serializers.BooleanField()
    updated_at = serializers.DateTimeField(allow_null=True)


class AnswerConfigUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """CAS-checked configuration update; absent fields keep current values."""

    expected_revision = serializers.IntegerField(min_value=0)
    answer_kind = serializers.ChoiceField(choices=AnswerKind.values, required=False)
    options = serializers.ListField(child=serializers.CharField(max_length=64), required=False)
    option_regions = serializers.ListField(child=serializers.DictField(), required=False)
    allow_multiple = serializers.BooleanField(required=False)
    case_policy = serializers.ChoiceField(choices=CasePolicy.values, required=False)


class AnswerGroupRunSerializer(serializers.ModelSerializer[AnswerGroupRun]):
    job = JobSerializer(read_only=True, allow_null=True)
    requested_by_email = serializers.CharField(
        source="requested_by.email", read_only=True, default=None
    )
    requested_by_name = serializers.SerializerMethodField()

    class Meta:
        model = AnswerGroupRun
        fields: ClassVar[list[str]] = [
            "id",
            "assignment_id",
            "question_id",
            "status",
            "pins",
            "engine",
            "engine_version",
            "total_answers",
            "processed_answers",
            "job",
            "stale",
            "stale_reason",
            "error",
            "requested_by_email",
            "requested_by_name",
            "created_at",
            "finished_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def get_requested_by_name(self, instance: AnswerGroupRun) -> str | None:
        if instance.requested_by is None:
            return None
        return instance.requested_by.get_full_name() or instance.requested_by.email


class AnswerGroupRunListSerializer(serializers.Serializer[dict[str, Any]]):
    results = AnswerGroupRunSerializer(many=True)


class AnswerGroupRunDetailSerializer(AnswerGroupRunSerializer):
    """Run detail adds the live staleness reasons (contract §5)."""

    stale_reasons = serializers.SerializerMethodField()

    class Meta(AnswerGroupRunSerializer.Meta):
        fields: ClassVar[list[str]] = [*AnswerGroupRunSerializer.Meta.fields, "stale_reasons"]

    def get_stale_reasons(self, instance: AnswerGroupRun) -> list[str]:
        return cast(list[str], self.context.get("stale_reasons", []))


class AnswerGroupMemberSerializer(serializers.ModelSerializer[AnswerGroupMember]):
    """One answer's membership; ids link into the grading workspace."""

    submission_id = serializers.IntegerField(
        source="submission_version.submission_id", read_only=True
    )
    student_name = serializers.CharField(
        source="submission_version.submission.display_name",
        read_only=True,
        default=None,
    )

    class Meta:
        model = AnswerGroupMember
        fields: ClassVar[list[str]] = [
            "id",
            "submission_version_id",
            "submission_id",
            "packet_id",
            "student_name",
            "origin",
            "position",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class AnswerGroupSerializer(serializers.ModelSerializer[AnswerGroup]):
    members = AnswerGroupMemberSerializer(many=True, read_only=True)

    class Meta:
        model = AnswerGroup
        fields: ClassVar[list[str]] = [
            "id",
            "origin",
            "machine_key",
            "label",
            "position",
            "finalized",
            "revision",
            "members",
            "created_at",
            "updated_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class AnswerRecognitionSerializer(serializers.ModelSerializer[AnswerRecognition]):
    """Per-answer accounting + recognition evidence (contract §3/§10).

    ``group_id``/``group_position`` come from the run's memberships so
    the client can place each answer without a second fetch.
    """

    submission_id = serializers.IntegerField(
        source="submission_version.submission_id", read_only=True
    )
    student_name = serializers.CharField(
        source="submission_version.submission.display_name",
        read_only=True,
        default=None,
    )
    has_crop = serializers.SerializerMethodField()
    group_id = serializers.SerializerMethodField()
    group_position = serializers.SerializerMethodField()

    class Meta:
        model = AnswerRecognition
        fields: ClassVar[list[str]] = [
            "id",
            "submission_version_id",
            "submission_id",
            "packet_id",
            "student_name",
            "status",
            "detail",
            "raw_text",
            "normalized_text",
            "comparison_key",
            "confidence",
            "engine",
            "engine_version",
            "page",
            "region",
            "has_crop",
            "group_id",
            "group_position",
            "created_at",
            "updated_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields

    def _membership(self, instance: AnswerRecognition) -> AnswerGroupMember | None:
        return cast(
            dict[int, AnswerGroupMember],
            self.context.get("memberships", {}),
        ).get(instance.submission_version_id)

    def get_has_crop(self, instance: AnswerRecognition) -> bool:
        return bool(instance.crop_object_key)

    def get_group_id(self, instance: AnswerRecognition) -> int | None:
        member = self._membership(instance)
        return member.group_id if member is not None else None

    def get_group_position(self, instance: AnswerRecognition) -> int | None:
        member = self._membership(instance)
        return member.position if member is not None else None


class AnswerGroupListSerializer(serializers.Serializer[dict[str, Any]]):
    results = AnswerGroupSerializer(many=True)


# --- Manual group edit payloads (P13-01) ---------------------------------------


class _ExpectedRevisionsField(serializers.DictField):
    """``{"<group_id>": <revision>}`` CAS map for multi-group edits."""

    child = serializers.IntegerField(min_value=1)


class AnswerGroupCreateSerializer(serializers.Serializer[dict[str, Any]]):
    """Create a manual group from answers not already grouped (§6)."""

    label = serializers.CharField(  # type: ignore[assignment]
        max_length=200, required=False, allow_blank=True, default=""
    )
    submission_version_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=False
    )


class AnswerGroupUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """CAS-checked label/finalize edit on one group."""

    expected_revision = serializers.IntegerField(min_value=1)
    label = serializers.CharField(  # type: ignore[assignment]
        max_length=200, required=False, allow_blank=True
    )
    finalized = serializers.BooleanField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "label" not in attrs and "finalized" not in attrs:
            raise serializers.ValidationError("Provide a label and/or finalized flag.")
        return attrs


class AnswerGroupDeleteSerializer(serializers.Serializer[dict[str, Any]]):
    """CAS-checked delete that returns members to ungrouped."""

    expected_revision = serializers.IntegerField(min_value=1)


class AnswerGroupMergeSerializer(serializers.Serializer[dict[str, Any]]):
    """Merge groups; every listed group needs its current revision."""

    group_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=False
    )
    expected_revisions = _ExpectedRevisionsField()
    label = serializers.CharField(  # type: ignore[assignment]
        max_length=200, required=False, allow_blank=True
    )

    def validate_group_ids(self, value: list[int]) -> list[int]:
        if len(set(value)) < 2:
            raise serializers.ValidationError("Select at least two distinct groups.")
        return value


class AnswerGroupSplitSerializer(serializers.Serializer[dict[str, Any]]):
    """Split selected members of one group into a new manual group."""

    expected_revision = serializers.IntegerField(min_value=1)
    submission_version_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=False
    )
    label = serializers.CharField(  # type: ignore[assignment]
        max_length=200, required=False, allow_blank=True, default=""
    )


class AnswerGroupMoveSerializer(serializers.Serializer[dict[str, Any]]):
    """Move one answer or a selected set into a group or back to ungrouped."""

    submission_version_id = serializers.IntegerField(min_value=1, required=False)
    submission_version_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False
    )
    target_group_id = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    expected_revisions = _ExpectedRevisionsField(required=False, default=dict)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        single = attrs.get("submission_version_id")
        multi = attrs.get("submission_version_ids") or []
        if (single is None) == (not multi):
            raise exceptions.ValidationError(
                "Provide exactly one of submission_version_id or submission_version_ids."
            )
        return attrs


class AnswerRecognitionListSerializer(serializers.Serializer[dict[str, Any]]):
    results = AnswerRecognitionSerializer(many=True)


# --- Group grading payloads (P13-02, contract §9) --------------------------------


class GradingGroupInfoSerializer(serializers.Serializer[dict[str, Any]]):
    """The group unit a grade applies to (no score lives here)."""

    id = serializers.IntegerField(read_only=True)
    label = serializers.CharField(read_only=True)  # type: ignore[assignment]
    origin = serializers.CharField(read_only=True)
    position = serializers.IntegerField(read_only=True)
    finalized = serializers.BooleanField(read_only=True)
    revision = serializers.IntegerField(read_only=True)


class GradingGroupMemberSerializer(serializers.Serializer[dict[str, Any]]):
    """One affected answer plus its current result (the write preview)."""

    submission_version_id = serializers.IntegerField(read_only=True)
    submission_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    result = GradingResultSerializer(read_only=True, allow_null=True)


class GradingGroupSerializer(serializers.Serializer[dict[str, Any]]):
    """A finalized group with members and their current results."""

    run_id = serializers.IntegerField(read_only=True)
    run_status = serializers.CharField(read_only=True)
    run_stale = serializers.BooleanField(read_only=True)
    run_stale_reason = serializers.CharField(read_only=True)
    group = GradingGroupInfoSerializer(read_only=True)
    member_count = serializers.IntegerField(read_only=True)
    members = GradingGroupMemberSerializer(many=True, read_only=True)


class GradingGroupListSerializer(serializers.Serializer[dict[str, Any]]):
    results = GradingGroupSerializer(many=True)


class GroupGradeApplySerializer(_StrictSerializer):
    """The group-level grade inputs; ``score`` and unknown keys rejected.

    The same candidate input set a per-answer save accepts — applied to
    every member through the standard save path (contract §9).
    """

    selected_item_ids = serializers.ListField(child=serializers.IntegerField(), required=False)
    manual_score = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    adjustment = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    comment = serializers.CharField(allow_blank=True, required=False)


class GroupGradeResponseSerializer(serializers.Serializer[dict[str, Any]]):
    """Apply response: per-member result documents via the save path."""

    group = GradingGroupInfoSerializer(read_only=True)
    member_count = serializers.IntegerField(read_only=True)
    results = GradingResultSerializer(many=True, read_only=True)


# --- Per-question configuration ------------------------------------------------


def _config_payload(config: AnswerQuestionConfig | None, question: Question) -> dict[str, Any]:
    """Serialized config body; effective defaults when unconfigured."""
    if config is None:
        return {
            "id": None,
            "question_id": question.pk,
            "answer_kind": "short_answer",
            "options": [],
            "option_regions": [],
            "allow_multiple": False,
            "case_policy": CasePolicy.FOLD.value,
            "recognizer": "rapidocr",
            "revision": 0,
            "configured": False,
            "updated_at": None,
        }
    return {
        "id": config.pk,
        "question_id": question.pk,
        "answer_kind": config.answer_kind,
        "options": list(config.options or []),
        "option_regions": list(config.option_regions or []),
        "allow_multiple": config.allow_multiple,
        "case_policy": config.case_policy,
        "recognizer": config.recognizer,
        "revision": config.revision,
        "configured": True,
        "updated_at": config.updated_at,
    }


class AnswerQuestionConfigView(APIView):
    """GET effective config; PUT CAS-checked update (instructor + TA)."""

    @extend_schema(responses={200: AnswerQuestionConfigSerializer})
    def get(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        question = _question_for(assignment, question_id)
        config = AnswerQuestionConfig.objects.filter(
            assignment=assignment, question=question
        ).first()
        return Response(AnswerQuestionConfigSerializer(_config_payload(config, question)).data)

    @extend_schema(
        request=AnswerConfigUpdateSerializer,
        responses={200: AnswerQuestionConfigSerializer},
    )
    def put(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        question = _question_for(assignment, question_id)
        serializer = AnswerConfigUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        config = services.update_config(
            assignment=assignment,
            question=question,
            actor=request.user,
            expected_revision=data["expected_revision"],
            answer_kind=data.get("answer_kind"),
            options=data.get("options"),
            option_regions=data.get("option_regions"),
            allow_multiple=data.get("allow_multiple"),
            case_policy=data.get("case_policy"),
        )
        return Response(AnswerQuestionConfigSerializer(_config_payload(config, question)).data)


class AnswerOptionRegionsDetectSerializer(serializers.Serializer[dict[str, Any]]):
    """Auto-detected option mark-region and identifier suggestions."""

    regions = serializers.ListField(child=serializers.DictField())
    options = serializers.ListField(child=serializers.CharField())
    detected_options = serializers.IntegerField()


class AnswerQuestionRegionPreviewView(APIView):
    """GET the marked question region rendered from the blank template.

    Backs the MC option-region editor: the instructor sees exactly the
    pixels the detector saw (template content only — never student
    data, contract §10). 400 when the question has no single marked
    region on the current template revision.
    """

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> HttpResponse:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        question = _question_for(assignment, question_id)
        _revision, _region, png = services.question_region_png(
            assignment=assignment, question=question, dpi=MAX_DPI
        )
        response = HttpResponse(png, content_type="image/png")
        response["Cache-Control"] = "private, max-age=3600"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class AnswerOptionRegionsDetectView(APIView):
    """POST auto-detect option regions and suggest option identifiers.

    Returns suggestions only — nothing is persisted; the instructor
    reviews/edits and saves via the config PUT (contract §8). Option
    identifiers come from OCR on the blank template's label strips when
    available, with generated placeholders filling any gaps.
    """

    @extend_schema(
        request=None,
        responses={200: AnswerOptionRegionsDetectSerializer},
    )
    def post(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        question = _question_for(assignment, question_id)
        return Response(
            services.detect_option_suggestions(assignment=assignment, question=question)
        )


# --- Runs ------------------------------------------------------------------------


class AnswerQuestionRunsView(APIView):
    """GET runs for (assignment, question); POST start a new analysis."""

    @extend_schema(responses={200: AnswerGroupRunListSerializer})
    def get(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        question = _question_for(assignment, question_id)
        runs = (
            AnswerGroupRun.objects.filter(assignment=assignment, question=question)
            .select_related("job", "requested_by")
            .order_by("-created_at", "-id")
        )
        return Response({"results": AnswerGroupRunSerializer(runs, many=True).data})

    @extend_schema(request=None, responses={201: AnswerGroupRunSerializer})
    def post(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        question = _question_for(assignment, question_id)
        run = services.start_analysis(assignment=assignment, question=question, actor=request.user)
        run = _run_for(assignment, run.pk)
        return Response(AnswerGroupRunSerializer(run).data, status=status.HTTP_201_CREATED)


class AnswerGroupRunDetailView(APIView):
    """GET one run with live staleness reasons and job progress."""

    @extend_schema(responses={200: AnswerGroupRunDetailSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int, run_id: int) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        reasons = services.compute_stale_reasons(run)
        if reasons and not run.stale:
            run.stale = True
            run.stale_reason = ",".join(reasons)[:500]
            run.save(update_fields=["stale", "stale_reason"])
        return Response(
            AnswerGroupRunDetailSerializer(
                run, context={"request": request, "stale_reasons": reasons}
            ).data
        )


class AnswerGroupRunCancelView(APIView):
    """POST cancel a queued/running run (409 once terminal)."""

    @extend_schema(request=None, responses={200: AnswerGroupRunSerializer})
    def post(self, request: Request, course_id: str, assignment_id: int, run_id: int) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = services.cancel_run(run=_run_for(assignment, run_id))
        return Response(AnswerGroupRunSerializer(_run_for(assignment, run.pk)).data)


class AnswerGroupRunRetryView(APIView):
    """POST retry a failed/cancelled run as a new pinned run (201)."""

    @extend_schema(request=None, responses={201: AnswerGroupRunSerializer})
    def post(self, request: Request, course_id: str, assignment_id: int, run_id: int) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        new_run = services.retry_run(run=run, actor=request.user)
        return Response(
            AnswerGroupRunSerializer(_run_for(assignment, new_run.pk)).data,
            status=status.HTTP_201_CREATED,
        )


# --- Groups and recognition evidence ---------------------------------------------


def _memberships_for(run: AnswerGroupRun) -> dict[int, AnswerGroupMember]:
    return {
        m.submission_version_id: m
        for m in AnswerGroupMember.objects.filter(run=run).select_related(
            "submission_version__submission__enrollment__student",
            "submission_version__submission__enrollment__course",
        )
    }


def _groups_queryset(run: AnswerGroupRun) -> QuerySet[AnswerGroup]:
    return (
        AnswerGroup.objects.filter(run=run)
        .prefetch_related(
            "members__submission_version__submission__enrollment__student",
            "members__submission_version__submission__enrollment__course",
        )
        .order_by("position", "id")
    )


def _groups_response(run: AnswerGroupRun, *, status_code: int = status.HTTP_200_OK) -> Response:
    """The run's full group list — the uniform mutation response body."""
    return Response(
        {"results": AnswerGroupSerializer(_groups_queryset(run), many=True).data},
        status=status_code,
    )


class AnswerGroupRunGroupsView(APIView):
    """GET the run's groups; POST create a manual group (P13-01)."""

    @extend_schema(responses={200: AnswerGroupListSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int, run_id: int) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        return Response({"results": AnswerGroupSerializer(_groups_queryset(run), many=True).data})

    @extend_schema(
        request=AnswerGroupCreateSerializer,
        responses={201: AnswerGroupListSerializer},
    )
    def post(self, request: Request, course_id: str, assignment_id: int, run_id: int) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        serializer = AnswerGroupCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services.create_manual_group(
            run=run,
            actor=request.user,
            submission_version_ids=data["submission_version_ids"],
            label=data.get("label", ""),
        )
        return _groups_response(run, status_code=status.HTTP_201_CREATED)


class AnswerGroupDetailView(APIView):
    """PATCH label/finalize or DELETE one group (CAS ``expected_revision``)."""

    @extend_schema(
        request=AnswerGroupUpdateSerializer,
        responses={200: AnswerGroupListSerializer, 409: None},
    )
    def patch(
        self, request: Request, course_id: str, assignment_id: int, run_id: int, group_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        serializer = AnswerGroupUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services.update_group(
            run=run,
            group_id=group_id,
            actor=request.user,
            expected_revision=data["expected_revision"],
            label=data.get("label"),
            finalized=data.get("finalized"),
        )
        return _groups_response(run)

    @extend_schema(
        request=AnswerGroupDeleteSerializer,
        responses={200: AnswerGroupListSerializer, 409: None},
    )
    def delete(
        self, request: Request, course_id: str, assignment_id: int, run_id: int, group_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        serializer = AnswerGroupDeleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        services.delete_group(
            run=run,
            group_id=group_id,
            actor=request.user,
            expected_revision=serializer.validated_data["expected_revision"],
        )
        return _groups_response(run)


class AnswerGroupMergeView(APIView):
    """POST merge two or more groups into one (revision-checked)."""

    @extend_schema(
        request=AnswerGroupMergeSerializer,
        responses={200: AnswerGroupListSerializer, 409: None},
    )
    def post(self, request: Request, course_id: str, assignment_id: int, run_id: int) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        serializer = AnswerGroupMergeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services.merge_groups(
            run=run,
            actor=request.user,
            group_ids=data["group_ids"],
            expected_revisions=services.parse_expected_revisions(data.get("expected_revisions")),
            label=data.get("label"),
        )
        return _groups_response(run)


class AnswerGroupSplitView(APIView):
    """POST split selected members of a group into a new manual group."""

    @extend_schema(
        request=AnswerGroupSplitSerializer,
        responses={200: AnswerGroupListSerializer, 409: None},
    )
    def post(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        run_id: int,
        group_id: int,
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        serializer = AnswerGroupSplitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        services.split_group(
            run=run,
            group_id=group_id,
            actor=request.user,
            expected_revision=data["expected_revision"],
            member_version_ids=data["submission_version_ids"],
            label=data.get("label", ""),
        )
        return _groups_response(run)


class AnswerGroupMoveView(APIView):
    """POST move one answer between groups or back to ungrouped."""

    @extend_schema(
        request=AnswerGroupMoveSerializer,
        responses={200: AnswerGroupListSerializer, 409: None},
    )
    def post(self, request: Request, course_id: str, assignment_id: int, run_id: int) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        serializer = AnswerGroupMoveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if data.get("submission_version_ids"):
            services.move_answers(
                run=run,
                actor=request.user,
                submission_version_ids=data["submission_version_ids"],
                target_group_id=data.get("target_group_id"),
                expected_revisions=services.parse_expected_revisions(
                    data.get("expected_revisions")
                ),
            )
        else:
            services.move_answer(
                run=run,
                actor=request.user,
                submission_version_id=data["submission_version_id"],
                target_group_id=data.get("target_group_id"),
                expected_revisions=services.parse_expected_revisions(
                    data.get("expected_revisions")
                ),
            )
        return _groups_response(run)


class AnswerGroupRunAnswersView(APIView):
    """GET per-answer recognition evidence for a run.

    Optional ``?status=<answer status>`` filter; every eligible answer
    appears exactly once across the six states (contract §3).
    """

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "status",
                str,
                OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Filter by answer status "
                    "(grouped/ungrouped/blank/unreadable/unsupported/failed)."
                ),
            )
        ],
        responses={200: AnswerRecognitionListSerializer},
    )
    def get(self, request: Request, course_id: str, assignment_id: int, run_id: int) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        recognitions = (
            AnswerRecognition.objects.filter(run=run)
            .select_related(
                "submission_version__submission__enrollment__student",
                "submission_version__submission__enrollment__course",
                "packet",
            )
            .order_by("id")
        )
        status_filter = request.query_params.get("status")
        if status_filter:
            if status_filter not in AnswerStatus.values:
                raise exceptions.ValidationError({"status": "Unknown answer status."})
            recognitions = recognitions.filter(status=status_filter)
        memberships = _memberships_for(run)
        return Response(
            {
                "results": AnswerRecognitionSerializer(
                    recognitions,
                    many=True,
                    context={"request": request, "memberships": memberships},
                ).data
            }
        )


# --- Group grading (P13-02, contract §9) -----------------------------------------


class AnswerQuestionGradingGroupsView(APIView):
    """GET finalized groups for a leaf question, newest run first.

    The grading workspace's group surface: each entry lists the group's
    members with their current per-answer results — the affected-answers
    preview. ``?version_id=`` narrows to the group containing that
    answer. Only ``finalized`` groups appear; ungrouped answers grade
    individually through the normal result endpoints.
    """

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "version_id",
                int,
                OpenApiParameter.QUERY,
                required=False,
                description="Only return the group containing this submission version.",
            )
        ],
        responses={200: GradingGroupListSerializer},
    )
    def get(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        question = _question_for(assignment, question_id)
        raw_version = request.query_params.get("version_id")
        version_id: int | None = None
        if raw_version is not None:
            try:
                version_id = int(raw_version)
            except ValueError:
                raise exceptions.ValidationError({"version_id": "Must be an integer."}) from None
        payloads = services.finalized_grading_groups(
            assignment=assignment, question=question, version_id=version_id
        )
        return Response(GradingGroupListSerializer({"results": payloads}).data)


class AnswerGroupGradePreviewView(APIView):
    """GET the affected-answers preview for one finalized group."""

    @extend_schema(responses={200: GradingGroupSerializer})
    def get(
        self, request: Request, course_id: str, assignment_id: int, run_id: int, group_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        payload = services.group_grade_preview(run=run, group_id=group_id)
        return Response(GradingGroupSerializer(payload).data)


class AnswerGroupGradeView(APIView):
    """POST apply one grade to every member of a finalized group.

    Each member's ``GradingResult`` + audit entries are written through
    the standard transactional save path, except a member whose locked
    result already exactly matches the applied inputs and recomputed
    score is returned unchanged without a duplicate no-op audit entry.
    The whole apply is atomic — an ineligible member or a lost revision
    race rolls everything back.
    """

    @extend_schema(
        request=GroupGradeApplySerializer,
        responses={200: GroupGradeResponseSerializer, 409: None},
    )
    def post(
        self, request: Request, course_id: str, assignment_id: int, run_id: int, group_id: int
    ) -> Response:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        serializer = GroupGradeApplySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        payload = services.apply_group_grade(
            run=run,
            group_id=group_id,
            actor=request.user,
            selected_item_ids=data.get("selected_item_ids") or [],
            manual_score=data.get("manual_score"),
            adjustment=data.get("adjustment"),
            comment=data.get("comment", ""),
        )
        return Response(GroupGradeResponseSerializer(payload).data)


class AnswerCropView(APIView):
    """GET one answer's stored crop PNG (private, course-authorized).

    Serves the same private-storage evidence the pipeline produced —
    never identity crops (contract §10). 404 when the answer has no
    stored crop (blank/failed/unsupported outcomes may lack one).

    ``?ink=enhance`` serves the student-ink enhanced variant stored
    alongside the plain crop when the run produced one; runs processed
    before enhanced crops were stored fall back to the plain bytes.
    """

    @extend_schema(
        parameters=[OpenApiParameter("ink", str, OpenApiParameter.QUERY, required=False)],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(
        self, request: Request, course_id: str, assignment_id: int, run_id: int, version_id: int
    ) -> HttpResponse:
        _course, assignment, _membership = _course_assignment_analysis(
            request, course_id, assignment_id
        )
        run = _run_for(assignment, run_id)
        recognition = get_object_or_404(
            AnswerRecognition.objects.filter(run=run),
            submission_version_id=version_id,
        )
        if not recognition.crop_object_key:
            raise Http404
        ink = request.query_params.get("ink", "")
        if ink not in ("", "enhance"):
            raise exceptions.ValidationError({"ink": "Must be 'enhance' or omitted."})
        key = recognition.crop_object_key
        if ink == "enhance":
            ink_key = services.answer_ink_crop_key(key)
            if default_store.exists(ink_key):
                key = ink_key
        try:
            data = default_store.open(key).read()
        except Exception:
            raise Http404 from None
        response = HttpResponse(data, content_type="image/png")
        response["Cache-Control"] = "private, max-age=31536000, immutable"
        response["X-Content-Type-Options"] = "nosniff"
        return response
