"""PDF-assignment API (P20-01).

Every endpoint requires course membership; non-members — including
approved learners, who hold no ``CourseMember`` row (ADR 0038/0045) —
get the same 404 as unrelated users. This domain deliberately grants
instructors *and* TAs configuration rights (the M5 broadening,
ADR 0073); exam setup/membership/export permissions are unchanged.
Learner-facing PDF-assignment surfaces arrive in later phases.

Mutations return the fresh document so the editor never reconciles a
partial response. ``expected_revision`` is a compare-and-swap guard:
a stale value returns 409 with the current ``revision``.
"""

from typing import Any, cast

from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import grading_setup
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, Submission
from apps.pdfassignments import services
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentGroupMember,
    SubmissionFormat,
)
from apps.penalties import services as penalties_services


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


def _pdf(
    request: Request, course_id: str, pdf_id: int
) -> tuple[Course, PdfAssignment, CourseMember]:
    course, membership = _course_and_member(request, course_id)
    pdf = get_object_or_404(
        PdfAssignment.objects.select_related("assignment", "course"),
        pk=pdf_id,
        course=course,
    )
    return course, pdf, membership


# --- Serializers ---


class PdfAssignmentSerializer(serializers.Serializer[dict[str, Any]]):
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
    group_submissions = serializers.BooleanField(read_only=True)
    group_max_size = serializers.IntegerField(allow_null=True, read_only=True)
    regrade_request_window_days = serializers.IntegerField(allow_null=True, read_only=True)
    regrade_request_window_unlimited = serializers.BooleanField(read_only=True)
    allow_late_submissions = serializers.BooleanField(read_only=True)
    late_cutoff_at = serializers.DateTimeField(allow_null=True, read_only=True)
    late_penalty = serializers.JSONField(read_only=True)
    late_acceptance_deadline = serializers.DateTimeField(allow_null=True, read_only=True)
    description = serializers.CharField(read_only=True)
    submission_format = serializers.ChoiceField(choices=SubmissionFormat.choices, read_only=True)
    state = serializers.ChoiceField(choices=PdfAssignment.State.choices, read_only=True)
    revision = serializers.IntegerField(read_only=True)
    can_delete = serializers.BooleanField(read_only=True)
    can_unpublish = serializers.BooleanField(read_only=True)


class PdfAssignmentListItemSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    assignment_name = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    effective_due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    group_submissions = serializers.BooleanField(read_only=True)
    group_max_size = serializers.IntegerField(allow_null=True, read_only=True)
    state = serializers.ChoiceField(choices=PdfAssignment.State.choices, read_only=True)
    revision = serializers.IntegerField(read_only=True)
    published = serializers.BooleanField(read_only=True)
    submitted_count = serializers.IntegerField(read_only=True)
    enrolled_count = serializers.IntegerField(read_only=True)


class _PdfFieldsMixin(serializers.Serializer[dict[str, Any]]):
    """Shared profile-config input fields."""

    open_at = serializers.DateTimeField(allow_null=True, required=False)
    due_at = serializers.DateTimeField(allow_null=True, required=False)
    group_submissions = serializers.BooleanField(required=False)
    group_max_size = serializers.IntegerField(min_value=2, allow_null=True, required=False)
    regrade_request_window_days = serializers.IntegerField(
        min_value=0, allow_null=True, required=False
    )
    regrade_request_window_unlimited = serializers.BooleanField(required=False)
    allow_late_submissions = serializers.BooleanField(required=False)
    late_cutoff_at = serializers.DateTimeField(allow_null=True, required=False)
    late_penalty = serializers.JSONField(allow_null=True, required=False)
    description = serializers.CharField(allow_blank=True, required=False)
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class PdfAssignmentCreateSerializer(_PdfFieldsMixin):
    assignment_id = serializers.IntegerField()
    # Immutable after creation (ADR 0119); not accepted on PATCH.
    submission_format = serializers.ChoiceField(
        choices=SubmissionFormat.choices, required=False, default=SubmissionFormat.VARIABLE
    )


