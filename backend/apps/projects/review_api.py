"""Review approval, regrade trigger, and export API (P17-02).

Staff (instructors *and* TAs) read the best-attempt selection, release
state, regrade progress, and export batch history, and TAs may trigger
a manual regrade. Review approval remains instructor-only, while export
mutations follow the course grade-export policy (ADR 0136).
"""

from typing import Any, cast

from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import permissions as course_permissions
from apps.courses.models import CourseMember
from apps.lms.models import Enrollment
from apps.projects import export, regrade, selection, statistics
from apps.projects.api import _project
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectExportItem,
    ProjectRegradeRequest,
    ProjectReviewApproval,
)


def _instructor_only(membership: CourseMember) -> None:
    if membership.role != CourseMember.Role.INSTRUCTOR:
        raise exceptions.PermissionDenied("Only course instructors can approve reviews.")


# --- Serializers ---


class SelectionStudentSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    provider_user_id = serializers.CharField(read_only=True)
    enrollment_state = serializers.CharField(read_only=True)
    group_id = serializers.IntegerField(allow_null=True, read_only=True)
    state = serializers.CharField(read_only=True)
    pending_regrade_attempts = serializers.IntegerField(read_only=True)
    selected_attempt_id = serializers.IntegerField(allow_null=True, read_only=True)
    attempt_number = serializers.IntegerField(allow_null=True, read_only=True)
    automated_total = serializers.CharField(allow_null=True, read_only=True)
    manual_total = serializers.CharField(allow_null=True, read_only=True)
    combined_total = serializers.CharField(allow_null=True, read_only=True)
    late = serializers.BooleanField(read_only=True)
    late_penalty = serializers.CharField(read_only=True)
    adjusted_total = serializers.CharField(allow_null=True, read_only=True)
    late_detail = serializers.JSONField(read_only=True)
    complete = serializers.BooleanField(read_only=True)
    attempts_considered = serializers.IntegerField(read_only=True)


class RegradeStatusSerializer(serializers.Serializer[dict[str, Any]]):
    pending_attempts = serializers.IntegerField(read_only=True)
    active = serializers.BooleanField(read_only=True)
    job_id = serializers.IntegerField(allow_null=True, read_only=True)
    job_status = serializers.CharField(allow_null=True, read_only=True)
    total_items = serializers.IntegerField(read_only=True)
    completed_items = serializers.IntegerField(read_only=True)
    failed_items = serializers.IntegerField(read_only=True)


class ApprovalSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    approved_by_email = serializers.CharField(allow_null=True, read_only=True)
    results_revision = serializers.IntegerField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class RosterCountsSerializer(serializers.Serializer[dict[str, Any]]):
    active = serializers.IntegerField(read_only=True)
    missing = serializers.IntegerField(read_only=True)
    inactive_submitted = serializers.IntegerField(read_only=True)


class ProjectReviewDistributionSerializer(serializers.Serializer[dict[str, Any]]):
    count = serializers.IntegerField(read_only=True)
    mean = serializers.CharField(allow_null=True, read_only=True)
    median = serializers.CharField(allow_null=True, read_only=True)
    stddev = serializers.CharField(allow_null=True, read_only=True)
    min = serializers.CharField(allow_null=True, read_only=True)
    max = serializers.CharField(allow_null=True, read_only=True)


class ProjectReviewItemStatisticsSerializer(ProjectReviewDistributionSerializer):
    """Per-item distribution and graded/applicable denominator.

    Distribution values are present only when ``complete`` is true;
    incomplete items expose their denominator with a zero distribution
    count and null statistics rather than presenting partial grading as
    representative.
    """

    key = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    max_points = serializers.CharField(read_only=True)
    graded = serializers.IntegerField(read_only=True)
    applicable = serializers.IntegerField(read_only=True)
    complete = serializers.BooleanField(read_only=True)


class ProjectReviewHistogramBucketSerializer(serializers.Serializer[dict[str, Any]]):
    lower = serializers.CharField(read_only=True)
    upper = serializers.CharField(read_only=True)
    count = serializers.IntegerField(read_only=True)


class ProjectReviewStatisticsSerializer(serializers.Serializer[dict[str, Any]]):
    complete_count = serializers.IntegerField(read_only=True)
    totals = ProjectReviewDistributionSerializer(read_only=True)
    automated_totals = ProjectReviewDistributionSerializer(read_only=True)
    manual_totals = ProjectReviewDistributionSerializer(read_only=True)
    per_test = ProjectReviewItemStatisticsSerializer(many=True, read_only=True)
    per_criterion = ProjectReviewItemStatisticsSerializer(many=True, read_only=True)
    histogram = ProjectReviewHistogramBucketSerializer(many=True, read_only=True)


