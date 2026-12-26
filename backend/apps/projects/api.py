"""Code-project API (P15-01).

Every endpoint requires course membership; non-members — including
approved learners, who hold no ``CourseMember`` row (ADR 0038) — get the
same 404 as unrelated users. This domain deliberately grants instructors
*and* TAs full configuration rights (PLAN.md §3 M5 exception); exam
setup/membership/export permissions are unchanged. Learner-facing
project surfaces are later-phase work and are not exposed here.

Mutations return the fresh project document so the editor never has to
reconcile a partial response. ``expected_revision`` on any mutation is a
compare-and-swap guard: a stale value returns 409 with the current
``revision``.
"""

from typing import Any, cast

from django.conf import settings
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
from apps.projects import languages, services
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ManualCriterion,
    ProjectTest,
    ProjectVersion,
)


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


def _project(
    request: Request, course_id: str, project_id: int
) -> tuple[Course, CodeProject, CourseMember]:
    course, membership = _course_and_member(request, course_id)
    project = get_object_or_404(
        CodeProject.objects.select_related(
            "assignment", "active_version", "active_version__published_by"
        ),
        pk=project_id,
        course=course,
    )
    return course, project, membership


def _version(
    request: Request, course_id: str, project_id: int, version_id: int
) -> tuple[Course, ProjectVersion, CourseMember]:
    _course, project, membership = _project(request, course_id, project_id)
    version = get_object_or_404(ProjectVersion, pk=version_id, project=project)
    return _course, version, membership


def _test(
    request: Request, course_id: str, project_id: int, test_id: int
) -> tuple[Course, ProjectTest, CourseMember]:
    _course, project, _membership = _project(request, course_id, project_id)
    test = get_object_or_404(
        ProjectTest.objects.select_related("project__course"), pk=test_id, project=project
    )
    return _course, test, _membership


def _criterion(
    request: Request, course_id: str, project_id: int, criterion_id: int
) -> tuple[Course, ManualCriterion, CourseMember]:
    _course, project, _membership = _project(request, course_id, project_id)
    criterion = get_object_or_404(
        ManualCriterion.objects.select_related("project__course"),
        pk=criterion_id,
        project=project,
    )
    return _course, criterion, _membership


# --- Serializers ---


class ProjectTestSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    kind = serializers.ChoiceField(choices=ProjectTest.Kind.choices, read_only=True)
    points = serializers.CharField(read_only=True)
    visibility = serializers.ChoiceField(choices=ProjectTest.Visibility.choices, read_only=True)
    timeout_seconds = serializers.IntegerField(read_only=True)
    source = serializers.CharField(read_only=True)  # type: ignore[assignment]
    cases = serializers.JSONField(read_only=True)
    target_function = serializers.CharField(read_only=True)
    revealed_fields = serializers.ListField(
        child=serializers.CharField(max_length=40), required=False
    )
    position = serializers.IntegerField(read_only=True)


class ManualCriterionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    stable_key = serializers.UUIDField(read_only=True)
    name = serializers.CharField(read_only=True)
    max_points = serializers.CharField(read_only=True)
    position = serializers.IntegerField(read_only=True)


class ProjectVersionRefSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    published_at = serializers.DateTimeField(read_only=True)
    published_by_email = serializers.CharField(allow_null=True, read_only=True)


class ProjectListItemSerializer(serializers.Serializer[dict[str, Any]]):
    """Compact list-row shape returned by the collection endpoint."""

    id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    assignment_name = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    lms_linked = serializers.BooleanField(read_only=True)
    state = serializers.ChoiceField(choices=CodeProject.State.choices, read_only=True)
    language = serializers.CharField(read_only=True)
    open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    attempt_limit = serializers.IntegerField(allow_null=True, read_only=True)
    revision = serializers.IntegerField(read_only=True)
    group_submissions = serializers.BooleanField(read_only=True)
    group_max_size = serializers.IntegerField(allow_null=True, read_only=True)
    allow_student_dependencies = serializers.BooleanField(read_only=True)
    active_version = ProjectVersionRefSerializer(allow_null=True, read_only=True)
    combined_total = serializers.CharField(read_only=True)
    points_match = serializers.BooleanField(read_only=True)
    submitted_count = serializers.IntegerField(read_only=True)
    enrolled_count = serializers.IntegerField(read_only=True)