class PdfAssignmentUpdateSerializer(_PdfFieldsMixin):
    points_possible = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)


class PdfAssignmentDuplicateSerializer(serializers.Serializer[dict[str, Any]]):
    source_pdf_assignment_id = serializers.IntegerField(min_value=1)
    assignment_id = serializers.IntegerField(min_value=1)


class RevisionOnlySerializer(serializers.Serializer[dict[str, Any]]):
    expected_revision = serializers.IntegerField(min_value=0, required=False)


# --- Document builders ---


def _effective(pdf: PdfAssignment) -> tuple[Any, Any]:
    return pdf.effective_window()


def pdf_document(pdf: PdfAssignment) -> dict[str, Any]:
    """Full staff document: config, effective window, delete guard."""
    effective_open, effective_due = _effective(pdf)
    return {
        "id": pdf.id,
        "assignment_id": pdf.assignment_id,
        "assignment_name": pdf.assignment.name,
        "external_assignment_id": pdf.assignment.external_assignment_id,
        "points_possible": str(pdf.assignment.points_possible),
        "lms_linked": pdf.assignment.lms_linked,
        "lms_open_at": pdf.assignment.unlock_at,
        "lms_due_at": pdf.assignment.due_at,
        "open_at": pdf.open_at,
        "due_at": pdf.due_at,
        "effective_open_at": effective_open,
        "effective_due_at": effective_due,
        "group_submissions": pdf.group_submissions,
        "group_max_size": pdf.group_max_size,
        "regrade_request_window_days": pdf.regrade_request_window_days,
        "regrade_request_window_unlimited": pdf.regrade_request_window_unlimited,
        "allow_late_submissions": pdf.allow_late_submissions,
        "late_cutoff_at": pdf.late_cutoff_at,
        "late_penalty": pdf.late_penalty,
        "late_acceptance_deadline": penalties_services.acceptance_deadline(
            effective_due,
            allow_late=pdf.allow_late_submissions,
            cutoff=pdf.late_cutoff_at,
        ),
        "description": pdf.description,
        "submission_format": pdf.submission_format,
        "state": pdf.state,
        "revision": pdf.revision,
        "can_delete": not services.assignment_has_submission_work(pdf.assignment),
        "can_unpublish": (
            pdf.state == PdfAssignment.State.PUBLISHED
            and not services.assignment_has_submission_work(pdf.assignment)
        ),
    }


def _list_item(pdf: PdfAssignment, submitted_count: int, enrolled_count: int) -> dict[str, Any]:
    effective_open, effective_due = _effective(pdf)
    return {
        "id": pdf.id,
        "assignment_id": pdf.assignment_id,
        "assignment_name": pdf.assignment.name,
        "points_possible": str(pdf.assignment.points_possible),
        "open_at": pdf.open_at,
        "due_at": pdf.due_at,
        "effective_open_at": effective_open,
        "effective_due_at": effective_due,
        "group_submissions": pdf.group_submissions,
        "group_max_size": pdf.group_max_size,
        "state": pdf.state,
        "revision": pdf.revision,
        "published": pdf.assignment.published,
        "submitted_count": submitted_count,
        "enrolled_count": enrolled_count,
    }


