"""Canvas-metadata sync prompts for code projects (ADR 0075).

Covers prompt creation on provider changes, the remember-decision rule
(a resolved prompt only re-opens when the provider value changes again),
accept/dismiss resolution, and the staff API surface.
"""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.adapter import ProviderAssignment
from apps.lms.models import Assignment
from apps.projects import services, sync_prompts
from apps.projects.models import CodeProject, ProjectSyncPrompt
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/code-project-sync-prompts"

OLD_DUE = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
NEW_DUE = datetime(2026, 3, 8, 12, 0, tzinfo=UTC)
NEWER_DUE = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p1",
        name="Project 1",
        points_possible=Decimal("10"),
        due_at=OLD_DUE,
    )


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def project(course: Course, assignment: Assignment) -> CodeProject:
    return services.create_project(course=course, assignment=assignment)


def _provider(due_at: datetime | None = NEW_DUE, points: str = "10") -> ProviderAssignment:
    return ProviderAssignment(
        provider_assignment_id="ext-p1",
        course_id="c1",
        name="Project 1",
        points_possible=Decimal(points),
        due_at=due_at,
    )


def _record(
    assignment: Assignment,
    provider: ProviderAssignment,
    changed: dict[str, object],
) -> None:
    sync_prompts.record_assignment_changes(
        assignment=assignment, provider_assignment=provider, changed_fields=changed
    )


# --- detection / remember semantics -----------------------------------------


@pytest.mark.django_db
def test_change_creates_pending_prompts(project: CodeProject, assignment: Assignment) -> None:
    _record(
        assignment,
        _provider(points="20"),
        {"due_at": OLD_DUE, "points_possible": Decimal("10")},
    )
    prompts = ProjectSyncPrompt.objects.filter(project=project)
    assert prompts.count() == 2
    due = prompts.get(field=ProjectSyncPrompt.Field.DUE_AT)
    assert due.status == ProjectSyncPrompt.Status.PENDING
    assert due.provider_value == NEW_DUE.isoformat()
    assert due.previous_provider_value == OLD_DUE.isoformat()
    points = prompts.get(field=ProjectSyncPrompt.Field.POINTS_POSSIBLE)
    assert points.provider_value == "20.00"
    assert points.previous_provider_value == "10.00"


@pytest.mark.django_db
def test_no_project_no_prompts(assignment: Assignment) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    assert ProjectSyncPrompt.objects.count() == 0


@pytest.mark.django_db
def test_dismissed_prompt_not_reasked_for_same_value(
    project: CodeProject, assignment: Assignment, instructor: User
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="dismiss", actor=instructor)
    # Same provider value on the next sync: decision remembered.
    _record(assignment, _provider(), {"due_at": NEW_DUE})
    prompt.refresh_from_db()
    assert prompt.status == ProjectSyncPrompt.Status.DISMISSED
    assert prompt.decided_by == instructor


@pytest.mark.django_db
def test_provider_change_reopens_dismissed_prompt(
    project: CodeProject, assignment: Assignment, instructor: User
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="dismiss", actor=instructor)
    # Canvas moves the date again -> ask again.
    _record(assignment, _provider(due_at=NEWER_DUE), {"due_at": NEW_DUE})
    prompt.refresh_from_db()
    assert prompt.status == ProjectSyncPrompt.Status.PENDING
    assert prompt.provider_value == NEWER_DUE.isoformat()
    assert prompt.previous_provider_value == NEW_DUE.isoformat()
    assert prompt.decided_by is None


@pytest.mark.django_db
def test_unchanged_sync_leaves_pending_prompt(project: CodeProject, assignment: Assignment) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    # A repeat sync reporting the same provider value does not churn it.
    _record(assignment, _provider(), {"due_at": NEW_DUE})
    prompt.refresh_from_db()
    assert prompt.status == ProjectSyncPrompt.Status.PENDING
    assert prompt.provider_value == NEW_DUE.isoformat()


# --- resolution ---------------------------------------------------------------


@pytest.mark.django_db
def test_accept_applies_provider_date(
    project: CodeProject, assignment: Assignment, instructor: User
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="accept", actor=instructor)
    project.refresh_from_db()
    assert project.due_at == NEW_DUE
    prompt.refresh_from_db()
    assert prompt.status == ProjectSyncPrompt.Status.ACCEPTED


@pytest.mark.django_db
def test_accept_points_rejected(
    project: CodeProject, assignment: Assignment, instructor: User
) -> None:
    _record(assignment, _provider(points="20"), {"points_possible": Decimal("10")})
    prompt = ProjectSyncPrompt.objects.get(
        project=project, field=ProjectSyncPrompt.Field.POINTS_POSSIBLE
    )
    with pytest.raises(exceptions.ValidationError):
        sync_prompts.resolve_sync_prompt(prompt=prompt, action="accept", actor=instructor)
    prompt.refresh_from_db()
    assert prompt.status == ProjectSyncPrompt.Status.PENDING


@pytest.mark.django_db
def test_double_resolve_conflicts(
    project: CodeProject, assignment: Assignment, instructor: User
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="dismiss", actor=instructor)
    with pytest.raises(ConflictError):
        sync_prompts.resolve_sync_prompt(prompt=prompt, action="accept", actor=instructor)