class CodeLanguageSerializer(serializers.Serializer[dict[str, Any]]):
    """One language option for new-project creation (enabled only)."""

    name = serializers.CharField(read_only=True)
    # ``label`` collides with Field.label for mypy only; DRF collects it
    # as a declared field correctly (verified).
    label = serializers.CharField(read_only=True)  # type: ignore[assignment]
    required_packages_placeholder = serializers.CharField(read_only=True)


class ProjectTotalsSerializer(serializers.Serializer[dict[str, Any]]):
    test_total = serializers.CharField(read_only=True)
    criteria_total = serializers.CharField(read_only=True)
    combined_total = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    points_match = serializers.BooleanField(read_only=True)
    publish_blockers = serializers.ListField(child=serializers.CharField(), read_only=True)


class CodeProjectSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    assignment_id = serializers.IntegerField(read_only=True)
    assignment_name = serializers.CharField(read_only=True)
    external_assignment_id = serializers.CharField(read_only=True)
    points_possible = serializers.CharField(read_only=True)
    lms_linked = serializers.BooleanField(read_only=True)
    state = serializers.ChoiceField(choices=CodeProject.State.choices, read_only=True)
    language = serializers.CharField(read_only=True)
    open_at = serializers.DateTimeField(allow_null=True, read_only=True)
    due_at = serializers.DateTimeField(allow_null=True, read_only=True)
    attempt_limit = serializers.IntegerField(allow_null=True, read_only=True)
    cooldown = serializers.DurationField(allow_null=True, read_only=True)
    required_packages = serializers.ListField(child=serializers.CharField(), read_only=True)
    allow_student_dependencies = serializers.BooleanField(read_only=True)
    description = serializers.CharField(read_only=True)
    group_submissions = serializers.BooleanField(read_only=True)
    group_max_size = serializers.IntegerField(allow_null=True, read_only=True)
    regrade_request_window_days = serializers.IntegerField(allow_null=True, read_only=True)
    regrade_request_window_unlimited = serializers.BooleanField(read_only=True)
    allow_late_submissions = serializers.BooleanField(read_only=True)
    late_cutoff_at = serializers.DateTimeField(allow_null=True, read_only=True)
    late_penalty = serializers.JSONField(read_only=True)
    late_acceptance_deadline = serializers.DateTimeField(allow_null=True, read_only=True)
    revision = serializers.IntegerField(read_only=True)
    can_delete = serializers.BooleanField(read_only=True)
    delete_blocker = serializers.CharField(read_only=True, allow_null=True)
    can_change_language = serializers.BooleanField(read_only=True)
    language_change_blocker = serializers.CharField(read_only=True, allow_null=True)
    active_version = ProjectVersionRefSerializer(allow_null=True, read_only=True)
    tests = ProjectTestSerializer(many=True, read_only=True)
    manual_criteria = ManualCriterionSerializer(many=True, read_only=True)
    totals = ProjectTotalsSerializer(read_only=True)


class ProjectVersionSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    version = serializers.IntegerField(read_only=True)
    published_at = serializers.DateTimeField(read_only=True)
    published_by_email = serializers.CharField(allow_null=True, read_only=True)
    checksum = serializers.CharField(read_only=True)


class ProjectVersionDetailSerializer(ProjectVersionSerializer):
    snapshot = serializers.JSONField(read_only=True)


class _ProjectFieldsMixin(serializers.Serializer[dict[str, Any]]):
    """Shared project-config input fields."""

    open_at = serializers.DateTimeField(allow_null=True, required=False)
    due_at = serializers.DateTimeField(allow_null=True, required=False)
    attempt_limit = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    cooldown = serializers.DurationField(allow_null=True, required=False)
    required_packages = serializers.ListField(
        child=serializers.CharField(max_length=200), required=False
    )
    allow_student_dependencies = serializers.BooleanField(required=False)
    description = serializers.CharField(allow_blank=True, required=False)
    group_submissions = serializers.BooleanField(required=False)
    group_max_size = serializers.IntegerField(min_value=2, allow_null=True, required=False)
    regrade_request_window_days = serializers.IntegerField(
        min_value=0, allow_null=True, required=False
    )
    regrade_request_window_unlimited = serializers.BooleanField(required=False)
    allow_late_submissions = serializers.BooleanField(required=False)
    late_cutoff_at = serializers.DateTimeField(allow_null=True, required=False)
    late_penalty = serializers.JSONField(allow_null=True, required=False)
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class ProjectCreateSerializer(_ProjectFieldsMixin):
    assignment_id = serializers.IntegerField()
    # Optional; validated against the language registry in the service.
    # Published versions pin the runtime they were authored against.
    language = serializers.CharField(max_length=32, required=False, allow_blank=True)