def _submitted_counts(pdfs: list[PdfAssignment]) -> dict[int, int]:
    """Submitted-learner coverage per PDF assignment for list rows.

    Mirrors the code-project ``submitted_count`` semantics — learners,
    not submission subjects: an individual submission covers its
    enrollment, a group submission covers the group's current active
    members. Coverage is a set union so a learner reachable through both
    an individual submission (e.g. an excluded one, which does not block
    group membership) and a submitted group counts once. Version-less
    ``missing`` rows are group bookkeeping, not work (the same rule as
    ``services.assignment_has_submission_work``).
    """
    if not pdfs:
        return {}
    active_enrollments = set(
        Enrollment.objects.filter(
            course_id=pdfs[0].course_id, state=Enrollment.State.ACTIVE
        ).values_list("pk", flat=True)
    )
    has_work = ~Q(state=Submission.State.MISSING) | Q(versions__isnull=False)
    individual: dict[int, set[int]] = {}
    submitted_groups: dict[int, set[int]] = {}
    for assignment_id, enrollment_id, group_id in (
        Submission.objects.filter(assignment_id__in=[p.assignment_id for p in pdfs])
        .filter(has_work)
        .values_list("assignment_id", "enrollment_id", "submission_group_id")
        .distinct()
    ):
        if enrollment_id is not None:
            individual.setdefault(assignment_id, set()).add(enrollment_id)
        elif group_id is not None:
            submitted_groups.setdefault(assignment_id, set()).add(group_id)

    all_group_ids = {g for groups in submitted_groups.values() for g in groups}
    group_members: dict[int, set[int]] = {}
    if all_group_ids:
        for group_id, enrollment_id in PdfAssignmentGroupMember.objects.filter(
            group_id__in=all_group_ids, enrollment_id__in=active_enrollments
        ).values_list("group_id", "enrollment_id"):
            group_members.setdefault(group_id, set()).add(enrollment_id)

    counts: dict[int, int] = {}
    for pdf in pdfs:
        covered = set(individual.get(pdf.assignment_id, set())) & active_enrollments
        for group_id in submitted_groups.get(pdf.assignment_id, set()):
            covered |= group_members.get(group_id, set())
        counts[pdf.id] = len(covered)
    return counts


# --- Views ---