class ReviewDocumentSerializer(serializers.Serializer[dict[str, Any]]):
    project_id = serializers.IntegerField(read_only=True)
    results_revision = serializers.IntegerField(read_only=True)
    version = serializers.DictField(allow_null=True, read_only=True)
    released = serializers.BooleanField(read_only=True)
    destination = serializers.DictField(allow_null=True, read_only=True)
    regrade = RegradeStatusSerializer(read_only=True)
    students = SelectionStudentSerializer(many=True, read_only=True)
    counts = serializers.DictField(read_only=True)
    roster = RosterCountsSerializer(read_only=True)
    statistics = ProjectReviewStatisticsSerializer(read_only=True)
    approval = ApprovalSerializer(allow_null=True, read_only=True)
    approval_current = serializers.BooleanField(read_only=True)
    needs_reexport = serializers.IntegerField(read_only=True)


class ProjectExportItemSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt_id = serializers.IntegerField(allow_null=True, read_only=True)
    enrollment_id = serializers.IntegerField(allow_null=True, read_only=True)
    student_name = serializers.CharField(read_only=True)
    provider_user_id = serializers.CharField(read_only=True)
    intended_total = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    attempts = serializers.IntegerField(read_only=True)
    error = serializers.CharField(allow_null=True, read_only=True)
    needs_reexport = serializers.BooleanField(read_only=True)


class ProjectExportBatchSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    project_id = serializers.IntegerField(read_only=True)
    status = serializers.CharField(read_only=True)
    results_revision = serializers.IntegerField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    destination = serializers.DictField(read_only=True)
    requested_by_email = serializers.CharField(allow_null=True, read_only=True)
    created_at = serializers.DateTimeField(read_only=True)
    outcome_counts = serializers.DictField(read_only=True)
    reexport = serializers.BooleanField(read_only=True)


class ProjectExportBatchDetailSerializer(ProjectExportBatchSerializer):
    job_status = serializers.CharField(read_only=True, allow_null=True)
    approval_id = serializers.IntegerField(read_only=True, allow_null=True)
    items = ProjectExportItemSerializer(many=True, read_only=True)


# --- Document builders ---


def _approval_dict(approval: ProjectReviewApproval | None) -> dict[str, Any] | None:
    if approval is None:
        return None
    return {
        "id": approval.pk,
        "approved_by_email": approval.approved_by.email if approval.approved_by else None,
        "results_revision": approval.results_revision,
        "version": approval.version,
        "created_at": approval.created_at,
    }


def review_document(project: CodeProject) -> dict[str, Any]:
    """The staff review payload: selection, approval state, regrade progress."""
    from apps.projects import results as results_mod

    version = project.active_version
    students = selection.selection_students(project, version) if version is not None else []
    state = export.review_approval_state(project=project)
    destination = state["destination"]
    if destination is not None:
        destination = {**destination, "name": project.assignment.name}
    return {
        "project_id": project.pk,
        "results_revision": project.results_revision,
        "version": (
            {"id": version.id, "version": version.version} if version is not None else None
        ),
        "released": results_mod.is_released(project),
        "destination": destination,
        "regrade": regrade.regrade_status(project),
        "students": students,
        "counts": {
            **selection.selection_counts(students),
            # Operational review denominator/context beyond selected rows:
            # intake still executing and unresolved learner disputes.
            "processing": CodeAttempt.objects.filter(
                project=project, state=CodeAttempt.State.PENDING
            ).count(),
            "regrade_requests": ProjectRegradeRequest.objects.filter(
                project=project, status=ProjectRegradeRequest.Status.PENDING
            ).count(),
        },
        "roster": _roster_counts(project, students),
        "statistics": statistics.review_statistics(
            project=project, version=version, students=students
        ),
        "approval": _approval_dict(state["approval"]),
        "approval_current": state["approval_current"],
        # ADR 0072: accepted LMS writes made stale by post-export
        # regrade resolutions — explicit divergence until the instructor
        # re-approves and runs the targeted re-export.
        "needs_reexport": len(
            {
                row["provider_user_id"]
                for row in ProjectExportItem.objects.filter(
                    batch__project=project, needs_reexport=True
                ).values("provider_user_id")
            }
        ),
    }


def _roster_counts(project: CodeProject, students: list[dict[str, Any]]) -> dict[str, int]:
    """Active-roster missing/inactive counts for the review denominator.

    Rows only exist for learners represented by a completed submission
    scope. Active roster learners with no row are missing for review
    purposes; they are explicit in the denominator and never zeroed.
    """
    roster_active = Enrollment.objects.filter(
        course=project.course, state=Enrollment.State.ACTIVE
    ).count()
    represented_active = {
        int(s["enrollment_id"])
        for s in students
        if s.get("enrollment_state") == Enrollment.State.ACTIVE
    }
    return {
        "active": roster_active,
        "missing": max(roster_active - len(represented_active), 0),
        "inactive_submitted": sum(
            1 for s in students if s.get("enrollment_state") == Enrollment.State.INACTIVE
        ),
    }


# --- Views ---


class ProjectReviewView(APIView):
    """GET the best-attempt selection + approval/regrade/export state."""

    serializer_class = ReviewDocumentSerializer

    @extend_schema(responses={200: ReviewDocumentSerializer})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        return Response(review_document(project))


class ProjectReviewApproveView(APIView):
    """POST approve the current results state (instructor only)."""

    serializer_class = ApprovalSerializer

    @extend_schema(responses={201: ApprovalSerializer, 409: dict})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, membership = _project(request, course_id, project_id)
        _instructor_only(membership)
        approval = export.approve_review(project=project, actor=cast(User, request.user))
        return Response(_approval_dict(approval), status=status.HTTP_201_CREATED)


