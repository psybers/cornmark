"""ADR 0064 project group submissions tests.

Covers group settings validation, learner membership management,
submission scoping (shared attempt history/limits/cooldowns/numbering),
staff group correction endpoints, and best-attempt selection fan-out.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.projects import groups, selection, services, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectGroup,
    ProjectTest,
    TestRun,
)
from apps.projects.submissions_api import _learner_attempt_dict, _learner_attempts_qs
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/code-projects"
LEARNER_BASE = "/api/v1/learner/courses/{course}/code-projects"


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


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
    )


@pytest.fixture
def members(course: Course, owner: User) -> None:
    CourseMember.objects.create(course=course, user=owner, role=CourseMember.Role.INSTRUCTOR)


@pytest.fixture
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-owner@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://groups.fake.invalid",
    )


def _learner(
    course: Course, connection: LmsConnection, tag: str, name: str
) -> tuple[User, Enrollment]:
    student = Student.objects.create(connection=connection, provider_user_id=f"s-{tag}", name=name)
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=name)
    return user, enrollment


def _published_project(
    course: Course,
    assignment: Assignment,
    owner: User,
    **kwargs: Any,
) -> CodeProject:
    project = services.create_project(course=course, assignment=assignment, **kwargs)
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


def _prepare(
    project: CodeProject, filename: str = "solution.py", data: bytes | None = None
) -> submissions.PreparedSubmission:
    return submissions.prepare_submission(
        project=project,
        filename=filename,
        data=data if data is not None else b"print(1)\n",
    )


def _group_project(
    course: Course, assignment: Assignment, owner: User, **kwargs: Any
) -> CodeProject:
    kwargs.setdefault("group_submissions", True)
    kwargs.setdefault("group_max_size", 3)
    return _published_project(course, assignment, owner, **kwargs)


def _completed_attempt(attempt: CodeAttempt) -> None:
    """Mark an attempt completed with full current-version TestRun coverage."""
    project = attempt.project
    version = attempt.project_version
    snapshot_tests = {
        str(t["id"]): t for t in (version.snapshot.get("tests") or []) if isinstance(t, dict)
    }
    for test in project.tests.all():
        spec = snapshot_tests[str(test.id)]
        points = Decimal(str(spec["points"]))
        TestRun.objects.create(
            attempt=attempt,
            project_version=version,
            test_ref=str(test.id),
            name=test.name,
            kind=test.kind,
            points=points,
            status=TestRun.Status.PASSED,
            score=points,
            details={"exit_code": 0},
        )
    CodeAttempt.objects.filter(pk=attempt.pk).update(
        state=CodeAttempt.State.COMPLETED, finished_at=timezone.now()
    )
    attempt.refresh_from_db()


# --- Settings validation ---


def test_group_settings_require_max_size(
    course: Course, assignment: Assignment, owner: User
) -> None:
    def extra_assignment(tag: str) -> Assignment:
        return Assignment.objects.create(
            course=course,
            external_assignment_id=f"ext-{tag}",
            name=f"P {tag}",
            points_possible=Decimal("10"),
        )

    with pytest.raises(exceptions.ValidationError):
        services.create_project(course=course, assignment=assignment, group_submissions=True)
    with pytest.raises(exceptions.ValidationError):
        services.create_project(
            course=course,
            assignment=extra_assignment("b"),
            group_submissions=True,
            group_max_size=1,
        )
    project = services.create_project(
        course=course,
        assignment=assignment,
        group_submissions=True,
        group_max_size=2,
    )
    assert project.group_submissions and project.group_max_size == 2
    # Enabling on an existing project without a size is rejected; a
    # valid size persists, and disabling clears the requirement.
    plain = services.create_project(course=course, assignment=extra_assignment("c"))
    with pytest.raises(exceptions.ValidationError):
        services.update_project(project=plain, group_submissions=True, group_submissions_set=True)
    services.update_project(
        project=plain,
        group_submissions=True,
        group_submissions_set=True,
        group_max_size=4,
        group_max_size_set=True,
    )
    plain.refresh_from_db()
    assert plain.group_submissions and plain.group_max_size == 4
    services.update_project(project=plain, group_submissions=False, group_submissions_set=True)
    plain.refresh_from_db()
    assert not plain.group_submissions


# --- Learner membership service ---


def test_learner_add_creates_group_and_enforces_max(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    _ub, enroll_b = _learner(course, connection, "b", "Ben")
    _uc, enroll_c = _learner(course, connection, "c", "Cid")
    project = _group_project(course, assignment, owner, group_max_size=2)

    doc = groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    assert doc["group"] is not None
    assert {m["enrollment_id"] for m in doc["group"]["members"]} == {
        enroll_a.pk,
        enroll_b.pk,
    }
    # At max size: a third add is rejected.
    with pytest.raises(exceptions.ValidationError):
        groups.learner_add_member(
            project=project,
            enrollment=enroll_a,
            actor=user_a,
            target_enrollment_id=enroll_c.pk,
        )
    # Candidates exclude grouped students.
    state = groups.learner_group_document(project, enroll_a)
    assert [c["enrollment_id"] for c in state["candidates"]] == [enroll_c.pk]
    assert state["enrollment_id"] == enroll_a.pk


def test_learner_cannot_add_self_or_grouped_student(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    _ub, enroll_b = _learner(course, connection, "b", "Ben")
    user_c, enroll_c = _learner(course, connection, "c", "Cid")
    project = _group_project(course, assignment, owner)
    groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    # Self-add rejected.
    with pytest.raises(exceptions.ValidationError):
        groups.learner_add_member(
            project=project,
            enrollment=enroll_a,
            actor=user_a,
            target_enrollment_id=enroll_a.pk,
        )
    # Already-grouped student cannot join a second group.
    with pytest.raises(ConflictError):
        groups.learner_add_member(
            project=project,
            enrollment=enroll_c,
            actor=user_c,
            target_enrollment_id=enroll_a.pk,
        )
    # Unknown enrollment rejected.
    with pytest.raises(exceptions.ValidationError):
        groups.learner_add_member(
            project=project,
            enrollment=enroll_a,
            actor=user_a,
            target_enrollment_id=999999,
        )


def test_learner_remove_member(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    _ub, enroll_b = _learner(course, connection, "b", "Ben")
    project = _group_project(course, assignment, owner)
    groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    # Self-removal is rejected — a member leaves only when a teammate
    # or staff removes them.
    with pytest.raises(exceptions.ValidationError):
        groups.learner_remove_member(
            project=project, enrollment=enroll_b, target_enrollment_id=enroll_b.pk
        )
    assert groups.group_for(project, enroll_b) is not None
    # A teammate removes B: A remains in a one-member group.
    groups.learner_remove_member(
        project=project, enrollment=enroll_a, target_enrollment_id=enroll_b.pk
    )
    assert groups.group_for(project, enroll_b) is None
    assert groups.group_for(project, enroll_a) is not None
    # Removing a non-member is a 404.
    with pytest.raises(exceptions.NotFound):
        groups.learner_remove_member(
            project=project, enrollment=enroll_b, target_enrollment_id=enroll_a.pk
        )


# --- Learner API ---


def _group_url(course: Course, project: CodeProject) -> str:
    return f"{LEARNER_BASE.format(course=course.pk)}/{project.pk}/group/"


def test_learner_group_api_flow(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    user_b, enroll_b = _learner(course, connection, "b", "Ben")
    _uc, enroll_c = _learner(course, connection, "c", "Cid")
    project = _group_project(course, assignment, owner)
    client = Client()
    client.force_login(user_a)

    resp = client.get(_group_url(course, project))
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["enabled"] is True
    assert doc["group_max_size"] == 3
    assert doc["enrollment_id"] == enroll_a.pk
    assert doc["group"] is None
    assert {c["enrollment_id"] for c in doc["candidates"]} == {enroll_b.pk, enroll_c.pk}

    # Add B → group of two.
    resp = client.post(
        f"{_group_url(course, project)}members/",
        {"enrollment_id": enroll_b.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert {m["enrollment_id"] for m in resp.json()["group"]["members"]} == {
        enroll_a.pk,
        enroll_b.pk,
    }
    # Candidates now exclude grouped students.
    assert [c["enrollment_id"] for c in resp.json()["candidates"]] == [enroll_c.pk]

    # Self-removal is rejected; a teammate can remove the caller instead.
    resp = client.delete(f"{_group_url(course, project)}members/{enroll_a.pk}/")
    assert resp.status_code == 400
    b_client = Client()
    b_client.force_login(user_b)
    resp = b_client.delete(f"{_group_url(course, project)}members/{enroll_a.pk}/")
    assert resp.status_code == 200
    assert {m["enrollment_id"] for m in resp.json()["group"]["members"]} == {enroll_b.pk}
    # A is now ungrouped.
    resp = client.get(_group_url(course, project))
    assert resp.json()["group"] is None

    # Non-learners get 404.
    staff_client = Client()
    staff_client.force_login(owner)
    assert staff_client.get(_group_url(course, project)).status_code == 404


# --- Submission scoping ---


def test_group_submission_shared_limit_and_visibility(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    user_b, enroll_b = _learner(course, connection, "b", "Ben")
    user_c, _enroll_c = _learner(course, connection, "c", "Cid")
    project = _group_project(course, assignment, owner, attempt_limit=1)
    groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )

    attempt, created = submissions.submit_attempt(
        user=user_a, project=project, prepared=_prepare(project)
    )
    assert created and attempt.group_id is not None
    assert attempt.enrollment_id == enroll_a.pk
    # Group scope shares the limit: B cannot submit either.
    with pytest.raises(ConflictError):
        submissions.submit_attempt(
            user=user_b, project=project, prepared=_prepare(project, "b.py", b"y=2\n")
        )
    # C (ungrouped) submits individually — group settings don't block solo work.
    solo, created_c = submissions.submit_attempt(
        user=user_c, project=project, prepared=_prepare(project, "c.py", b"z=3\n")
    )
    assert created_c and solo.group_id is None

    # B sees the group's shared attempt in their learner list; C's solo
    # attempt stays private to C.
    b_attempt_ids = set(_learner_attempts_qs(project, enroll_b).values_list("id", flat=True))
    assert attempt.pk in b_attempt_ids
    assert solo.pk not in b_attempt_ids


def test_group_attempt_numbering_and_idempotency_per_scope(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    user_b, enroll_b = _learner(course, connection, "b", "Ben")
    user_c, _enroll_c = _learner(course, connection, "c", "Cid")
    project = _group_project(course, assignment, owner)
    groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    first, _ = submissions.submit_attempt(
        user=user_a, project=project, prepared=_prepare(project), submission_key="k1"
    )
    # B's submission continues the group's numbering.
    second, _ = submissions.submit_attempt(
        user=user_b, project=project, prepared=_prepare(project, "b.py", b"y=2\n")
    )
    assert second.attempt_number == 2 and second.group_id == first.group_id
    # C's solo numbering is independent.
    solo, _ = submissions.submit_attempt(
        user=user_c,
        project=project,
        prepared=_prepare(project, "c.py", b"z=3\n"),
    )
    assert solo.attempt_number == 1 and solo.group_id is None
    # The group shares one idempotency scope: B replaying the group's
    # key with the same content returns A's attempt, and with different
    # content conflicts — keys are per submission scope, not per member.
    same, created_same = submissions.submit_attempt(
        user=user_b,
        project=project,
        prepared=_prepare(project),
        submission_key="k1",
    )
    assert not created_same and same.pk == first.pk
    with pytest.raises(ConflictError):
        submissions.submit_attempt(
            user=user_b,
            project=project,
            prepared=_prepare(project, "b2.py", b"w=4\n"),
            submission_key="k1",
        )


def test_member_leave_resplits_submission_scope(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    user_b, enroll_b = _learner(course, connection, "b", "Ben")
    project = _group_project(course, assignment, owner)
    groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    group_attempt, _ = submissions.submit_attempt(
        user=user_a, project=project, prepared=_prepare(project)
    )
    # A removes B; their next submission is individual and does not
    # count toward (or see) the group's shared history.
    groups.learner_remove_member(
        project=project, enrollment=enroll_a, target_enrollment_id=enroll_b.pk
    )
    solo, _ = submissions.submit_attempt(
        user=user_b, project=project, prepared=_prepare(project, "b.py", b"y=2\n")
    )
    assert solo.group_id is None and solo.attempt_number == 1
    b_ids = set(_learner_attempts_qs(project, enroll_b).values_list("id", flat=True))
    assert solo.pk in b_ids and group_attempt.pk not in b_ids


# --- Staff API ---


def _staff_groups_url(course: Course, project: CodeProject) -> str:
    return f"{BASE.format(course=course.pk)}/{project.pk}/groups/"


def test_staff_group_endpoints(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    _ua, enroll_a = _learner(course, connection, "a", "Ada")
    _ub, enroll_b = _learner(course, connection, "b", "Ben")
    _uc, enroll_c = _learner(course, connection, "c", "Cid")
    project = _group_project(course, assignment, owner)
    client = Client()
    client.force_login(owner)
    base = _staff_groups_url(course, project)

    resp = client.get(base)
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["groups"] == []
    assert {s["enrollment_id"]: s["group_id"] for s in doc["students"]} == {
        enroll_a.pk: None,
        enroll_b.pk: None,
        enroll_c.pk: None,
    }

    # Create a group.
    resp = client.post(
        base,
        {"member_enrollment_ids": [enroll_a.pk, enroll_b.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 201
    group_id = resp.json()["id"]

    # Duplicate ids rejected; unknown ids rejected.
    resp = client.post(
        base,
        {"member_enrollment_ids": [enroll_c.pk, enroll_c.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 400
    resp = client.post(base, {"member_enrollment_ids": [999999]}, content_type="application/json")
    assert resp.status_code == 400
    # C is free; A is already grouped → conflict.
    resp = client.post(
        base,
        {"member_enrollment_ids": [enroll_c.pk, enroll_a.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 409

    # Replace members via PUT.
    resp = client.put(
        f"{base}{group_id}/members/",
        {"member_enrollment_ids": [enroll_b.pk, enroll_c.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert {m["enrollment_id"] for m in resp.json()["members"]} == {
        enroll_b.pk,
        enroll_c.pk,
    }

    # Delete a group with no attempts → 204.
    resp = client.delete(f"{base}{group_id}/")
    assert resp.status_code == 204
    assert not ProjectGroup.objects.filter(pk=group_id).exists()

    # A group that produced an attempt cannot be deleted.
    resp = client.post(
        base, {"member_enrollment_ids": [enroll_a.pk]}, content_type="application/json"
    )
    group2 = resp.json()["id"]
    user_a = User.objects.get(email="a@example.com")
    submissions.submit_attempt(user=user_a, project=project, prepared=_prepare(project))
    resp = client.delete(f"{base}{group2}/")
    assert resp.status_code == 400
    # But emptying its roster is allowed.
    resp = client.put(
        f"{base}{group2}/members/",
        {"member_enrollment_ids": []},
        content_type="application/json",
    )
    assert resp.status_code == 200


def test_staff_group_endpoints_ta_allowed(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    _ua, enroll_a = _learner(course, connection, "a", "Ada")
    project = _group_project(course, assignment, owner)
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    client = Client()
    client.force_login(ta)
    resp = client.get(_staff_groups_url(course, project))
    assert resp.status_code == 200
    resp = client.post(
        _staff_groups_url(course, project),
        {"member_enrollment_ids": [enroll_a.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 201
    # Learners cannot reach staff group endpoints.
    user_a = User.objects.get(email="a@example.com")
    learner_client = Client()
    learner_client.force_login(user_a)
    assert learner_client.get(_staff_groups_url(course, project)).status_code == 404


# --- Selection fan-out ---


def test_selection_fans_group_score_to_members(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    _ub, enroll_b = _learner(course, connection, "b", "Ben")
    project = _group_project(course, assignment, owner)
    groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    attempt, _ = submissions.submit_attempt(
        user=user_a, project=project, prepared=_prepare(project)
    )
    _completed_attempt(attempt)
    students = selection.selection_students(project, project.active_version)  # type: ignore[arg-type]
    by_enrollment = {s["enrollment_id"]: s for s in students}
    assert set(by_enrollment) == {enroll_a.pk, enroll_b.pk}
    for row in by_enrollment.values():
        assert row["group_id"] == attempt.group_id
        assert row["selected_attempt_id"] == attempt.pk
        assert row["state"] == "incomplete"  # manual criterion ungraded
    # A member who never joined gets nothing; a member who is removed
    # without ever submitting drops out of the fan-out.
    _uc, enroll_c = _learner(course, connection, "c", "Cid")
    groups.learner_remove_member(
        project=project, enrollment=enroll_a, target_enrollment_id=enroll_b.pk
    )
    students = selection.selection_students(project, project.active_version)  # type: ignore[arg-type]
    by_enrollment = {s["enrollment_id"]: s for s in students}
    assert enroll_c.pk not in by_enrollment
    assert enroll_a.pk in by_enrollment
    assert enroll_b.pk not in by_enrollment


def test_selection_dedupes_mixed_solo_and_group_scopes(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    """A learner with completed attempts in two scopes gets one row.

    Solo-then-group history would otherwise emit two review rows and
    two export items for the same enrollment — two Canvas writes.
    """
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    user_b, enroll_b = _learner(course, connection, "b", "Ben")
    project = _group_project(course, assignment, owner)
    # A submits solo first, then joins a group that also submits.
    solo, _ = submissions.submit_attempt(user=user_a, project=project, prepared=_prepare(project))
    _completed_attempt(solo)
    groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    group_attempt, _ = submissions.submit_attempt(
        user=user_b, project=project, prepared=_prepare(project, "b.py", b"y=2\n")
    )
    _completed_attempt(group_attempt)

    students = selection.selection_students(project, project.active_version)  # type: ignore[arg-type]
    a_rows = [s for s in students if s["enrollment_id"] == enroll_a.pk]
    assert len(a_rows) == 1
    assert {s["enrollment_id"] for s in students} == {enroll_a.pk, enroll_b.pk}
    counts = selection.selection_counts(students)
    assert counts["total"] == 2

    # The staff attempt list's precomputed selection must use the same
    # enrollment-level dedupe as review/export rather than marking one
    # selected attempt in every scope.
    loaded = list(
        CodeAttempt.objects.filter(project=project)
        .select_related("group")
        .prefetch_related("runs", "manual_scores", "group__members")
    )
    expected = {
        int(row["selected_attempt_id"])
        for row in students
        if row.get("selected_attempt_id") is not None
    }
    assert selection.selected_attempt_ids_from_project_attempts(project, loaded) == expected


def test_leaver_sees_group_id_without_current_roster(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    """A member who leaves keeps their own group attempts but loses the
    group's current roster — members who joined after they left must
    not leak to them."""
    user_a, enroll_a = _learner(course, connection, "a", "Ada")
    user_b, enroll_b = _learner(course, connection, "b", "Ben")
    _uc, enroll_c = _learner(course, connection, "c", "Cid")
    project = _group_project(course, assignment, owner)
    groups.learner_add_member(
        project=project,
        enrollment=enroll_a,
        actor=user_a,
        target_enrollment_id=enroll_b.pk,
    )
    attempt, _ = submissions.submit_attempt(
        user=user_b, project=project, prepared=_prepare(project, "b.py", b"y=2\n")
    )
    # A removes B; C joins the group afterwards.
    groups.learner_remove_member(
        project=project, enrollment=enroll_a, target_enrollment_id=enroll_b.pk
    )
    groups.staff_set_members(
        project=project,
        group=groups.group_for(project, enroll_a),  # type: ignore[arg-type]
        member_enrollment_ids=[enroll_a.pk, enroll_c.pk],
    )
    # B still sees their own group attempt (enrollment=B) but with an
    # empty roster; A, a current member, sees the live roster.
    leaver_doc = _learner_attempt_dict(attempt, enroll_b)
    assert leaver_doc["group"] == {"id": attempt.group_id, "members": []}
    member_doc = _learner_attempt_dict(attempt, enroll_a)
    assert {m["enrollment_id"] for m in member_doc["group"]["members"]} == {
        enroll_a.pk,
        enroll_c.pk,
    }


def test_staff_groups_document_includes_empty_groups(
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    members: None,
) -> None:
    """Empty groups stay listed so staff can delete or re-populate them."""
    _ua, enroll_a = _learner(course, connection, "a", "Ada")
    project = _group_project(course, assignment, owner)
    assert groups.staff_groups_document(project)["groups"] == []
    created = groups.staff_create_group(project=project, member_enrollment_ids=[])
    group_id = created["group"]["id"]
    doc = groups.staff_groups_document(project)
    assert [g["id"] for g in doc["groups"]] == [group_id]
    assert doc["groups"][0]["members"] == []
    # Populating then emptying keeps the group visible too.
    groups.staff_set_members(
        project=project,
        group=ProjectGroup.objects.get(pk=group_id),
        member_enrollment_ids=[enroll_a.pk],
    )
    groups.staff_set_members(
        project=project,
        group=ProjectGroup.objects.get(pk=group_id),
        member_enrollment_ids=[],
    )
    assert [g["id"] for g in groups.staff_groups_document(project)["groups"]] == [group_id]