class ProjectUpdateSerializer(_ProjectFieldsMixin):
    points_possible = serializers.DecimalField(max_digits=8, decimal_places=2, required=False)
    # Optional language change; validated against the registry and the
    # enabled-language gate in the service. Changing the language deletes
    # all draft tests, so a project with tests requires
    # ``confirm_language_change``; projects with submissions cannot change
    # language at all (published versions keep their pinned language).
    language = serializers.CharField(max_length=32, required=False)
    confirm_language_change = serializers.BooleanField(required=False)


class ProjectDuplicateSerializer(serializers.Serializer[dict[str, Any]]):
    """Duplicate an existing project's settings into this course.

    ``source_project_id`` may belong to any course the requester instructs
    (including this one); ``assignment_id`` must be an existing, unlinked
    assignment in the *target* course.
    """

    source_project_id = serializers.IntegerField(min_value=1)
    assignment_id = serializers.IntegerField(min_value=1)


class RevisionOnlySerializer(serializers.Serializer[dict[str, Any]]):
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class TestCreateSerializer(serializers.Serializer[dict[str, Any]]):
    name = serializers.CharField(max_length=200)
    kind = serializers.ChoiceField(choices=ProjectTest.Kind.choices)
    points = serializers.DecimalField(max_digits=8, decimal_places=2)
    visibility = serializers.ChoiceField(choices=ProjectTest.Visibility.choices, required=False)
    timeout_seconds = serializers.IntegerField(min_value=1, required=False)
    source = serializers.CharField(allow_blank=True, required=False, default="")  # type: ignore[assignment]
    cases = serializers.JSONField(required=False)
    target_function = serializers.CharField(
        max_length=200, allow_blank=True, required=False, default=""
    )
    revealed_fields = serializers.ListField(
        child=serializers.CharField(max_length=40), required=False
    )
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class TestUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    name = serializers.CharField(max_length=200, required=False)
    kind = serializers.ChoiceField(choices=ProjectTest.Kind.choices, required=False)
    points = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    visibility = serializers.ChoiceField(choices=ProjectTest.Visibility.choices, required=False)
    timeout_seconds = serializers.IntegerField(min_value=1, required=False)
    source = serializers.CharField(allow_blank=True, required=False)  # type: ignore[assignment]
    cases = serializers.JSONField(required=False)
    target_function = serializers.CharField(max_length=200, allow_blank=True, required=False)
    revealed_fields = serializers.ListField(
        child=serializers.CharField(max_length=40), required=False
    )
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class CriterionCreateSerializer(serializers.Serializer[dict[str, Any]]):
    name = serializers.CharField(max_length=200)
    max_points = serializers.DecimalField(max_digits=8, decimal_places=2)
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class CriterionUpdateSerializer(serializers.Serializer[dict[str, Any]]):
    name = serializers.CharField(max_length=200, required=False)
    max_points = serializers.DecimalField(
        max_digits=8, decimal_places=2, allow_null=True, required=False
    )
    expected_revision = serializers.IntegerField(min_value=0, required=False)


class ReorderSerializer(serializers.Serializer[dict[str, Any]]):
    """Permutation of existing row ids in the desired display order."""

    ids = serializers.ListField(child=serializers.IntegerField(min_value=1))
    expected_revision = serializers.IntegerField(min_value=0, required=False)


# --- Document builders ---


def _version_ref(version: ProjectVersion | None) -> dict[str, Any] | None:
    if version is None:
        return None
    return {
        "id": version.id,
        "version": version.version,
        "published_at": version.published_at,
        "published_by_email": (version.published_by.email if version.published_by else None),
    }


def _test_dict(test: ProjectTest) -> dict[str, Any]:
    return {
        "id": test.id,
        "name": test.name,
        "kind": test.kind,
        "points": services._decimal_str(test.points),
        "visibility": test.visibility,
        "timeout_seconds": test.timeout_seconds,
        "source": test.source,
        "cases": test.cases,
        "target_function": test.target_function,
        "revealed_fields": test.revealed_fields,
        "position": test.position,
    }


