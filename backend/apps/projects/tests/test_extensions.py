"""ADR 0069 code-project extension tests.

Covers instructor-only management API, target/grant validation, and
submission-scope enforcement for extra attempts and extended deadlines.
"""

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.projects import extensions, services, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectExtension,
    ProjectGroup,
    ProjectGroupMember,
    ProjectTest,
)
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/code-project-extensions"
LEARNER_BASE = "/api/v1/learner/courses/{course}/code-projects"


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
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p1",
        name="Project 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-owner@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://extensions.fake.invalid",
    )


def _enrollment(course: Course, connection: LmsConnection, tag: str, name: str) -> Enrollment:
    student = Student.objects.create(connection=connection, provider_user_id=f"s-{tag}", name=name)
    return Enrollment.objects.create(course=course, student=student)


def _learner(
    course: Course, connection: LmsConnection, tag: str, name: str
) -> tuple[User, Enrollment]:
    enrollment = _enrollment(course, connection, tag, name)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=name)
    return user, enrollment


def _project(course: Course, assignment: Assignment, **kwargs: Any) -> CodeProject:
    kwargs.setdefault("open_at", timezone.now() - timedelta(days=1))
    kwargs.setdefault("due_at", timezone.now() + timedelta(days=7))
    return services.create_project(course=course, assignment=assignment, **kwargs)


def _published_project(
    course: Course, assignment: Assignment, owner: User, **kwargs: Any
) -> CodeProject:
    project = _project(course, assignment, **kwargs)
    services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("7.00"),
        source="def test_x(): pass",
    )
    services.create_criterion(project=project, name="style", max_points=Decimal("3.00"))
    services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    return project


def _attempt(
    project: CodeProject,
    enrollment: Enrollment,
    *,
    group: ProjectGroup | None = None,
    number: int = 1,
) -> CodeAttempt:
    assert project.active_version is not None
    return CodeAttempt.objects.create(
        project=project,
        enrollment=enrollment,
        group=group,
        project_version=project.active_version,
        attempt_number=number,
        archive_checksum=f"sum-{project.pk}-{enrollment.pk}-{group.pk if group else 0}-{number}",
        archive_size=1,
        state=CodeAttempt.State.COMPLETED,
    )


def _url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/"


def _detail(course: Course, extension: ProjectExtension) -> str:
    return f"{_url(course)}{extension.pk}/"


# --- API authorization + document shape ---


