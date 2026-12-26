"""Submission/attempt API (P16-02).

Two scopes share this module:

- **Learner** (``/api/v1/learner/...``): approved students (ADR 0038)
  submit attempts and see their own attempt *status*. Pre-release the
  attempt list shows the state/failure taxonomy and automated total
  already visible on the results endpoint; manual and combined totals
  remain release-gated (ADR 0046). The one
  exceptions are ``failure_detail`` on ``dependency_resolution`` and
  ``compile_error`` failures: they carry the sanitized package-install
  or compiler output for the student's own submission so they can fix
  and resubmit (ADR 0053). Course scope resolves
  through the approved ``StudentRegistration`` → ``Enrollment`` link;
  everyone else gets 404.
- **Staff** (``/api/v1/courses/...``): instructors *and* TAs (the M5
  broadening) list and inspect attempts, including per-test runs,
  resolved requirements, and the immutable source archive download.
"""

from __future__ import annotations

from typing import Any, ClassVar, cast

from django.conf import settings
from django.db.models import Prefetch, Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses.models import Course
from apps.jobs.models import Job
from apps.lms.models import Enrollment
from apps.penalties import services as penalties_services
from apps.projects import extensions, languages, regrade, results, selection, submissions
from apps.projects.api import _project
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualScore,
    ProjectExtension,
    ProjectGroupMember,
    ProjectRelease,
    TestRun,
)
from apps.runner.client import RunnerClient, RunnerError, RunnerUnavailable
from apps.storage import UnsafeObjectKeyError, default_store
from cornmark_runner import archive as runner_archive

_UPLOAD_FRAMING_ALLOWANCE = 64 * 1024


def _reject_oversized_upload_request(request: Request) -> None:
    """Reject before multipart parsing buffers an oversize upload."""
    length = request.META.get("CONTENT_LENGTH")
    try:
        total = int(length) if length else None
    except ValueError:
        total = None
    if total is None or total < 0:
        raise exceptions.ValidationError(
            {"file": "A valid Content-Length header is required for uploads."}
        )
    limit = settings.CODE_PROJECT_MAX_SUBMISSION_BYTES + _UPLOAD_FRAMING_ALLOWANCE
    if total > limit:
        human_limit = runner_archive.human_size(settings.CODE_PROJECT_MAX_SUBMISSION_BYTES)
        raise exceptions.ValidationError(
            {
                "file": (
                    f"Upload exceeds the {human_limit} upload limit. Choose a smaller ZIP "
                    "or remove large files."
                )
            }
        )


def _read_upload_bounded(upload: Any, field: str) -> bytes:
    limit = settings.CODE_PROJECT_MAX_SUBMISSION_BYTES
    size = getattr(upload, "size", None)
    if size is not None and size > limit:
        raise exceptions.ValidationError(
            {
                field: (
                    f"Upload exceeds the {runner_archive.human_size(limit)} upload limit. "
                    "Choose a smaller ZIP or remove large files."
                )
            }
        )
    data: bytes = upload.read(limit + 1)
    if len(data) > limit:
        raise exceptions.ValidationError(
            {
                field: (
                    f"Upload exceeds the {runner_archive.human_size(limit)} upload limit. "
                    "Choose a smaller ZIP or remove large files."
                )
            }
        )
    return data


def _requirements_input(request: Request, *, manifest_name: str) -> str | None:
    """Optional requirements: a ``requirements`` file upload or text field."""
    upload = request.FILES.get("requirements")
    if upload is not None:
        # Requirements are small policy-checked text; cap independently
        # of the submission archive limit.
        limit = 256 * 1024
        size = getattr(upload, "size", None)
        if size is not None and size > limit:
            raise exceptions.ValidationError(
                {"requirements": f"{manifest_name} exceeds the {limit}-byte limit."}
            )
        raw: bytes = upload.read(limit + 1)
        if len(raw) > limit:
            raise exceptions.ValidationError(
                {"requirements": f"{manifest_name} exceeds the {limit}-byte limit."}
            )
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise exceptions.ValidationError(
                {"requirements": f"{manifest_name} must be UTF-8 text."}
            ) from None
    form = cast(dict[str, Any], request.data)
    value = form.get("requirements")
    if value is None:
        return None
    if not isinstance(value, str):
        raise exceptions.ValidationError({"requirements": "Must be text."})
    return value


# --- Serializers ---