class ProjectRegradeView(APIView):
    """POST enqueue regrades for attempts lacking current-version runs.

    Publishing already enqueues automatically; this is the staff retry/
    recovery path (e.g. after a failed regrade job or a missed hook).
    Idempotent — the coverage check skips already-graded attempts.
    """

    serializer_class = RegradeStatusSerializer

    @extend_schema(responses={202: RegradeStatusSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        project = CodeProject.objects.select_related("active_version", "course").get(pk=project.id)
        regrade.enqueue_regrade(project, actor=cast(User, request.user))
        return Response(regrade.regrade_status(project), status=status.HTTP_202_ACCEPTED)


class ProjectExportListCreateView(APIView):
    """GET export batches / POST start an approved export.

    Members read batch history; staff permitted by the course grade-export
    policy may start an export, and only against a current review approval.
    The batch binds
    ``results_revision``, version, destination, and immutable
    per-learner targets; the worker re-verifies all of it before each
    remote write.
    """

    serializer_class = ProjectExportBatchSerializer

    @extend_schema(responses={200: ProjectExportBatchSerializer(many=True)})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        batches = export.export_batches(project=project)
        return Response(batches)

    @extend_schema(
        request=None,
        responses={202: ProjectExportBatchSerializer, 409: dict},
    )
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        course, project, membership = _project(request, course_id, project_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = export.start_export(project=project, actor=cast(User, request.user))
        payload = next(b for b in export.export_batches(project=project) if b["id"] == batch.pk)
        return Response(ProjectExportBatchSerializer(payload).data, status=status.HTTP_202_ACCEPTED)


class ProjectExportReexportView(APIView):
    """POST start a targeted re-export of diverged learners (ADR 0072).

    Policy-gated, with the same current-approval requirement as a full export.
    Writes only the learners whose latest accepted export total differs
    from the approved snapshot total — never the full roster. Marked
    learners absent from the approved complete set stay flagged: the
    divergence remains explicit, never silent.
    """

    serializer_class = ProjectExportBatchSerializer

    @extend_schema(
        request=None,
        responses={202: ProjectExportBatchSerializer, 409: dict},
    )
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        course, project, membership = _project(request, course_id, project_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = export.start_reexport(project=project, actor=cast(User, request.user))
        payload = next(b for b in export.export_batches(project=project) if b["id"] == batch.pk)
        return Response(ProjectExportBatchSerializer(payload).data, status=status.HTTP_202_ACCEPTED)


class ProjectExportDetailView(APIView):
    """GET one export batch with per-learner outcomes (members read)."""

    serializer_class = ProjectExportBatchDetailSerializer

    @extend_schema(responses={200: ProjectExportBatchDetailSerializer, 404: dict})
    def get(self, request: Request, course_id: str, project_id: int, batch_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        detail = export.export_batch_detail(project=project, batch_id=batch_id)
        if detail is None:
            raise exceptions.NotFound()
        return Response(ProjectExportBatchDetailSerializer(detail).data)


class ProjectExportReconcileView(APIView):
    """POST reconcile a batch's uncertain items via provider read-back.

    Policy-gated. Reads the remote score back for each ``uncertain``
    item and reclassifies it ``accepted``/``failed``; it never triggers
    a remote write (ADR 0035).
    """

    serializer_class = ProjectExportBatchDetailSerializer

    @extend_schema(
        request=None,
        responses={200: ProjectExportBatchDetailSerializer, 404: dict},
    )
    def post(self, request: Request, course_id: str, project_id: int, batch_id: int) -> Response:
        course, project, membership = _project(request, course_id, project_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = export.reconcile_export(project=project, batch_id=batch_id)
        if batch is None:
            raise exceptions.NotFound()
        detail = export.export_batch_detail(project=project, batch_id=batch.pk)
        assert detail is not None
        return Response(ProjectExportBatchDetailSerializer(detail).data)


class ProjectExportRetryView(APIView):
    """POST retry a batch's definite-failure items.

    Policy-gated. Resets ``failed`` items to pending and re-enqueues
    them on the course export job — accepted/sent outcomes are never
    repeated. ``uncertain`` items must be reconciled first; a stale
    approval, revision, destination, or active job returns 409.
    """

    serializer_class = ProjectExportBatchSerializer

    @extend_schema(
        request=None,
        responses={202: ProjectExportBatchSerializer, 404: dict, 409: dict},
    )
    def post(self, request: Request, course_id: str, project_id: int, batch_id: int) -> Response:
        course, project, membership = _project(request, course_id, project_id)
        course_permissions.require_grade_export(course=course, membership=membership)
        batch = export.retry_export(
            project=project, batch_id=batch_id, actor=cast(User, request.user)
        )
        if batch is None:
            raise exceptions.NotFound()
        payload = next(b for b in export.export_batches(project=project) if b["id"] == batch.pk)
        return Response(ProjectExportBatchSerializer(payload).data, status=status.HTTP_202_ACCEPTED)