def test_instructor_crud_extension_api(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    connection: LmsConnection,
) -> None:
    project = _project(course, assignment, attempt_limit=3)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    extended_due = (timezone.now() + timedelta(days=10)).isoformat()
    client.force_login(instructor)

    resp = client.post(
        _url(course),
        data=json.dumps(
            {
                "project_id": project.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extra_attempts": 2,
                "extended_due_at": extended_due,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    doc = resp.json()
    assert doc["project_id"] == project.pk
    assert doc["target"] == {
        "type": "student",
        "id": enrollment.pk,
        "name": "Ada",
        "members": [],
    }
    assert doc["extra_attempts"] == 2
    assert doc["effective_attempt_limit"] == 5
    assert doc["effective_due_at"] is not None
    extension_id = doc["id"]

    resp = client.get(_url(course))
    assert resp.status_code == 200
    assert [row["id"] for row in resp.json()] == [extension_id]

    resp = client.patch(
        _detail(course, ProjectExtension.objects.get(pk=extension_id)),
        data=json.dumps({"extra_attempts": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["extra_attempts"] == 1
    assert resp.json()["effective_attempt_limit"] == 4

    resp = client.delete(_detail(course, ProjectExtension.objects.get(pk=extension_id)))
    assert resp.status_code == 204
    assert client.get(_url(course)).json() == []


def test_ta_can_read_but_not_mutate_extensions(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    members: None,
    connection: LmsConnection,
) -> None:
    project = _project(course, assignment)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    extension = extensions.create_extension(
        project=project,
        target_type="student",
        target_id=enrollment.pk,
        extra_attempts=1,
        actor=instructor,
    )
    client.force_login(ta)
    assert client.get(_url(course)).status_code == 200
    resp = client.post(
        _url(course),
        data=json.dumps(
            {
                "project_id": project.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extra_attempts": 1,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 403
    resp = client.patch(
        _detail(course, extension),
        data=json.dumps({"extra_attempts": 2}),
        content_type="application/json",
    )
    assert resp.status_code == 403
    resp = client.delete(_detail(course, extension))
    assert resp.status_code == 403


def test_extension_api_requires_membership(
    client: Client, course: Course, assignment: Assignment, outsider: User, members: None
) -> None:
    project = _project(course, assignment)
    client.force_login(outsider)
    assert client.get(_url(course)).status_code == 404
    resp = client.post(
        _url(course),
        data=json.dumps(
            {
                "project_id": project.pk,
                "target_type": "student",
                "target_id": 1,
                "extra_attempts": 1,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 404


# --- Service validation ---


def test_create_extension_requires_a_grant(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    with pytest.raises(exceptions.ValidationError):
        extensions.create_extension(project=project, target_type="student", target_id=enrollment.pk)


def test_extended_due_must_be_later_than_project_due(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    due = timezone.now() + timedelta(days=7)
    project = _project(course, assignment, due_at=due)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    with pytest.raises(exceptions.ValidationError):
        extensions.create_extension(
            project=project,
            target_type="student",
            target_id=enrollment.pk,
            extended_due_at=due - timedelta(minutes=1),
        )


def test_duplicate_student_extension_conflicts(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    extensions.create_extension(
        project=project, target_type="student", target_id=enrollment.pk, extra_attempts=1
    )
    with pytest.raises(ConflictError):
        extensions.create_extension(
            project=project,
            target_type="student",
            target_id=enrollment.pk,
            extended_due_at=timezone.now() + timedelta(days=8),
        )


def test_group_extension_targets_existing_project_group(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment, group_submissions=True, group_max_size=2)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    group = ProjectGroup.objects.create(project=project)
    ProjectGroupMember.objects.create(project=project, group=group, enrollment=enrollment)
    extension = extensions.create_extension(
        project=project, target_type="group", target_id=group.pk, extra_attempts=2
    )
    assert extension.group_id == group.pk
    assert extension.target_kind == "group"


def test_group_extension_requires_group_submissions(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    group = ProjectGroup.objects.create(project=project)
    ProjectGroupMember.objects.create(project=project, group=group, enrollment=enrollment)
    with pytest.raises(exceptions.ValidationError):
        extensions.create_extension(
            project=project, target_type="group", target_id=group.pk, extra_attempts=1
        )


def test_learner_target_resolves_to_group_when_grouped(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment, group_submissions=True, group_max_size=2)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    group = ProjectGroup.objects.create(project=project)
    ProjectGroupMember.objects.create(project=project, group=group, enrollment=enrollment)
    extension = extensions.create_extension(
        project=project, target_type="learner", target_id=enrollment.pk, extra_attempts=1
    )
    assert extension.group_id == group.pk
    assert extension.enrollment_id is None


def test_learner_target_resolves_to_student_when_ungrouped(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment, group_submissions=True, group_max_size=2)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    extension = extensions.create_extension(
        project=project, target_type="learner", target_id=enrollment.pk, extra_attempts=1
    )
    assert extension.enrollment_id == enrollment.pk
    assert extension.group_id is None


def test_learner_target_uses_student_scope_when_groups_disabled(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    group = ProjectGroup.objects.create(project=project)
    ProjectGroupMember.objects.create(project=project, group=group, enrollment=enrollment)
    extension = extensions.create_extension(
        project=project, target_type="learner", target_id=enrollment.pk, extra_attempts=1
    )
    assert extension.enrollment_id == enrollment.pk
    assert extension.group_id is None


def test_learner_target_duplicate_group_extension_conflicts(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment, group_submissions=True, group_max_size=2)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    group = ProjectGroup.objects.create(project=project)
    ProjectGroupMember.objects.create(project=project, group=group, enrollment=enrollment)
    extensions.create_extension(
        project=project, target_type="group", target_id=group.pk, extra_attempts=1
    )
    with pytest.raises(ConflictError):
        extensions.create_extension(
            project=project, target_type="learner", target_id=enrollment.pk, extra_attempts=1
        )


def test_api_learner_target_resolves_group(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    connection: LmsConnection,
) -> None:
    project = _project(course, assignment, group_submissions=True, group_max_size=2)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    group = ProjectGroup.objects.create(project=project)
    ProjectGroupMember.objects.create(project=project, group=group, enrollment=enrollment)
    client.force_login(instructor)
    resp = client.post(
        _url(course),
        data=json.dumps(
            {
                "project_id": project.pk,
                "target_type": "learner",
                "target_id": enrollment.pk,
                "extra_attempts": 1,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["target"]["type"] == "group"
    assert resp.json()["target"]["id"] == group.pk


def test_update_tolerates_elapsed_extended_due(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    project = _project(course, assignment)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    assert project.due_at is not None
    extension = extensions.create_extension(
        project=project,
        target_type="student",
        target_id=enrollment.pk,
        extra_attempts=1,
        extended_due_at=project.due_at + timedelta(days=1),
    )
    # Simulate the deadline elapsing: the stored value is now stale but
    # unchanged, so editing the attempts grant must still succeed.
    ProjectExtension.objects.filter(pk=extension.pk).update(
        extended_due_at=timezone.now() - timedelta(hours=1)
    )
    extension.refresh_from_db()
    updated = extensions.update_extension(
        extension=extension, extra_attempts=2, extra_attempts_set=True
    )
    assert updated.extra_attempts == 2
    # Supplying a *new* invalid due value is still rejected.
    with pytest.raises(exceptions.ValidationError):
        extensions.update_extension(
            extension=updated,
            extended_due_at=timezone.now() - timedelta(hours=1),
            extended_due_at_set=True,
        )


# --- Submission-scope enforcement ---


def test_extra_attempts_extend_individual_limit(
    course: Course,
    assignment: Assignment,
    instructor: User,
    connection: LmsConnection,
) -> None:
    project = _published_project(course, assignment, instructor, attempt_limit=1)
    enrollment = _enrollment(course, connection, "ada", "Ada")
    _attempt(project, enrollment)

    with pytest.raises(ConflictError):
        submissions.check_eligibility(project, enrollment)

    extensions.create_extension(
        project=project, target_type="student", target_id=enrollment.pk, extra_attempts=1
    )
    submissions.check_eligibility(project, enrollment)


def test_extended_due_allows_submission_after_project_due(
    course: Course,
    assignment: Assignment,
    instructor: User,
    connection: LmsConnection,
) -> None:
    project = _published_project(
        course,
        assignment,
        instructor,
        open_at=timezone.now() - timedelta(days=2),
        due_at=timezone.now() - timedelta(days=1),
    )
    enrollment = _enrollment(course, connection, "ada", "Ada")

    with pytest.raises(ConflictError):
        submissions.check_eligibility(project, enrollment)

    extensions.create_extension(
        project=project,
        target_type="student",
        target_id=enrollment.pk,
        extended_due_at=timezone.now() + timedelta(days=1),
    )
    submissions.check_eligibility(project, enrollment)


def test_group_extension_applies_to_group_scope_only(
    course: Course,
    assignment: Assignment,
    instructor: User,
    connection: LmsConnection,
) -> None:
    project = _published_project(
        course,
        assignment,
        instructor,
        attempt_limit=1,
        group_submissions=True,
        group_max_size=2,
    )
    enroll_a = _enrollment(course, connection, "ada", "Ada")
    enroll_b = _enrollment(course, connection, "ben", "Ben")
    group = ProjectGroup.objects.create(project=project)
    ProjectGroupMember.objects.create(project=project, group=group, enrollment=enroll_a)
    ProjectGroupMember.objects.create(project=project, group=group, enrollment=enroll_b)
    _attempt(project, enroll_a, group=group)

    # An individual extension does not leak into the shared group scope.
    extensions.create_extension(
        project=project, target_type="student", target_id=enroll_b.pk, extra_attempts=5
    )
    with pytest.raises(ConflictError):
        submissions.check_eligibility(project, enroll_b, group)

    extensions.create_extension(
        project=project, target_type="group", target_id=group.pk, extra_attempts=1
    )
    submissions.check_eligibility(project, enroll_b, group)


def test_learner_project_list_reports_effective_extension(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    connection: LmsConnection,
) -> None:
    extended_due = timezone.now() + timedelta(days=10)
    project = _published_project(
        course,
        assignment,
        instructor,
        attempt_limit=2,
        due_at=timezone.now() + timedelta(days=7),
    )
    user, enrollment = _learner(course, connection, "ada", "Ada")
    extensions.create_extension(
        project=project,
        target_type="student",
        target_id=enrollment.pk,
        extra_attempts=3,
        extended_due_at=extended_due,
    )
    client.force_login(user)
    resp = client.get(f"{LEARNER_BASE.format(course=course.pk)}/")
    assert resp.status_code == 200, resp.content
    row = resp.json()[0]
    assert row["has_extension"] is True
    assert row["attempt_limit"] == 5
    assert row["due_at"] is not None
    assert project.due_at is not None
    assert row["due_at"] > project.due_at.isoformat()