class LearnerProjectSerializer(serializers.Serializer[dict[str, Any]]):
    """Minimal published-project discovery for approved learners."""

    id = serializers.IntegerField(read_only=True)
    assignment_name = serializers.CharField(read_only=True)
    state = serializers.ChoiceField(choices=CodeProject.State.choices, read_only=True)
    language = serializers.CharField(read_only=True)
    open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    allow_late_submissions = serializers.BooleanField(read_only=True)
    late_acceptance_deadline = serializers.DateTimeField(allow_null=True, read_only=True)
    attempt_limit = serializers.IntegerField(allow_null=True, read_only=True)
    cooldown = serializers.DurationField(allow_null=True, read_only=True)
    group_submissions = serializers.BooleanField(read_only=True)
    group_max_size = serializers.IntegerField(allow_null=True, read_only=True)
    allow_student_dependencies = serializers.BooleanField(read_only=True)
    description = serializers.CharField(read_only=True)
    attempts_used = serializers.IntegerField(read_only=True)
    attempts_remaining = serializers.IntegerField(allow_null=True, read_only=True)
    has_extension = serializers.BooleanField(read_only=True)
    cooldown_until = serializers.DateTimeField(allow_null=True, read_only=True)
    published = serializers.BooleanField(read_only=True)
    # True once the project is released and the learner has attempt
    # results they can see — the "grade released to them" signal for the
    # learner coursework list.
    released = serializers.BooleanField(read_only=True)
    # Course-wide release existence, independent of whether this learner
    # has a visible attempt; learner submission intake closes when true.
    grade_released = serializers.BooleanField(read_only=True)
    # Course (LMS) timezone for displaying open/due instants, matching
    # the zone LMS uses for the linked assignment.
    time_zone = serializers.CharField(allow_null=True, read_only=True)


class GroupMemberSerializer(serializers.Serializer[dict[str, Any]]):
    enrollment_id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class AttemptGroupSerializer(serializers.Serializer[dict[str, Any]]):
    """Group attribution on an attempt (ADR 0064); null for solo work."""

    id = serializers.IntegerField(read_only=True)
    members = GroupMemberSerializer(many=True, read_only=True)


class LearnerAttemptSerializer(serializers.Serializer[dict[str, Any]]):
    """Student-visible attempt status — never test outcomes pre-release.

    ``failure_detail`` is populated only for ``dependency_resolution``
    and ``compile_error`` failures (see ``_learner_attempt_dict``); it
    is empty otherwise. ``group``/``submitted_by_name`` identify shared
    group submissions (ADR 0064). ``selected_for_grade`` is false until
    release, then marks the scope's best-attempt selection.
    """

    id = serializers.IntegerField(read_only=True)
    attempt_number = serializers.IntegerField(read_only=True)
    state = serializers.ChoiceField(choices=CodeAttempt.State.choices, read_only=True)
    failure_kind = serializers.ChoiceField(
        choices=CodeAttempt.FailureKind.choices, allow_null=True, read_only=True
    )
    failure_detail = serializers.CharField(read_only=True, allow_blank=True)
    group = AttemptGroupSerializer(allow_null=True, read_only=True)
    submitted_by_name = serializers.CharField(read_only=True)
    submitted_on_behalf = serializers.BooleanField(read_only=True)
    selected_for_grade = serializers.BooleanField(read_only=True)
    automated_total = serializers.CharField(allow_null=True, read_only=True)
    manual_total = serializers.CharField(allow_null=True, read_only=True)
    combined_total = serializers.CharField(allow_null=True, read_only=True)
    submitted_at = serializers.DateTimeField(read_only=True)
    finished_at = serializers.DateTimeField(allow_null=True, read_only=True)


class TestRunSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    test_ref = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    kind = serializers.CharField(read_only=True)
    points = serializers.CharField(allow_null=True, read_only=True)
    status = serializers.ChoiceField(choices=TestRun.Status.choices, read_only=True)
    score = serializers.CharField(read_only=True)
    details = serializers.JSONField(read_only=True)
    output_object_key = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class StaffAttemptSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    attempt_number = serializers.IntegerField(read_only=True)
    state = serializers.ChoiceField(choices=CodeAttempt.State.choices, read_only=True)
    failure_kind = serializers.ChoiceField(
        choices=CodeAttempt.FailureKind.choices, allow_null=True, read_only=True
    )
    failure_detail = serializers.CharField(read_only=True)
    student_name = serializers.CharField(read_only=True)
    submitted_by_email = serializers.CharField(allow_null=True, read_only=True)
    submitted_on_behalf = serializers.BooleanField(read_only=True)
    late_penalty_exempt = serializers.BooleanField(read_only=True)
    group = AttemptGroupSerializer(allow_null=True, read_only=True)
    project_version = serializers.IntegerField(read_only=True)
    archive_checksum = serializers.CharField(read_only=True)
    archive_size = serializers.IntegerField(read_only=True)
    requirements_text = serializers.CharField(read_only=True)
    resolved_requirements = serializers.CharField(read_only=True)
    job_id = serializers.IntegerField(allow_null=True, read_only=True)
    job_status = serializers.CharField(allow_null=True, read_only=True)
    submitted_at = serializers.DateTimeField(read_only=True)
    finished_at = serializers.DateTimeField(allow_null=True, read_only=True)
    selected_for_grade = serializers.BooleanField(read_only=True)
    consumes_attempt = serializers.BooleanField(read_only=True)
    needs_regrade = serializers.BooleanField(read_only=True)
    automated_complete = serializers.BooleanField(allow_null=True, read_only=True)
    manual_complete = serializers.BooleanField(allow_null=True, read_only=True)
    grading_state = serializers.ChoiceField(
        choices=(
            ("not_gradable", "Not gradable"),
            ("automated_pending", "Automated pending"),
            ("manual_incomplete", "Manual incomplete"),
            ("graded", "Graded"),
        ),
        read_only=True,
    )
    automated_total = serializers.CharField(allow_null=True, read_only=True)
    manual_total = serializers.CharField(allow_null=True, read_only=True)
    combined_total = serializers.CharField(allow_null=True, read_only=True)
    runs = TestRunSerializer(many=True, read_only=True)


class AttemptDebugContainerSerializer(serializers.Serializer[dict[str, Any]]):
    """One sandbox container stage inside a runner debug record."""

    stage = serializers.CharField(read_only=True)
    name = serializers.CharField(read_only=True)
    image = serializers.CharField(read_only=True)
    exit_code = serializers.IntegerField(read_only=True, allow_null=True)
    timed_out = serializers.BooleanField(read_only=True)
    duration_seconds = serializers.FloatField(read_only=True)
    stdout = serializers.CharField(read_only=True, allow_blank=True)
    stderr = serializers.CharField(read_only=True, allow_blank=True)
    inspect = serializers.JSONField(read_only=True, allow_null=True)


class AttemptDebugSerializer(serializers.Serializer[dict[str, Any]]):
    """Runner sandbox debug record (staff-only; may contain code output)."""

    request_id = serializers.CharField(read_only=True)
    kind = serializers.CharField(read_only=True)
    language = serializers.CharField(read_only=True, required=False, allow_null=True)
    runtime_version = serializers.CharField(read_only=True, required=False, allow_null=True)
    recorded_at = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)
    containers = AttemptDebugContainerSerializer(many=True, read_only=True)
    image = serializers.CharField(read_only=True, required=False, allow_null=True)
    runtime = serializers.CharField(read_only=True, required=False, allow_null=True)
    error = serializers.JSONField(read_only=True, required=False, allow_null=True)
    resolved_requirements = serializers.CharField(read_only=True, required=False, allow_null=True)
    timing = serializers.JSONField(read_only=True, required=False, allow_null=True)
    package_seconds = serializers.FloatField(read_only=True, required=False, allow_null=True)
    execution_seconds = serializers.FloatField(read_only=True, required=False, allow_null=True)
    total_seconds = serializers.FloatField(read_only=True, required=False, allow_null=True)