def _criterion_dict(criterion: ManualCriterion) -> dict[str, Any]:
    return {
        "id": criterion.id,
        "stable_key": str(criterion.stable_key),
        "name": criterion.name,
        "max_points": services._decimal_str(criterion.max_points),
        "position": criterion.position,
    }


def project_document(project: CodeProject) -> dict[str, Any]:
    """Full staff document: config, draft tests/criteria, totals, state."""
    totals = services.configuration_totals(project)
    has_attempts = project.attempts.exists()
    return {
        "id": project.id,
        "assignment_id": project.assignment_id,
        "assignment_name": project.assignment.name,
        "external_assignment_id": project.assignment.external_assignment_id,
        "points_possible": totals["points_possible"],
        "lms_linked": project.assignment.lms_linked,
        "state": project.state,
        "language": project.language,
        "open_at": project.open_at,
        "due_at": project.due_at,
        "attempt_limit": project.attempt_limit,
        "cooldown": project.cooldown,
        "required_packages": project.required_packages,
        "allow_student_dependencies": project.allow_student_dependencies,
        "description": project.description,
        "group_submissions": project.group_submissions,
        "group_max_size": project.group_max_size,
        "regrade_request_window_days": project.regrade_request_window_days,
        "regrade_request_window_unlimited": project.regrade_request_window_unlimited,
        "allow_late_submissions": project.allow_late_submissions,
        "late_cutoff_at": project.late_cutoff_at,
        "late_penalty": project.late_penalty,
        "late_acceptance_deadline": penalties_services.acceptance_deadline(
            project.due_at,
            allow_late=project.allow_late_submissions,
            cutoff=project.late_cutoff_at,
        ),
        "revision": project.revision,
        "can_delete": not has_attempts,
        "delete_blocker": (
            "Projects with submissions cannot be deleted." if has_attempts else None
        ),
        "can_change_language": not has_attempts and project.active_version_id is None,
        "language_change_blocker": (
            "The language cannot be changed after submissions exist."
            if has_attempts
            else "Unpublish the project before changing its language."
            if project.active_version_id is not None
            else None
        ),
        "active_version": _version_ref(project.active_version),
        "tests": [_test_dict(t) for t in project.tests.all()],
        "manual_criteria": [_criterion_dict(c) for c in project.manual_criteria.all()],
        "totals": totals,
    }


def _project_list_item(
    project: CodeProject, submitted_count: int, enrolled_count: int
) -> dict[str, Any]:
    """Compact list row — avoids ``project_document``'s ``can_delete``
    ``attempts.exists()`` query, which the list never displays."""
    totals = services.configuration_totals(project)
    return {
        "id": project.id,
        "assignment_id": project.assignment_id,
        "assignment_name": project.assignment.name,
        "points_possible": totals["points_possible"],
        "lms_linked": project.assignment.lms_linked,
        "state": project.state,
        "language": project.language,
        "open_at": project.open_at,
        "due_at": project.due_at,
        "attempt_limit": project.attempt_limit,
        "group_submissions": project.group_submissions,
        "group_max_size": project.group_max_size,
        "allow_student_dependencies": project.allow_student_dependencies,
        "revision": project.revision,
        "active_version": _version_ref(project.active_version),
        "combined_total": totals["combined_total"],
        "points_match": totals["points_match"],
        "submitted_count": submitted_count,
        "enrolled_count": enrolled_count,
    }


# --- Views ---