class PdfAssignmentListCreateView(APIView):
    """GET lists a course's PDF assignments; POST creates one (staff)."""

    serializer_class = PdfAssignmentSerializer

    @extend_schema(responses={200: PdfAssignmentListItemSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        pdfs = list(
            PdfAssignment.objects.filter(course=course).select_related("assignment").order_by("id")
        )
        submitted = _submitted_counts(pdfs)
        enrolled_count = Enrollment.objects.filter(
            course=course, state=Enrollment.State.ACTIVE
        ).count()
        return Response([_list_item(p, submitted.get(p.id, 0), enrolled_count) for p in pdfs])

    @extend_schema(request=PdfAssignmentCreateSerializer, responses={201: PdfAssignmentSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        serializer = PdfAssignmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        assignment = get_object_or_404(Assignment, pk=data["assignment_id"], course=course)
        pdf = services.create_pdf_assignment(
            course=course,
            assignment=assignment,
            open_at=data.get("open_at"),
            due_at=data.get("due_at"),
            group_submissions=bool(data.get("group_submissions") or False),
            group_max_size=data.get("group_max_size"),
            regrade_request_window_days=data.get("regrade_request_window_days"),
            regrade_request_window_unlimited=bool(
                data.get("regrade_request_window_unlimited") or False
            ),
            allow_late_submissions=bool(data.get("allow_late_submissions") or False),
            late_cutoff_at=data.get("late_cutoff_at"),
            late_penalty=data.get("late_penalty"),
            description=data.get("description"),
            submission_format=str(data.get("submission_format") or SubmissionFormat.VARIABLE),
        )
        pdf = services.pdf_for(course, pdf.id)
        return Response(pdf_document(pdf), status=status.HTTP_201_CREATED)


class PdfAssignmentDuplicateView(APIView):
    """POST clones another PDF assignment's configuration into this course.

    Duplication copies the instructor-owned outline/rubric setup and, for
    fixed-length assignments, the instructor-owned template chain. The
    requester must be course staff in the target course and an instructor in
    the source course. No submissions, grades, or history are copied.
    """

    serializer_class = PdfAssignmentSerializer

    @extend_schema(
        request=PdfAssignmentDuplicateSerializer, responses={201: PdfAssignmentSerializer}
    )
    def post(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        serializer = PdfAssignmentDuplicateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        source = get_object_or_404(
            PdfAssignment.objects.select_related("course", "assignment"),
            pk=data["source_pdf_assignment_id"],
        )
        source_membership = course_services.membership_for(cast(User, request.user), source.course)
        if source_membership is None:
            raise Http404
        if source_membership.role != CourseMember.Role.INSTRUCTOR:
            raise exceptions.PermissionDenied(
                "Duplication sources require instructor membership in the source course."
            )
        assignment = get_object_or_404(Assignment, pk=data["assignment_id"], course=course)
        pdf = services.duplicate_pdf_assignment(
            source=source, course=course, assignment=assignment, actor=request.user
        )
        pdf = services.pdf_for(course, pdf.id)
        return Response(pdf_document(pdf), status=status.HTTP_201_CREATED)


class PdfAssignmentDetailView(APIView):
    """GET/PATCH/DELETE one PDF assignment (staff)."""

    serializer_class = PdfAssignmentSerializer

    @extend_schema(responses={200: PdfAssignmentSerializer})
    def get(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        return Response(pdf_document(pdf))

    @extend_schema(request=PdfAssignmentUpdateSerializer, responses={200: PdfAssignmentSerializer})
    def patch(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, membership = _pdf(request, course_id, pdf_id)
        serializer = PdfAssignmentUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        if "points_possible" in data:
            grading_setup.require_local_max_points_editor(
                membership=membership, course=_course, assignment=pdf.assignment
            )
        services.update_pdf_assignment(
            pdf=pdf,
            expected_revision=data.get("expected_revision"),
            open_at=data.get("open_at"),
            open_at_set="open_at" in data,
            due_at=data.get("due_at"),
            due_at_set="due_at" in data,
            group_submissions=data.get("group_submissions"),
            group_submissions_set="group_submissions" in data,
            group_max_size=data.get("group_max_size"),
            group_max_size_set="group_max_size" in data,
            regrade_request_window_days=data.get("regrade_request_window_days"),
            regrade_request_window_days_set="regrade_request_window_days" in data,
            regrade_request_window_unlimited=data.get("regrade_request_window_unlimited"),
            regrade_request_window_unlimited_set="regrade_request_window_unlimited" in data,
            description=data.get("description"),
            description_set="description" in data,
            allow_late_submissions=data.get("allow_late_submissions"),
            allow_late_submissions_set="allow_late_submissions" in data,
            late_cutoff_at=data.get("late_cutoff_at"),
            late_cutoff_at_set="late_cutoff_at" in data,
            late_penalty=data.get("late_penalty"),
            late_penalty_set="late_penalty" in data,
            points_possible=data.get("points_possible"),
            points_possible_set="points_possible" in data,
        )
        return Response(pdf_document(services.pdf_for(pdf.course, pdf.id)))

    @extend_schema(request=RevisionOnlySerializer, responses={204: None})
    def delete(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.delete_pdf_assignment(pdf=pdf, expected_revision=data.get("expected_revision"))
        return Response(status=status.HTTP_204_NO_CONTENT)


class PdfAssignmentPublishView(APIView):
    """POST publishes the assignment for learners (staff)."""

    @extend_schema(request=RevisionOnlySerializer, responses={200: PdfAssignmentSerializer})
    def post(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.publish_pdf_assignment(pdf=pdf, expected_revision=data.get("expected_revision"))
        return Response(pdf_document(services.pdf_for(pdf.course, pdf.id)))


class PdfAssignmentUnpublishView(APIView):
    """POST returns a published assignment to draft (staff)."""

    @extend_schema(request=RevisionOnlySerializer, responses={200: PdfAssignmentSerializer})
    def post(self, request: Request, course_id: str, pdf_id: int) -> Response:
        _course, pdf, _membership = _pdf(request, course_id, pdf_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.unpublish_pdf_assignment(pdf=pdf, expected_revision=data.get("expected_revision"))
        return Response(pdf_document(services.pdf_for(pdf.course, pdf.id)))