class _RunnerUnavailableError(exceptions.APIException):
    """503 when the isolated runner cannot serve the debug record."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_code = "runner_unavailable"


# --- Document builders ---

_STDERR_MARKER = "--- stderr ---"


def _learner_failure_detail(detail: str) -> str:
    """Slice a stored failure detail down to what a learner should see.

    Details without the runner's stream marker (environment-not-ready,
    requirements-policy, timeout messages) are already learner-safe
    single messages and pass through whole.
    """
    idx = detail.rfind(_STDERR_MARKER)
    if idx == -1:
        return detail
    return detail[idx + len(_STDERR_MARKER) :].lstrip("\r\n")


def _attempt_group_summary(
    attempt: CodeAttempt, *, viewer_enrollment: Any = None
) -> dict[str, Any] | None:
    """Group id + current member roster for an attempt (ADR 0064).

    Membership is live: members added after the attempt still appear, and
    members removed no longer do — the attempt's pinned ``group`` keeps
    the history while the roster reflects who the group is now. Learner
    payloads pass ``viewer_enrollment``: a viewer who is no longer a
    member — e.g. they left the group but keep their own submitted
    attempts — gets the group id without the current roster.
    """
    group = attempt.group
    if group is None:
        return None
    members = list(group.members.all())
    is_member = viewer_enrollment is None or any(
        m.enrollment_id == viewer_enrollment.pk for m in members
    )
    # Staff payloads (no viewer enrollment) show each member's display
    # name — the anon id while the course anonymizes grading (ADR 0065);
    # learner payloads always show real names.
    rows: list[dict[str, Any]] = (
        [
            {
                "enrollment_id": m.enrollment_id,
                "name": (
                    m.enrollment.student.name
                    if viewer_enrollment is not None
                    else m.enrollment.display_name
                ),
            }
            for m in members
        ]
        if is_member
        else []
    )
    rows.sort(key=lambda r: (str(r["name"]).lower(), int(r["enrollment_id"])))
    return {"id": group.pk, "members": rows}


def _learner_attempt_totals(attempt: CodeAttempt, *, released: bool) -> dict[str, Any]:
    """Release-safe totals for one learner-visible completed attempt.

    Automated outcomes are available pre-release through the results
    endpoint, so the collapsed row can show the same total. Manual and
    combined totals stay null until course-wide release; non-completed
    attempts have no gradable score and expose all three as null.
    """
    empty = {"automated_total": None, "manual_total": None, "combined_total": None}
    if attempt.state != CodeAttempt.State.COMPLETED:
        return empty
    version = results.results_version(attempt.project, attempt)
    runs = [r for r in attempt.runs.all() if r.project_version_id == version.id]
    totals = results._totals(version, runs, results._manual_scores_for(attempt))
    return {
        "automated_total": totals["automated_total"],
        "manual_total": totals["manual_total"] if released else None,
        "combined_total": totals["combined_total"] if released else None,
    }


def _learner_attempt_dict(
    attempt: CodeAttempt,
    enrollment: Any,
    *,
    selected_for_grade: bool | None = None,
    released: bool | None = None,
) -> dict[str, Any]:
    if released is None:
        released = results.is_released(attempt.project)
    if selected_for_grade is None:
        selected_for_grade = released and selection.selected_attempt_id_for(attempt) == attempt.id
    return {
        "id": attempt.id,
        "attempt_number": attempt.attempt_number,
        "state": attempt.state,
        "failure_kind": attempt.failure_kind,
        "failure_detail": (
            _learner_failure_detail(attempt.failure_detail)
            if attempt.failure_kind
            in (
                CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION,
                CodeAttempt.FailureKind.COMPILE_ERROR,
            )
            else ""
        ),
        "group": _attempt_group_summary(attempt, viewer_enrollment=enrollment),
        "submitted_by_name": attempt.enrollment.student.name,
        # ADR 0118: learners see that staff submitted on their behalf.
        "submitted_on_behalf": attempt.submitted_on_behalf,
        "selected_for_grade": selected_for_grade,
        **_learner_attempt_totals(attempt, released=released),
        "submitted_at": attempt.submitted_at,
        "finished_at": attempt.finished_at,
    }


def _test_run_dict(run: TestRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "test_ref": run.test_ref,
        "name": run.name,
        "kind": run.kind,
        "points": str(run.points) if run.points is not None else None,
        "status": run.status,
        "score": str(run.score),
        "details": run.details,
        "output_object_key": run.output_object_key,
        "created_at": run.created_at,
    }


def _staff_grading_summary(attempt: CodeAttempt, version: Any) -> dict[str, Any]:
    """Current-version grading triage for one staff-visible attempt.

    Totals are exposed only when the component they describe is complete:
    missing automated coverage is not zero, and missing/stale manual scores
    are never treated as zero (PLAN.md §3). ``automated_pending`` covers both
    a superseded-version regrade and missing current-version run coverage.
    """
    empty = {
        "needs_regrade": False,
        "automated_complete": None,
        "manual_complete": None,
        "grading_state": "not_gradable",
        "automated_total": None,
        "manual_total": None,
        "combined_total": None,
    }
    if attempt.state != CodeAttempt.State.COMPLETED or version is None:
        return empty
    needs_regrade = regrade.needs_regrade(attempt, version)
    runs = [r for r in attempt.runs.all() if r.project_version_id == version.id]
    totals = results._totals(version, runs, results._manual_scores_for(attempt))
    automated_pending = needs_regrade or not totals["automated_complete"]
    if automated_pending:
        grading_state = "automated_pending"
    elif not totals["manual_complete"]:
        grading_state = "manual_incomplete"
    elif totals["complete"]:
        grading_state = "graded"
    else:
        grading_state = "not_gradable"
    return {
        "needs_regrade": needs_regrade,
        "automated_complete": not automated_pending,
        "manual_complete": totals["manual_complete"],
        "grading_state": grading_state,
        "automated_total": None if automated_pending else totals["automated_total"],
        "manual_total": totals["manual_total"] if totals["manual_complete"] else None,
        "combined_total": totals["combined_total"] if totals["complete"] else None,
    }


def _staff_attempt_dict(
    attempt: CodeAttempt,
    *,
    include_runs: bool,
    scoring_version: Any = None,
    selected_for_grade: bool | None = None,
) -> dict[str, Any]:
    job_status = None
    if attempt.job_id is not None:
        job_status = Job.objects.filter(pk=attempt.job_id).values_list("status", flat=True).first()
    if scoring_version is None:
        scoring_version = attempt.project.active_version
    if selected_for_grade is None:
        # Pending/failed/cancelled attempts can never be selected. Avoid the
        # project-wide enrollment-dedupe computation for single-attempt
        # responses (notably submit-on-behalf and retry) when it cannot matter.
        selected_for_grade = (
            attempt.state == CodeAttempt.State.COMPLETED
            and attempt.id in selection.selected_attempt_ids_for_project(attempt.project)
        )
    doc: dict[str, Any] = {
        "id": attempt.id,
        "attempt_number": attempt.attempt_number,
        "state": attempt.state,
        "failure_kind": attempt.failure_kind,
        "failure_detail": attempt.failure_detail,
        "student_name": attempt.enrollment.display_name,
        # The submitter's login email deanonymizes the learner — suppress
        # it on staff views while the course anonymizes grading (ADR 0065).
        "submitted_by_email": (
            attempt.submitted_by.email
            if attempt.submitted_by and not attempt.enrollment.course.anonymous_grading
            else None
        ),
        # ADR 0118: provenance + penalty waiver for staff on-behalf
        # submissions (submitted_by_email above names the actor).
        "submitted_on_behalf": attempt.submitted_on_behalf,
        "late_penalty_exempt": attempt.late_penalty_exempt,
        "group": _attempt_group_summary(attempt),
        "project_version": attempt.project_version.version,
        "archive_checksum": attempt.archive_checksum,
        "archive_size": attempt.archive_size,
        "requirements_text": attempt.requirements_text,
        "resolved_requirements": attempt.resolved_requirements,
        "job_id": attempt.job_id,
        "job_status": job_status,
        "submitted_at": attempt.submitted_at,
        "finished_at": attempt.finished_at,
        "selected_for_grade": selected_for_grade,
        "consumes_attempt": attempt.consumes_attempt,
        **_staff_grading_summary(attempt, scoring_version),
    }
    if include_runs:
        doc["runs"] = [_test_run_dict(r) for r in attempt.runs.all()]
    return doc


def _learner_project_dict(
    project: CodeProject,
    usage: tuple[int, Any] | None = None,
    extension: ProjectExtension | None = None,
    *,
    released: bool = False,
    grade_released: bool = False,
) -> dict[str, Any]:
    used, last_submitted_at = usage or (0, None)
    cooldown_until = (
        last_submitted_at + project.cooldown
        if project.cooldown is not None and last_submitted_at is not None
        else None
    )
    published = (
        project.state == CodeProject.State.PUBLISHED and project.active_version_id is not None
    )
    attempt_limit = extensions.effective_attempt_limit(project, extension)
    due_at = extensions.effective_due_at(project, extension)
    return {
        "id": project.id,
        "assignment_name": project.assignment.name,
        "state": project.state,
        "language": project.language,
        "open_at": project.open_at,
        "due_at": due_at,
        "allow_late_submissions": project.allow_late_submissions,
        "late_acceptance_deadline": penalties_services.acceptance_deadline(
            due_at,
            allow_late=project.allow_late_submissions,
            cutoff=project.late_cutoff_at,
        ),
        "attempt_limit": attempt_limit,
        "cooldown": project.cooldown,
        "group_submissions": project.group_submissions,
        "group_max_size": project.group_max_size,
        "allow_student_dependencies": project.allow_student_dependencies,
        # Draft/unpublished projects keep their description staff-side;
        # students only see it once a version is in force.
        "description": project.description if published else "",
        "attempts_used": used,
        "attempts_remaining": (None if attempt_limit is None else max(attempt_limit - used, 0)),
        "has_extension": extension is not None,
        "cooldown_until": cooldown_until,
        "published": published,
        "released": released,
        "grade_released": grade_released,
        "time_zone": project.course.lms_time_zone,
    }


# --- Learner views ---


def _learner_project(
    request: Request, course_id: str, project_id: int
) -> tuple[Course, CodeProject]:
    """Resolve course + project inside the caller's learner scope."""
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    enrollment = submissions.learner_enrollment_for(cast(User, request.user), course, request)
    if enrollment is None:
        raise Http404
    project = get_object_or_404(
        CodeProject.objects.select_related("assignment", "active_version", "course"),
        pk=project_id,
        course=course,
    )
    return course, project