class ProjectListCreateView(APIView):
    """GET lists a course's code projects; POST creates one (staff)."""

    serializer_class = CodeProjectSerializer

    @extend_schema(responses={200: ProjectListItemSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        projects = list(
            CodeProject.objects.filter(course=course)
            .select_related("assignment", "active_version", "active_version__published_by")
            .prefetch_related("tests", "manual_criteria")
            .order_by("id")
        )
        # Distinct active learners with at least one attempt (any state —
        # a pending/failed attempt is still a submission) over the
        # course's active roster enrollments.
        submitted = {
            row["project_id"]: row["n"]
            for row in CodeAttempt.objects.filter(
                project__in=projects, enrollment__state=Enrollment.State.ACTIVE
            )
            .values("project_id")
            .annotate(n=Count("enrollment", distinct=True))
        }
        enrolled_count = Enrollment.objects.filter(
            course=course, state=Enrollment.State.ACTIVE
        ).count()
        return Response(
            [_project_list_item(p, submitted.get(p.id, 0), enrolled_count) for p in projects]
        )

    @extend_schema(request=ProjectCreateSerializer, responses={201: CodeProjectSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        serializer = ProjectCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        assignment = get_object_or_404(Assignment, pk=data["assignment_id"], course=course)
        project = services.create_project(
            course=course,
            assignment=assignment,
            language=data.get("language") or None,
            open_at=data.get("open_at"),
            due_at=data.get("due_at"),
            attempt_limit=data.get("attempt_limit"),
            cooldown=data.get("cooldown"),
            required_packages=data.get("required_packages"),
            allow_student_dependencies=bool(data.get("allow_student_dependencies", False)),
            description=data.get("description"),
            group_submissions=bool(data.get("group_submissions") or False),
            group_max_size=data.get("group_max_size"),
            regrade_request_window_days=data.get("regrade_request_window_days"),
            regrade_request_window_unlimited=bool(
                data.get("regrade_request_window_unlimited") or False
            ),
            allow_late_submissions=bool(data.get("allow_late_submissions") or False),
            late_cutoff_at=data.get("late_cutoff_at"),
            late_penalty=data.get("late_penalty"),
        )
        project = services.project_for(course, project.id)
        return Response(project_document(project), status=status.HTTP_201_CREATED)


class ProjectDuplicateView(APIView):
    """POST clones another project's settings/tests into this course.

    The requester must be course staff on the target side and an instructor
    in the source project's course; non-membership on either side is a 404
    like every other project endpoint. Only draft configuration is copied —
    never versions, attempts, scores, or history.
    """

    serializer_class = CodeProjectSerializer

    @extend_schema(request=ProjectDuplicateSerializer, responses={201: CodeProjectSerializer})
    def post(self, request: Request, course_id: str) -> Response:
        course, _membership = _course_and_member(request, course_id)
        serializer = ProjectDuplicateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        source = get_object_or_404(
            CodeProject.objects.select_related("course"),
            pk=data["source_project_id"],
        )
        source_membership = course_services.membership_for(cast(User, request.user), source.course)
        if source_membership is None:
            raise Http404
        if source_membership.role != CourseMember.Role.INSTRUCTOR:
            raise exceptions.PermissionDenied(
                "Duplication sources require instructor membership in the source course."
            )
        assignment = get_object_or_404(Assignment, pk=data["assignment_id"], course=course)
        project = services.duplicate_project(source=source, course=course, assignment=assignment)
        project = services.project_for(course, project.id)
        return Response(project_document(project), status=status.HTTP_201_CREATED)


class CodeLanguageListView(APIView):
    """GET the languages enabled for new code projects in this course.

    Availability is global (superuser-managed ``ProjectLanguageConfig``
    rows) but the endpoint is course-scoped like the rest of the
    project API so the create form can fetch it with the same
    membership check (ADR 0055).
    """

    @extend_schema(responses={200: CodeLanguageSerializer(many=True)})
    def get(self, request: Request, course_id: str) -> Response:
        _course, _membership = _course_and_member(request, course_id)
        return Response(languages.project_language_options())


class ProjectDetailView(APIView):
    """GET/PATCH/DELETE one code project (staff)."""

    serializer_class = CodeProjectSerializer

    @extend_schema(responses={200: CodeProjectSerializer})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        return Response(project_document(project))

    @extend_schema(request=ProjectUpdateSerializer, responses={200: CodeProjectSerializer})
    def patch(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = ProjectUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_project(
            project=project,
            expected_revision=data.get("expected_revision"),
            open_at=data.get("open_at"),
            open_at_set="open_at" in data,
            due_at=data.get("due_at"),
            due_at_set="due_at" in data,
            attempt_limit=data.get("attempt_limit"),
            attempt_limit_set="attempt_limit" in data,
            cooldown=data.get("cooldown"),
            cooldown_set="cooldown" in data,
            required_packages=data.get("required_packages"),
            required_packages_set="required_packages" in data,
            allow_student_dependencies=data.get("allow_student_dependencies"),
            allow_student_dependencies_set="allow_student_dependencies" in data,
            description=data.get("description"),
            description_set="description" in data,
            group_submissions=data.get("group_submissions"),
            group_submissions_set="group_submissions" in data,
            group_max_size=data.get("group_max_size"),
            group_max_size_set="group_max_size" in data,
            regrade_request_window_days=data.get("regrade_request_window_days"),
            regrade_request_window_days_set="regrade_request_window_days" in data,
            regrade_request_window_unlimited=data.get("regrade_request_window_unlimited"),
            regrade_request_window_unlimited_set=("regrade_request_window_unlimited" in data),
            language=data.get("language"),
            language_set="language" in data,
            confirm_language_change=data.get("confirm_language_change", False),
            allow_late_submissions=data.get("allow_late_submissions"),
            allow_late_submissions_set="allow_late_submissions" in data,
            late_cutoff_at=data.get("late_cutoff_at"),
            late_cutoff_at_set="late_cutoff_at" in data,
            late_penalty=data.get("late_penalty"),
            late_penalty_set="late_penalty" in data,
            points_possible=data.get("points_possible"),
            points_possible_set="points_possible" in data,
        )
        return Response(project_document(services.project_for(project.course, project.id)))

    @extend_schema(request=RevisionOnlySerializer, responses={204: None})
    def delete(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.delete_project(project=project, expected_revision=data.get("expected_revision"))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ProjectPublishView(APIView):
    """POST publishes a new immutable version; DELETE unpublishes."""

    serializer_class = CodeProjectSerializer

    @extend_schema(request=RevisionOnlySerializer, responses={200: CodeProjectSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.publish_project(
            project=project,
            actor=cast(User, request.user),
            expected_revision=data.get("expected_revision"),
        )
        return Response(project_document(services.project_for(project.course, project.id)))

    @extend_schema(request=RevisionOnlySerializer, responses={200: CodeProjectSerializer})
    def delete(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.unpublish_project(project=project, expected_revision=data.get("expected_revision"))
        return Response(project_document(services.project_for(project.course, project.id)))


class ProjectVersionListView(APIView):
    """GET the immutable published versions of a project (staff)."""

    serializer_class = ProjectVersionSerializer

    @extend_schema(responses={200: ProjectVersionSerializer(many=True)})
    def get(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        versions = services.versions_for(project)
        return Response(
            [
                {
                    "id": v.id,
                    "version": v.version,
                    "published_at": v.published_at,
                    "published_by_email": (v.published_by.email if v.published_by else None),
                    "checksum": v.checksum,
                }
                for v in versions
            ]
        )


class ProjectVersionDetailView(APIView):
    """GET one published version including its full snapshot (staff)."""

    serializer_class = ProjectVersionDetailSerializer

    @extend_schema(responses={200: ProjectVersionDetailSerializer})
    def get(self, request: Request, course_id: str, project_id: int, version_id: int) -> Response:
        _course, version, _membership = _version(request, course_id, project_id, version_id)
        return Response(
            {
                "id": version.id,
                "version": version.version,
                "published_at": version.published_at,
                "published_by_email": (
                    version.published_by.email if version.published_by else None
                ),
                "checksum": version.checksum,
                "snapshot": version.snapshot,
            }
        )


class TestCreateView(APIView):
    """POST a draft test on a project (staff)."""

    serializer_class = TestCreateSerializer

    @extend_schema(request=TestCreateSerializer, responses={201: CodeProjectSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = TestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.create_test(
            project=project,
            expected_revision=data.get("expected_revision"),
            name=data["name"],
            kind=data["kind"],
            points=data["points"],
            visibility=data.get("visibility", ProjectTest.Visibility.HIDDEN),
            timeout_seconds=data.get(
                "timeout_seconds",
                settings.CODE_PROJECT_DEFAULT_TEST_TIMEOUT_SECONDS,
            ),
            source=data.get("source", ""),
            cases=data.get("cases"),
            target_function=data.get("target_function", ""),
            revealed_fields=data.get("revealed_fields"),
        )
        return Response(
            project_document(services.project_for(project.course, project.id)),
            status=status.HTTP_201_CREATED,
        )


class TestDetailView(APIView):
    """PATCH/DELETE one draft test (staff)."""

    serializer_class = TestUpdateSerializer

    @extend_schema(request=TestUpdateSerializer, responses={200: CodeProjectSerializer})
    def patch(self, request: Request, course_id: str, project_id: int, test_id: int) -> Response:
        _course, test, _membership = _test(request, course_id, project_id, test_id)
        serializer = TestUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_test(
            test=test,
            expected_revision=data.get("expected_revision"),
            name=data.get("name"),
            kind=data.get("kind"),
            points=data.get("points"),
            points_set="points" in data,
            visibility=data.get("visibility"),
            timeout_seconds=data.get("timeout_seconds"),
            source=data.get("source"),
            source_set="source" in data,
            cases=data.get("cases"),
            cases_set="cases" in data,
            target_function=data.get("target_function"),
            target_function_set="target_function" in data,
            revealed_fields=data.get("revealed_fields"),
            revealed_fields_set="revealed_fields" in data,
        )
        return Response(
            project_document(services.project_for(test.project.course, test.project_id))
        )

    @extend_schema(request=RevisionOnlySerializer, responses={200: CodeProjectSerializer})
    def delete(self, request: Request, course_id: str, project_id: int, test_id: int) -> Response:
        _course, test, _membership = _test(request, course_id, project_id, test_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.delete_test(test=test, expected_revision=data.get("expected_revision"))
        return Response(
            project_document(services.project_for(test.project.course, test.project_id))
        )


class TestReorderView(APIView):
    """POST a new test ordering (staff); ids must be a full permutation."""

    serializer_class = CodeProjectSerializer

    @extend_schema(request=ReorderSerializer, responses={200: CodeProjectSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = ReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.reorder_tests(
            project=project,
            ordered_ids=data["ids"],
            expected_revision=data.get("expected_revision"),
        )
        return Response(project_document(services.project_for(project.course, project.id)))


class CriterionReorderView(APIView):
    """POST a new criterion ordering (staff); stable_keys are preserved."""

    serializer_class = CodeProjectSerializer

    @extend_schema(request=ReorderSerializer, responses={200: CodeProjectSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = ReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.reorder_criteria(
            project=project,
            ordered_ids=data["ids"],
            expected_revision=data.get("expected_revision"),
        )
        return Response(project_document(services.project_for(project.course, project.id)))


class CriterionCreateView(APIView):
    """POST a manual criterion on a project (staff)."""

    serializer_class = CriterionCreateSerializer

    @extend_schema(request=CriterionCreateSerializer, responses={201: CodeProjectSerializer})
    def post(self, request: Request, course_id: str, project_id: int) -> Response:
        _course, project, _membership = _project(request, course_id, project_id)
        serializer = CriterionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.create_criterion(
            project=project,
            expected_revision=data.get("expected_revision"),
            name=data["name"],
            max_points=data["max_points"],
        )
        return Response(
            project_document(services.project_for(project.course, project.id)),
            status=status.HTTP_201_CREATED,
        )


class CriterionDetailView(APIView):
    """PATCH/DELETE one manual criterion (staff)."""

    serializer_class = CriterionUpdateSerializer

    @extend_schema(request=CriterionUpdateSerializer, responses={200: CodeProjectSerializer})
    def patch(
        self, request: Request, course_id: str, project_id: int, criterion_id: int
    ) -> Response:
        _course, criterion, _membership = _criterion(request, course_id, project_id, criterion_id)
        serializer = CriterionUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.update_criterion(
            criterion=criterion,
            expected_revision=data.get("expected_revision"),
            name=data.get("name"),
            max_points=data.get("max_points"),
            max_points_set="max_points" in data,
        )
        return Response(
            project_document(services.project_for(criterion.project.course, criterion.project_id))
        )

    @extend_schema(request=RevisionOnlySerializer, responses={200: CodeProjectSerializer})
    def delete(
        self, request: Request, course_id: str, project_id: int, criterion_id: int
    ) -> Response:
        _course, criterion, _membership = _criterion(request, course_id, project_id, criterion_id)
        serializer = RevisionOnlySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = cast(dict[str, Any], serializer.validated_data)
        services.delete_criterion(
            criterion=criterion, expected_revision=data.get("expected_revision")
        )
        return Response(
            project_document(services.project_for(criterion.project.course, criterion.project_id))
        )