@pytest.mark.django_db
def test_accept_cleared_provider_date(
    project: CodeProject, assignment: Assignment, instructor: User
) -> None:
    project.due_at = NEW_DUE
    project.save(update_fields=["due_at"])
    _record(assignment, _provider(due_at=None), {"due_at": NEW_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="accept", actor=instructor)
    project.refresh_from_db()
    assert project.due_at is None


# --- API ----------------------------------------------------------------------


def _list_url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/"


def _resolve_url(course: Course, prompt: ProjectSyncPrompt) -> str:
    return f"{_list_url(course)}{prompt.pk}/resolve/"


@pytest.mark.django_db
def test_list_requires_membership(
    client: Client, course: Course, outsider: User, members: None
) -> None:
    client.force_login(outsider)
    assert client.get(_list_url(course)).status_code == 404
    client.force_login(User.objects.get(email="instructor@example.com"))
    resp = client.get(_list_url(course))
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.django_db
def test_list_returns_pending_only(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    instructor: User,
    members: None,
) -> None:
    _record(
        assignment,
        _provider(points="20"),
        {"due_at": OLD_DUE, "points_possible": Decimal("10")},
    )
    points_prompt = ProjectSyncPrompt.objects.get(
        project=project, field=ProjectSyncPrompt.Field.POINTS_POSSIBLE
    )
    sync_prompts.resolve_sync_prompt(prompt=points_prompt, action="dismiss", actor=instructor)
    client.force_login(instructor)
    resp = client.get(_list_url(course))
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["field"] == "due_at"
    assert rows[0]["provider_value"] == NEW_DUE.isoformat()
    assert rows[0]["project_value"] is None  # project has no due date set


@pytest.mark.django_db
def test_resolve_endpoint_accept_and_dismiss(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    instructor: User,
    members: None,
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    _record(assignment, _provider(points="20"), {"points_possible": Decimal("10")})
    due_prompt = ProjectSyncPrompt.objects.get(
        project=project, field=ProjectSyncPrompt.Field.DUE_AT
    )
    points_prompt = ProjectSyncPrompt.objects.get(
        project=project, field=ProjectSyncPrompt.Field.POINTS_POSSIBLE
    )
    client.force_login(instructor)
    resp = client.post(
        _resolve_url(course, due_prompt),
        data=json.dumps({"action": "accept"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    project.refresh_from_db()
    assert project.due_at == NEW_DUE
    # Points prompts cannot be accepted.
    resp = client.post(
        _resolve_url(course, points_prompt),
        data=json.dumps({"action": "accept"}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    resp = client.post(
        _resolve_url(course, points_prompt),
        data=json.dumps({"action": "dismiss"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    points_prompt.refresh_from_db()
    assert points_prompt.status == ProjectSyncPrompt.Status.DISMISSED
    # Resolved prompts leave the pending list.
    resp = client.get(_list_url(course))
    assert resp.json() == []


@pytest.mark.django_db
def test_ta_can_list_and_resolve(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    ta: User,
    members: None,
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    client.force_login(ta)
    assert client.get(_list_url(course)).status_code == 200
    resp = client.post(
        _resolve_url(course, prompt),
        data=json.dumps({"action": "dismiss"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    prompt.refresh_from_db()
    assert prompt.status == ProjectSyncPrompt.Status.DISMISSED
    assert prompt.decided_by == ta


@pytest.mark.django_db
def test_accept_open_at_applies_provider_date(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    instructor: User,
    members: None,
) -> None:
    unlock = datetime(2026, 2, 20, 9, 0, tzinfo=UTC)
    provider = ProviderAssignment(
        provider_assignment_id="ext-p1",
        course_id="c1",
        name="Project 1",
        points_possible=Decimal("10"),
        unlock_at=unlock,
    )
    _record(assignment, provider, {"unlock_at": None})
    prompt = ProjectSyncPrompt.objects.get(project=project, field=ProjectSyncPrompt.Field.OPEN_AT)
    client.force_login(instructor)
    resp = client.post(
        _resolve_url(course, prompt),
        data=json.dumps({"action": "accept"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    project.refresh_from_db()
    assert project.open_at == unlock


@pytest.mark.django_db
def test_accept_violating_schedule_stays_pending(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    instructor: User,
    members: None,
) -> None:
    # Project opens after the Canvas due date: accepting due_at violates
    # due_at > open_at, so the prompt must remain pending (ADR 0075).
    project.open_at = NEW_DUE + timedelta(days=1)
    project.save(update_fields=["open_at"])
    _record(assignment, _provider(due_at=NEW_DUE), {"due_at": OLD_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    client.force_login(instructor)
    resp = client.post(
        _resolve_url(course, prompt),
        data=json.dumps({"action": "accept"}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    prompt.refresh_from_db()
    assert prompt.status == ProjectSyncPrompt.Status.PENDING
    project.refresh_from_db()
    assert project.due_at is None


@pytest.mark.django_db
def test_resolve_rejects_outsider_and_bad_action(
    client: Client,
    course: Course,
    assignment: Assignment,
    project: CodeProject,
    outsider: User,
    members: None,
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = ProjectSyncPrompt.objects.get(project=project)
    client.force_login(outsider)
    assert (
        client.post(
            _resolve_url(course, prompt),
            data=json.dumps({"action": "dismiss"}),
            content_type="application/json",
        ).status_code
        == 404
    )
    instructor = User.objects.get(email="instructor@example.com")
    client.force_login(instructor)
    assert (
        client.post(
            _resolve_url(course, prompt),
            data=json.dumps({"action": "maybe"}),
            content_type="application/json",
        ).status_code
        == 400
    )