class LearnerProjectListView(APIView):
    """GET published code projects visible to the learner's enrollment."""

    serializer_class = LearnerProjectSerializer

    @extend_schema(responses={200: LearnerProjectSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        try:
            pk = int(course_id)
        except ValueError:
            raise Http404 from None
        course = get_object_or_404(Course, pk=pk)
        enrollment = submissions.learner_enrollment_for(cast(User, request.user), course, request)
        if enrollment is None:
            raise Http404
        projects = list(
            CodeProject.objects.filter(
                course=course,
                state=CodeProject.State.PUBLISHED,
                active_version__isnull=False,
            )
            .select_related("assignment", "active_version", "course")
            .order_by("id")
        )
        released_project_ids = set(
            ProjectRelease.objects.filter(project__in=projects).values_list("project_id", flat=True)
        )
        usage = submissions.attempt_usage_by_project(projects, enrollment)
        scope_extensions = extensions.scope_extensions_by_project(projects, enrollment)
        # "Released to the learner" needs both the course-wide release and
        # at least one attempt they can actually see results for (their own
        # submissions plus current group work, ADR 0064).
        member_group_ids = ProjectGroupMember.objects.filter(
            project__in=projects, enrollment=enrollment
        ).values("group_id")
        attempted_project_ids = set(
            CodeAttempt.objects.filter(
                Q(project__in=projects)
                & (Q(enrollment=enrollment) | Q(group_id__in=member_group_ids))
            )
            .values_list("project_id", flat=True)
            .distinct()
        )
        return Response(
            [
                _learner_project_dict(
                    p,
                    usage.get(p.id),
                    scope_extensions.get(p.id),
                    released=p.id in released_project_ids and p.id in attempted_project_ids,
                    grade_released=p.id in released_project_ids,
                )
                for p in projects
            ]
        )


def _learner_attempts_qs(project: CodeProject, enrollment: Any) -> Any:
    """Attempts visible to one learner: their own submissions plus every
    attempt of a group they currently belong to (ADR 0064).

    ``enrollment=`` covers attempts the learner submitted themselves —
    including group attempts from a group they have since left, which
    remain theirs. Group attempts submitted by *other* members are
    visible only while the learner is still a member.
    """
    member_group_ids = ProjectGroupMember.objects.filter(
        project=project, enrollment=enrollment
    ).values("group_id")
    return (
        CodeAttempt.objects.filter(project=project)
        .filter(Q(enrollment=enrollment) | Q(group_id__in=member_group_ids))
        .select_related(
            "project__active_version", "project_version", "enrollment__student", "group"
        )
        .prefetch_related(
            "group__members__enrollment__student",
            Prefetch(
                "runs",
                queryset=TestRun.objects.only(
                    "id", "attempt_id", "project_version_id", "test_ref", "score"
                ),
            ),
            Prefetch(
                "manual_scores",
                queryset=ManualScore.objects.only(
                    "id", "attempt_id", "criterion_key", "criterion_name", "max_points", "score"
                ),
            ),
        )
    )


class LearnerSubmissionListCreateView(APIView):
    """GET own + group attempts; POST a new submission (multipart ``file``)."""

    serializer_class = LearnerAttemptSerializer

    _MULTIPART_SCHEMA: ClassVar[dict[str, Any]] = {
        "multipart/form-data": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "format": "binary"},
                "requirements": {"type": "string"},
                "submission_key": {"type": "string"},
            },
            "required": ["file"],
        }
    }

    @extend_schema(responses={200: LearnerAttemptSerializer(many=True)})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        course, project = _learner_project(request, course_id, project_id)
        enrollment = submissions.learner_enrollment_for(cast(User, request.user), course, request)
        attempts = list(_learner_attempts_qs(project, enrollment).order_by("-submitted_at", "-id"))
        released = results.is_released(project)
        selected_ids = selection.selected_attempt_ids_for(project, attempts) if released else set()
        return Response(
            [
                _learner_attempt_dict(
                    a,
                    enrollment,
                    selected_for_grade=a.id in selected_ids,
                    released=released,
                )
                for a in attempts
            ]
        )

    @extend_schema(request=_MULTIPART_SCHEMA, responses={201: LearnerAttemptSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _reject_oversized_upload_request(request)
        course, project = _learner_project(request, course_id, project_id)
        enrollment = submissions.learner_enrollment_for(cast(User, request.user), course, request)
        upload = request.FILES.get("file")
        lang = languages.get_language(project.language)
        if upload is None:
            raise exceptions.ValidationError(
                {"file": f"A {lang.source_label} file or ZIP is required."}
            )
        data = _read_upload_bounded(upload, "file")
        lang = languages.get_language(project.language)
        requirements_text = _requirements_input(
            request, manifest_name=lang.requirements_member_name()
        )
        filename = getattr(upload, "name", "") or "submission"
        form = cast(dict[str, Any], request.data)
        key = form.get("submission_key")
        if key is not None and not isinstance(key, str):
            raise exceptions.ValidationError({"submission_key": "Must be a string."})
        prepared = submissions.prepare_submission(
            project=project,
            filename=filename,
            data=data,
            requirements_text=requirements_text,
        )
        attempt, created = submissions.submit_attempt(
            user=cast(User, request.user),
            project=project,
            prepared=prepared,
            submission_key=key or "",
        )
        http_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(_learner_attempt_dict(attempt, enrollment), status=http_status)


class LearnerAttemptDetailView(APIView):
    """GET one own attempt's status (no test outcomes pre-release)."""

    serializer_class = LearnerAttemptSerializer

    @extend_schema(responses={200: LearnerAttemptSerializer})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        course, project = _learner_project(request, course_id, project_id)
        enrollment = submissions.learner_enrollment_for(cast(User, request.user), course, request)
        attempt = get_object_or_404(
            _learner_attempts_qs(project, enrollment),
            pk=attempt_id,
        )
        return Response(_learner_attempt_dict(attempt, enrollment))


# --- Staff views ---


def _group_members_prefetch() -> Prefetch[Any]:
    """Group members with the enrollment chain ``display_name`` needs."""
    return Prefetch(
        "group__members",
        queryset=ProjectGroupMember.objects.select_related(
            "enrollment__student", "enrollment__course"
        ),
    )


def _attempt_or_404(
    request: Request, course_id: str, project_id: int, attempt_id: int
) -> tuple[CodeProject, CodeAttempt]:
    _course, project, _membership = _project(request, course_id, project_id)
    attempt = get_object_or_404(
        CodeAttempt.objects.select_related(
            "project__active_version",
            "project_version",
            "enrollment__student",
            "enrollment__course",
            "submitted_by",
            "group",
        ).prefetch_related("runs", "manual_scores", _group_members_prefetch()),
        pk=attempt_id,
        project=project,
    )
    return project, attempt


class StaffAttemptListView(APIView):
    """GET all attempts for a project (instructor + TA)."""

    serializer_class = StaffAttemptSerializer

    @extend_schema(responses={200: StaffAttemptSerializer(many=True)})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        attempts = list(
            CodeAttempt.objects.filter(project=project)
            .select_related(
                "project__active_version",
                "project_version",
                "enrollment__student",
                "enrollment__course",
                "submitted_by",
                "group",
            )
            .prefetch_related("runs", "manual_scores", _group_members_prefetch())
            .order_by("-submitted_at", "-id")
        )
        selected_ids = selection.selected_attempt_ids_from_project_attempts(project, attempts)
        return Response(
            [
                _staff_attempt_dict(
                    a,
                    include_runs=False,
                    scoring_version=project.active_version,
                    selected_for_grade=a.id in selected_ids,
                )
                for a in attempts
            ]
        )


class StaffAttemptDetailView(APIView):
    """GET one attempt with per-test runs (instructor + TA)."""

    serializer_class = StaffAttemptSerializer

    @extend_schema(responses={200: StaffAttemptSerializer})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _project_obj, attempt = _attempt_or_404(request, course_id, project_id, attempt_id)
        return Response(_staff_attempt_dict(attempt, include_runs=True))


class StaffAttemptRetryView(APIView):
    """POST re-run a failed/infrastructure attempt (instructor + TA).

    Returns the fresh staff attempt document; the same attempt row goes
    back to ``pending`` and a new execution job is dispatched.
    """

    serializer_class = StaffAttemptSerializer

    @extend_schema(responses={200: StaffAttemptSerializer})
    def post(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        _project_obj, attempt = _attempt_or_404(request, course_id, project_id, attempt_id)
        submissions.retry_attempt(attempt=attempt)
        retried = (
            CodeAttempt.objects.select_related(
                "project__active_version",
                "project_version",
                "enrollment__student",
                "enrollment__course",
                "submitted_by",
                "group",
            )
            .prefetch_related("runs", "manual_scores", _group_members_prefetch())
            .get(pk=attempt.pk)
        )
        return Response(_staff_attempt_dict(retried, include_runs=True))


class StaffAttemptDebugView(APIView):
    """GET the runner sandbox debug record for one attempt (instructor + TA).

    Proxies the runner's bounded per-run diagnostic record — container
    stages, exit codes, timing, resolved requirements, capped log tails.
    The runner keys records by the run ``request_id``, which the app sets
    to ``attempt-<pk>`` for every execution of this attempt (initial run,
    staff retry, and automated regrade share the key; the record reflects
    the most recent run). 404 when the runner has no record — attempts
    executed before debug capture existed, or records pruned by
    retention.
    """

    serializer_class = AttemptDebugSerializer

    @extend_schema(responses={200: AttemptDebugSerializer})
    def get(self, request: Request, course_id: str, project_id: int, attempt_id: int) -> Response:
        project_obj, attempt = _attempt_or_404(request, course_id, project_id, attempt_id)
        client = RunnerClient()
        try:
            payload = client.get_run_debug(f"attempt-{attempt.pk}")
        except (RunnerUnavailable, RunnerError) as exc:
            raise _RunnerUnavailableError(
                "Sandbox runner is unavailable; debug info cannot be fetched."
            ) from exc
        finally:
            client.close()
        if payload is None:
            raise Http404
        # Records written before the language field existed still resolve
        # to the project's (immutable) language.
        if not payload.get("language"):
            payload = {**payload, "language": project_obj.language}
        return Response(payload)


class StaffAttemptSourceView(APIView):
    """GET the immutable canonical source archive (instructor + TA).

    The stored ZIP is the exact validated bytes the runner executed;
    provider/student filenames are never trusted into headers.
    """

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(
        self, request: Request, course_id: str, project_id: int, attempt_id: int
    ) -> FileResponse:
        _project_obj, attempt = _attempt_or_404(request, course_id, project_id, attempt_id)
        if not attempt.archive_object_key:
            raise Http404
        try:
            stream = default_store.open(attempt.archive_object_key)
        except (OSError, UnsafeObjectKeyError):
            raise Http404 from None
        response = FileResponse(stream, content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="attempt-{attempt.pk}.zip"'
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class StaffOnBehalfSubmissionView(APIView):
    """POST submit a project on behalf of a roster learner (ADR 0118).

    Multipart ``file`` plus ``enrollment_id`` and ``apply_late_penalty``
    ("true"/"false", default true); optional ``requirements`` mirrors
    the learner form. Behaves exactly like the learner submission —
    same scope resolution, attempt numbering/limits/cooldown, durable
    execution job — except the acceptance deadline is bypassed and the
    attempt records the acting staff member plus the optional penalty
    waiver.
    """

    serializer_class = LearnerAttemptSerializer

    _MULTIPART_SCHEMA: ClassVar[dict[str, Any]] = {
        "multipart/form-data": {
            "type": "object",
            "properties": {
                "file": {"type": "string", "format": "binary"},
                "enrollment_id": {"type": "integer"},
                "apply_late_penalty": {"type": "string", "enum": ["true", "false"]},
                "requirements": {"type": "string"},
            },
            "required": ["file", "enrollment_id"],
        }
    }

    @extend_schema(request=_MULTIPART_SCHEMA, responses={201: LearnerAttemptSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _reject_oversized_upload_request(request)
        course, project, _membership = _project(request, course_id, project_id)
        form = cast(dict[str, Any], request.data)
        try:
            enrollment_id = int(str(form.get("enrollment_id") or ""))
        except (TypeError, ValueError):
            raise exceptions.ValidationError(
                {"enrollment_id": "A roster enrollment is required."}
            ) from None
        enrollment = get_object_or_404(
            Enrollment.objects.filter(course=course, state=Enrollment.State.ACTIVE),
            pk=enrollment_id,
        )
        upload = request.FILES.get("file")
        if upload is None:
            lang = languages.get_language(project.language)
            raise exceptions.ValidationError(
                {"file": f"A {lang.source_label} file or ZIP is required."}
            )
        data = _read_upload_bounded(upload, "file")
        lang = languages.get_language(project.language)
        requirements_text = _requirements_input(
            request, manifest_name=lang.requirements_member_name()
        )
        filename = getattr(upload, "name", "") or "submission"
        prepared = submissions.prepare_submission(
            project=project,
            filename=filename,
            data=data,
            requirements_text=requirements_text,
        )
        apply_penalty = str(form.get("apply_late_penalty", "true")).lower() != "false"
        attempt, created = submissions.submit_attempt(
            user=cast(User, request.user),
            project=project,
            prepared=prepared,
            enrollment=enrollment,
            staff_override=True,
            late_penalty_exempt=not apply_penalty,
        )
        http_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(_staff_attempt_dict(attempt, include_runs=False), status=http_status)
