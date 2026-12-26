"""Assignment outline API (P04-01).

Reads are open to any course member (instructors and TAs both need the
outline for grading); outline/rubric mutations are instructor-only — TAs grade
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
from apps.assignments.models import Question, RubricEntry
from apps.courses import grading_setup, regrade_windows
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment
from apps.pdfassignments import services as pdf_services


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
        "revision": (
            publication.active_revision.revision
            if publication and publication.active_revision
            else None
        ),
        "grading_started": assignment.grading_started_at is not None,
        "lms_linked": assignment.lms_linked,
        "supports_answer_groups": pdf_services.supports_answer_groups(assignment),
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
    rubric_ready = serializers.BooleanField(allow_null=True, read_only=True)


class OutlineSummarySerializer(serializers.Serializer[dict[str, Any]]):
    leaf_total = serializers.CharField(read_only=True)
    leaf_count = serializers.IntegerField(read_only=True)
    question_count = serializers.IntegerField(read_only=True)
    points_possible = serializers.CharField(allow_null=True, read_only=True)
    points_match = serializers.BooleanField(read_only=True)
    publish_blockers = serializers.ListField(child=serializers.CharField(), read_only=True)


class OutlineSerializer(serializers.Serializer[dict[str, Any]]):
    questions = OutlineQuestionSerializer(many=True, read_only=True)
    summary = OutlineSummarySerializer(read_only=True)
    published_at = serializers.DateTimeField(allow_null=True, read_only=True)
    published_by_email = serializers.CharField(allow_null=True, read_only=True)
    revision = serializers.IntegerField(allow_null=True, read_only=True)
    grading_started = serializers.BooleanField(read_only=True)
    lms_linked = serializers.BooleanField(read_only=True)
    supports_answer_groups = serializers.BooleanField(read_only=True)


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
        grading_setup.require_grading_setup_editor(
            membership=membership, course=_course, assignment=assignment
        )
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
        grading_setup.require_grading_setup_editor(
            membership=membership, course=_course, assignment=assignment
        )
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
    """POST publishes / DELETE unpublishes grading setup (policy-gated staff).

    Publishing validates the whole assignment — leaf structure,
    per-leaf points, rubric/manual readiness on every leaf, and exact
    LMS-total agreement — then appends an immutable configuration
    revision (P05-03, ADR 0029). While published, outline mutations are
    locked until unpublish; unpublish is refused once grading exists
    (P06-02 wires the check).
    """

    serializer_class = OutlineSerializer

    def _assignment(self, request: Request, course_id: str, assignment_id: int) -> Assignment:
        _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        grading_setup.require_grading_setup_editor(
            membership=membership, course=_course, assignment=assignment
        )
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


# --- Assignment regrade-request window ---


class AssignmentRegradeWindowSerializer(serializers.Serializer[dict[str, Any]]):
    """Assignment-level regrade window override plus the live course default."""

    regrade_request_window_days = serializers.IntegerField(allow_null=True, read_only=True)
    regrade_request_window_unlimited = serializers.BooleanField(read_only=True)
    course_regrade_request_window_days = serializers.IntegerField(read_only=True)
    course_regrade_request_window_unlimited = serializers.BooleanField(read_only=True)
    effective_kind = serializers.CharField(read_only=True)
    effective_days = serializers.IntegerField(allow_null=True, read_only=True)
    points_possible = serializers.CharField(read_only=True)
    lms_linked = serializers.BooleanField(read_only=True)


class AssignmentRegradeWindowUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    regrade_request_window_days = serializers.IntegerField(
        min_value=0, allow_null=True, required=False
    )
    regrade_request_window_unlimited = serializers.BooleanField(required=False)
    points_possible = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)


def _regrade_window_document(course: Course, assignment: Assignment) -> dict[str, Any]:
    policy = regrade_windows.effective_policy(
        course=course,
        override_unlimited=assignment.regrade_request_window_unlimited,
        override_days=assignment.regrade_request_window_days,
    )
    return {
        "regrade_request_window_days": assignment.regrade_request_window_days,
        "regrade_request_window_unlimited": assignment.regrade_request_window_unlimited,
        "course_regrade_request_window_days": course.regrade_request_window_days,
        "course_regrade_request_window_unlimited": course.regrade_request_window_unlimited,
        "effective_kind": policy.kind,
        "effective_days": policy.days,
        "points_possible": str(assignment.points_possible),
        "lms_linked": assignment.lms_linked,
    }


class AssignmentRegradeWindowView(APIView):
    """GET/PATCH the exam/assignment regrade-request window override."""

    serializer_class = AssignmentRegradeWindowSerializer

    @extend_schema(responses={200: AssignmentRegradeWindowSerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        course, assignment, _membership = _course_assignment(request, course_id, assignment_id)
        return Response(_regrade_window_document(course, assignment))

    @extend_schema(
        request=AssignmentRegradeWindowUpdateSerializer,
        responses={200: AssignmentRegradeWindowSerializer},
    )
    def patch(self, request: Request, course_id: str, assignment_id: int) -> Response:
        course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        if membership.role not in (CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA):
            raise exceptions.PermissionDenied(
                "Only course instructors and TAs can edit assignment settings."
            )
        serializer = AssignmentRegradeWindowUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        if "points_possible" in data:
            grading_setup.require_local_max_points_editor(
                membership=membership, course=course, assignment=assignment
            )
        services.update_assignment_regrade_window(
            assignment=assignment,
            regrade_request_window_days=data.get("regrade_request_window_days"),
            regrade_request_window_days_set="regrade_request_window_days" in data,
            regrade_request_window_unlimited=data.get("regrade_request_window_unlimited"),
            regrade_request_window_unlimited_set=("regrade_request_window_unlimited" in data),
            points_possible=data.get("points_possible"),
            points_possible_set="points_possible" in data,
        )
        assignment.refresh_from_db()
        return Response(_regrade_window_document(course, assignment))


# --- Assignment grading-setup authoring policy ---


class AssignmentGradingSetupPolicySerializer(serializers.Serializer[dict[str, Any]]):
    """Assignment authoring-policy override, course default, and caller capability."""

    grading_setup_edit_policy = serializers.ChoiceField(
        choices=grading_setup.POLICY_CHOICES, allow_null=True, read_only=True
    )
    course_grading_setup_edit_policy = serializers.ChoiceField(
        choices=grading_setup.POLICY_CHOICES, read_only=True
    )
    effective_grading_setup_edit_policy = serializers.ChoiceField(
        choices=grading_setup.POLICY_CHOICES, read_only=True
    )
    can_edit_grading_setup = serializers.BooleanField(read_only=True)


class AssignmentGradingSetupPolicyUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    """Instructor-only assignment override write; null restores inheritance."""

    grading_setup_edit_policy = serializers.ChoiceField(
        choices=grading_setup.POLICY_CHOICES, allow_null=True, required=False
    )


def _grading_setup_policy_document(
    course: Course, assignment: Assignment, membership: CourseMember
) -> dict[str, Any]:
    return {
        "grading_setup_edit_policy": assignment.grading_setup_edit_policy,
        "course_grading_setup_edit_policy": course.grading_setup_edit_policy,
        "effective_grading_setup_edit_policy": grading_setup.effective_policy(
            course=course, assignment=assignment
        ),
        "can_edit_grading_setup": grading_setup.can_edit_grading_setup(
            membership=membership, course=course, assignment=assignment
        ),
    }


class AssignmentGradingSetupPolicyView(APIView):
    """GET the effective authoring policy (any member); PATCH override (instructor only)."""

    serializer_class = AssignmentGradingSetupPolicySerializer

    @extend_schema(responses={200: AssignmentGradingSetupPolicySerializer})
    def get(self, request: Request, course_id: str, assignment_id: int) -> Response:
        course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        return Response(_grading_setup_policy_document(course, assignment, membership))

    @extend_schema(
        request=AssignmentGradingSetupPolicyUpdateSerializer,
        responses={200: AssignmentGradingSetupPolicySerializer},
    )
    def patch(self, request: Request, course_id: str, assignment_id: int) -> Response:
        course, assignment, membership = _course_assignment(request, course_id, assignment_id)
        if membership.role != CourseMember.Role.INSTRUCTOR:
            raise exceptions.PermissionDenied(
                "Only course instructors can change the grading-setup editing policy."
            )
        serializer = AssignmentGradingSetupPolicyUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_assignment_grading_setup_edit_policy(
            assignment=assignment,
            policy=data.get("grading_setup_edit_policy"),
            policy_set="grading_setup_edit_policy" in data,
        )
        assignment.refresh_from_db()
        return Response(_grading_setup_policy_document(course, assignment, membership))


# --- Rubric configuration API (P05-01) ---


class RubricEntrySerializer(serializers.Serializer[dict[str, Any]]):
    """Flat rubric node in depth-first order; points are decimal strings."""

    id = serializers.IntegerField(read_only=True)
    parent_id = serializers.IntegerField(allow_null=True, read_only=True)
    kind = serializers.ChoiceField(choices=RubricEntry.Kind.choices, read_only=True)
    title = serializers.CharField(read_only=True)
    description = serializers.CharField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    position = serializers.IntegerField(read_only=True)
    depth = serializers.IntegerField(read_only=True)


class RubricSerializer(serializers.Serializer[dict[str, Any]]):
    scoring_mode = serializers.ChoiceField(
        choices=("additive", "deductive", "manual"), read_only=True
    )
    manual_base = serializers.CharField(allow_null=True, read_only=True)
    allow_negative = serializers.BooleanField(read_only=True)
    allow_over_max = serializers.BooleanField(read_only=True)
    ready = serializers.BooleanField(read_only=True)
    entries = RubricEntrySerializer(many=True, read_only=True)


class RubricConfigUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    scoring_mode = serializers.ChoiceField(
        choices=("additive", "deductive", "manual"), required=False
    )
    manual_base = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    allow_negative = serializers.BooleanField(required=False)
    allow_over_max = serializers.BooleanField(required=False)


class RubricEntryCreateSerializer(serializers.Serializer[dict[str, Any]]):
    kind = serializers.ChoiceField(choices=RubricEntry.Kind.choices)
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(allow_blank=True, required=False, default="")
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    parent_id = serializers.IntegerField(allow_null=True, required=False)
    position = serializers.IntegerField(min_value=0, required=False)


class RubricEntryUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    title = serializers.CharField(max_length=200, required=False)
    description = serializers.CharField(allow_blank=True, required=False)
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    parent_id = serializers.IntegerField(allow_null=True, required=False)
    position = serializers.IntegerField(min_value=0, required=False)


class RubricCopySerializer(serializers.Serializer[dict[str, Any]]):
    """Source rubric location; the source course must be member-readable."""

    source_course_id = serializers.IntegerField()
    source_assignment_id = serializers.IntegerField()
    source_question_id = serializers.IntegerField()


def _leaf_question(
    request: Request, course_id: str, assignment_id: int, question_id: int
) -> tuple[Assignment, Question, CourseMember]:
    """Resolve a leaf question; rubric config exists on leaves only."""
    _course, assignment, membership = _course_assignment(request, course_id, assignment_id)
    question = get_object_or_404(Question, pk=question_id, assignment=assignment)
    if Question.objects.filter(parent=question).exists():
        raise exceptions.ValidationError(
            {"detail": "Only leaf questions have rubric configuration."}
        )
    return assignment, question, membership


class RubricView(APIView):
    """GET/PATCH a leaf's rubric configuration (member read, instructor write)."""

    serializer_class = RubricSerializer

    @extend_schema(responses={200: RubricSerializer})
    def get(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _assignment, question, _membership = _leaf_question(
            request, course_id, assignment_id, question_id
        )
        return Response(services.rubric_document(question))

    @extend_schema(request=RubricConfigUpdateSerializer, responses={200: RubricSerializer})
    def patch(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _assignment, question, membership = _leaf_question(
            request, course_id, assignment_id, question_id
        )
        grading_setup.require_grading_setup_editor(
            membership=membership, course=_assignment.course, assignment=_assignment
        )
        serializer = RubricConfigUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_rubric_config(
            question=question,
            scoring_mode=data.get("scoring_mode"),
            scoring_mode_set="scoring_mode" in data,
            manual_base=data.get("manual_base"),
            manual_base_set="manual_base" in data,
            allow_negative=data.get("allow_negative"),
            allow_over_max=data.get("allow_over_max"),
        )
        return Response(services.rubric_document(question))


class _RubricEntryScopedMixin:
    """Resolve ``entry_id`` inside the URL's question scope (instructor only)."""

    def _entry(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        question_id: int,
        entry_id: int,
    ) -> tuple[Assignment, RubricEntry]:
        assignment, question, membership = _leaf_question(
            request, course_id, assignment_id, question_id
        )
        grading_setup.require_grading_setup_editor(
            membership=membership, course=assignment.course, assignment=assignment
        )
        entry = get_object_or_404(RubricEntry, pk=entry_id, question=question)
        return assignment, entry


class RubricEntryCreateView(APIView):
    """POST a new rubric item/group on a leaf (instructor only)."""

    serializer_class = RubricEntryCreateSerializer

    @extend_schema(request=RubricEntryCreateSerializer, responses={201: RubricSerializer})
    def post(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _assignment, question, membership = _leaf_question(
            request, course_id, assignment_id, question_id
        )
        grading_setup.require_grading_setup_editor(
            membership=membership, course=_assignment.course, assignment=_assignment
        )
        serializer = RubricEntryCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.create_rubric_entry(
            question=question,
            kind=data["kind"],
            title=data["title"],
            description=data.get("description", ""),
            points=data.get("points"),
            parent_id=data.get("parent_id"),
            position=data.get("position"),
        )
        return Response(services.rubric_document(question), status=status.HTTP_201_CREATED)


class RubricEntryDetailView(_RubricEntryScopedMixin, APIView):
    """PATCH/DELETE one rubric entry (instructor only)."""

    serializer_class = RubricEntryUpdateSerializer

    @extend_schema(request=RubricEntryUpdateSerializer, responses={200: RubricSerializer})
    def patch(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        question_id: int,
        entry_id: int,
    ) -> Response:
        _assignment, entry = self._entry(request, course_id, assignment_id, question_id, entry_id)
        serializer = RubricEntryUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_rubric_entry(
            entry=entry,
            title=data.get("title"),
            description=data.get("description"),
            points=data.get("points"),
            points_set="points" in data,
            parent_id=data.get("parent_id"),
            parent_set="parent_id" in data,
            position=data.get("position"),
            position_set="position" in data,
        )
        return Response(services.rubric_document(entry.question))

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="confirm_subtree",
                type=bool,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Set true to confirm deleting a group's items with it; "
                    "required when the entry has children."
                ),
            )
        ],
        responses={200: RubricSerializer},
    )
    def delete(
        self,
        request: Request,
        course_id: str,
        assignment_id: int,
        question_id: int,
        entry_id: int,
    ) -> Response:
        _assignment, entry = self._entry(request, course_id, assignment_id, question_id, entry_id)
        confirm = request.query_params.get("confirm_subtree") in ("true", "1")
        services.delete_rubric_entry(entry=entry, confirm_subtree=confirm)
        return Response(services.rubric_document(entry.question))


class RubricCopyView(APIView):
    """POST to replace a leaf's rubric with a copy of another leaf's (P05-02).

    The source course only needs membership (rubric reads are
    member-scoped); the target write is instructor-only and locked while
    published. Manual-mode questions on either side are rejected.
    """

    serializer_class = RubricCopySerializer

    @extend_schema(request=RubricCopySerializer, responses={200: RubricSerializer})
    def post(
        self, request: Request, course_id: str, assignment_id: int, question_id: int
    ) -> Response:
        _assignment, target, membership = _leaf_question(
            request, course_id, assignment_id, question_id
        )
        grading_setup.require_grading_setup_editor(
            membership=membership, course=_assignment.course, assignment=_assignment
        )
        serializer = RubricCopySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)

        source_course = get_object_or_404(Course, pk=data["source_course_id"])
        source_membership = course_services.membership_for(cast(User, request.user), source_course)
        if source_membership is None:
            raise Http404
        source_assignment = get_object_or_404(
            Assignment, pk=data["source_assignment_id"], course=source_course
        )
        source_question = get_object_or_404(
            Question, pk=data["source_question_id"], assignment=source_assignment
        )

        services.copy_rubric(target=target, source=source_question)
        return Response(services.rubric_document(target))
