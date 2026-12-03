"""Course membership and authorization API tests (P01-02).

Covers: membership-scoped list/detail, instructor-only membership
mutations, existing-user-only adds, final-instructor protection, and
staff/superuser flags granting no bypass.
"""

import json
import threading
from decimal import Decimal
from typing import Any, cast

import pytest
from django.db import connection as db_connection
from django.test import Client

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.grading.models import GradingResult
from apps.jobs.models import Job
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.projects.models import CodeProject, ProjectSyncPrompt

COURSES_URL = "/api/v1/courses/"
CSRF_URL = "/api/v1/auth/csrf/"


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
def staff_user(db: None) -> User:
    # Django staff flag must NOT grant course access.
    return User.objects.create_user(email="staff@example.com", password="pw", is_staff=True)


@pytest.fixture
def superuser(db: None) -> User:
    return User.objects.create_superuser(email="root@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Biology 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    response = client.get(CSRF_URL)
    assert response.status_code == 200
    return str(_json(response)["csrf_token"])


def _send(
    client: Client,
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    csrf: bool = True,
) -> Any:
    kwargs: dict[str, Any] = {}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    if csrf:
        kwargs["HTTP_X_CSRFTOKEN"] = _csrf_token(client)
    return client.generic(method, url, **cast(Any, kwargs))


def _login(client: Client, email: str, password: str = "pw") -> None:
    response = _send(
        client,
        "POST",
        "/api/v1/auth/login/",
        {"email": email, "password": password},
    )
    assert response.status_code == 200


def _member_url(course: Course) -> str:
    return f"{COURSES_URL}{course.pk}/members/"


def _member_detail_url(course: Course, member: CourseMember) -> str:
    return f"{_member_url(course)}{member.pk}/"


# --- list / detail -------------------------------------------------------


@pytest.mark.django_db
def test_course_list_returns_only_member_courses(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    other = Course.objects.create(name="Chemistry 202")

    _login(csrf_client, "ta@example.com")
    response = csrf_client.get(COURSES_URL)
    assert response.status_code == 200
    results = _json(response)["results"]
    assert [c["name"] for c in results] == ["Biology 101"]
    assert results[0]["role"] == CourseMember.Role.TA
    assert str(course.pk) == results[0]["id"]
    assert other.name not in [c["name"] for c in results]

    _login(csrf_client, "outsider@example.com")
    response = csrf_client.get(COURSES_URL)
    assert response.status_code == 200
    assert _json(response)["results"] == []


@pytest.mark.django_db
def test_course_list_reports_pending_sync_prompt_count(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-1",
        name="Project 1",
        points_possible=Decimal("10"),
    )
    project = CodeProject.objects.create(course=course, assignment=assignment)
    ProjectSyncPrompt.objects.create(project=project, field=ProjectSyncPrompt.Field.DUE_AT)
    ProjectSyncPrompt.objects.create(
        project=project,
        field=ProjectSyncPrompt.Field.POINTS_POSSIBLE,
        status=ProjectSyncPrompt.Status.DISMISSED,
    )
    # A second course with its own projects/prompts keeps the per-course
    # counts independent (exercises the multi-row annotation join).
    other_course = Course.objects.create(name="Chemistry 202")
    CourseMember.objects.create(
        course=other_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    other_assignment = Assignment.objects.create(
        course=other_course,
        external_assignment_id="ext-2",
        name="Project 2",
        points_possible=Decimal("10"),
    )
    other_project = CodeProject.objects.create(course=other_course, assignment=other_assignment)
    for field in (
        ProjectSyncPrompt.Field.DUE_AT,
        ProjectSyncPrompt.Field.OPEN_AT,
    ):
        ProjectSyncPrompt.objects.create(project=other_project, field=field)

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(COURSES_URL)
    assert response.status_code == 200
    results = _json(response)["results"]
    by_id = {c["id"]: c for c in results}
    assert by_id[str(course.pk)]["pending_sync_prompt_count"] == 1
    assert by_id[str(other_course.pk)]["pending_sync_prompt_count"] == 2

    detail = csrf_client.get(f"{COURSES_URL}{course.pk}/")
    assert detail.status_code == 200
    assert _json(detail)["pending_sync_prompt_count"] == 1


@pytest.mark.django_db
def test_course_list_reports_sync_in_progress(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    Job.objects.create(
        course=course,
        kind="lms.course_metadata",
        dedup_key="sync-in-progress-test",
        status=Job.Status.RUNNING,
    )
    other_course = Course.objects.create(name="Chemistry 202")
    CourseMember.objects.create(
        course=other_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    # A finished job and a non-sync kind must not flag the course.
    Job.objects.create(
        course=other_course,
        kind="lms.course_metadata",
        dedup_key="sync-done-test",
        status=Job.Status.SUCCEEDED,
    )
    Job.objects.create(
        course=other_course,
        kind="grading.export",
        dedup_key="other-kind-test",
        status=Job.Status.RUNNING,
    )

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(COURSES_URL)
    assert response.status_code == 200
    by_id = {c["id"]: c for c in _json(response)["results"]}
    assert by_id[str(course.pk)]["sync_in_progress"] is True
    assert by_id[str(other_course.pk)]["sync_in_progress"] is False

    detail = csrf_client.get(f"{COURSES_URL}{course.pk}/")
    assert detail.status_code == 200
    assert _json(detail)["sync_in_progress"] is True


@pytest.mark.django_db
def test_course_detail_requires_membership(
    csrf_client: Client,
    course: Course,
    outsider: User,
    staff_user: User,
    superuser: User,
) -> None:
    url = f"{COURSES_URL}{course.pk}/"

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(url)
    assert response.status_code == 200
    assert _json(response)["role"] == CourseMember.Role.INSTRUCTOR

    # Unrelated user and superuser without membership get 404, not data.
    for email in ("outsider@example.com", "root@example.com", "staff@example.com"):
        _login(csrf_client, email)
        response = csrf_client.get(url)
        assert response.status_code == 404
        assert _json(response)["code"] == "not_found"


@pytest.mark.django_db
def test_assignment_list_marks_outline_setup(csrf_client: Client, course: Course) -> None:
    configured = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-outline",
        name="Configured exam",
        points_possible=Decimal("10.00"),
    )
    Assignment.objects.create(
        course=course,
        external_assignment_id="ext-plain",
        name="Plain assignment",
        points_possible=Decimal("10.00"),
    )
    Question.objects.create(
        assignment=configured,
        title="Question 1",
        points=Decimal("10.00"),
        position=0,
    )

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/")

    assert response.status_code == 200
    rows = {row["name"]: row for row in _json(response)["results"]}
    assert rows["Configured exam"]["has_outline"] is True
    assert rows["Plain assignment"]["has_outline"] is False


@pytest.mark.django_db
def test_assignment_list_has_grades_ignores_superseded_versions(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """Results kept on superseded versions are audit history (deleted
    batches, identity corrections) and must not mark the assignment as
    having grades."""
    graded = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-graded",
        name="Graded exam",
        points_possible=Decimal("10.00"),
    )
    stale = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-stale",
        name="Stale grades",
        points_possible=Decimal("10.00"),
    )
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")
    student = Student.objects.create(connection=conn, provider_user_id="u1", name="Sam Student")
    enrollment = Enrollment.objects.create(course=course, student=student)
    for assignment, superseded, provider_id in (
        (graded, False, "sub-live"),
        (stale, True, "sub-stale"),
    ):
        submission = Submission.objects.create(
            assignment=assignment,
            enrollment=enrollment,
            state=Submission.State.SUBMITTED,
        )
        version = SubmissionVersion.objects.create(
            submission=submission,
            attempt=1,
            provider_submission_id=provider_id,
            superseded=superseded,
        )
        question = Question.objects.create(
            assignment=assignment, title="Q1", points=Decimal("10.00"), position=0
        )
        GradingResult.objects.create(version=version, question=question, score=Decimal("1.00"))

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(f"{COURSES_URL}{course.pk}/assignments/")

    assert response.status_code == 200
    rows = {row["name"]: row for row in _json(response)["results"]}
    assert rows["Graded exam"]["has_grades"] is True
    assert rows["Stale grades"]["has_grades"] is False


@pytest.mark.django_db
def test_staff_flag_and_superuser_get_empty_course_list(
    csrf_client: Client, course: Course, staff_user: User, superuser: User
) -> None:
    for email in ("staff@example.com", "root@example.com"):
        _login(csrf_client, email)
        response = csrf_client.get(COURSES_URL)
        assert response.status_code == 200
        assert _json(response)["results"] == []


@pytest.mark.django_db
def test_unauthenticated_course_access_denied(client: Client) -> None:
    Course.objects.create(name="Biology 101")
    response = client.get(COURSES_URL)
    assert response.status_code == 401
    assert _json(response)["code"] == "unauthenticated"


# --- member reads ---------------------------------------------------------


@pytest.mark.django_db
def test_members_list_visible_to_any_member(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta@example.com")
    response = csrf_client.get(_member_url(course))
    assert response.status_code == 200
    emails = [m["user"]["email"] for m in _json(response)["results"]]
    assert sorted(emails) == ["instructor@example.com", "ta@example.com"]

    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(_member_url(course)).status_code == 404


# --- membership mutations --------------------------------------------------


@pytest.mark.django_db
def test_instructor_adds_existing_user_as_ta(csrf_client: Client, course: Course, ta: User) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "TA@example.com", "role": "ta"},  # case-insensitive email
    )
    assert response.status_code == 201
    body = _json(response)
    assert body["role"] == "ta"
    assert body["user"]["email"] == "ta@example.com"
    assert CourseMember.objects.filter(course=course, user=ta).exists()


@pytest.mark.django_db
def test_instructor_can_add_second_instructor(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "outsider@example.com", "role": "instructor"},
    )
    assert response.status_code == 201
    assert _json(response)["role"] == "instructor"


@pytest.mark.django_db
def test_add_rejects_unknown_email_and_duplicate(
    csrf_client: Client, course: Course, ta: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "nobody@example.com", "role": "ta"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == "validation_error"
    assert "email" in response.json()["field_errors"]

    response = _send(
        csrf_client,
        "POST",
        _member_url(course),
        {"email": "ta@example.com", "role": "instructor"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "conflict"


@pytest.mark.django_db
def test_ta_cannot_manage_members(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta@example.com")

    assert (
        _send(
            csrf_client,
            "POST",
            _member_url(course),
            {"email": "outsider@example.com", "role": "ta"},
        ).status_code
        == 403
    )
    assert (
        _send(
            csrf_client, "PATCH", _member_detail_url(course, member), {"role": "instructor"}
        ).status_code
        == 403
    )
    assert _send(csrf_client, "DELETE", _member_detail_url(course, member)).status_code == 403
    # TA cannot self-promote via role change either.
    assert CourseMember.objects.get(pk=member.pk).role == CourseMember.Role.TA


@pytest.mark.django_db
def test_outsider_cannot_mutate_membership(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "outsider@example.com")
    assert (
        _send(
            csrf_client,
            "POST",
            _member_url(course),
            {"email": "ta@example.com", "role": "instructor"},
        ).status_code
        == 404
    )
    assert _send(csrf_client, "DELETE", _member_detail_url(course, member)).status_code == 404


@pytest.mark.django_db
def test_role_change_and_removal(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    ta_member = CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "instructor@example.com")

    # Promote TA -> instructor, then demote back (two instructors exist).
    response = _send(
        csrf_client, "PATCH", _member_detail_url(course, ta_member), {"role": "instructor"}
    )
    assert response.status_code == 200
    assert _json(response)["role"] == "instructor"

    # Two instructors exist, so demoting the promoted member back is allowed.
    response = _send(csrf_client, "PATCH", _member_detail_url(course, ta_member), {"role": "ta"})
    assert response.status_code == 200

    # Remove the TA member entirely.
    response = _send(csrf_client, "DELETE", _member_detail_url(course, ta_member))
    assert response.status_code == 204
    assert not CourseMember.objects.filter(pk=ta_member.pk).exists()


@pytest.mark.django_db
def test_final_instructor_cannot_be_removed_or_demoted(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    member = CourseMember.objects.get(course=course, user=instructor)
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "PATCH", _member_detail_url(course, member), {"role": "ta"})
    assert response.status_code == 409
    assert response.json()["code"] == "conflict"

    response = _send(csrf_client, "DELETE", _member_detail_url(course, member))
    assert response.status_code == 409
    assert CourseMember.objects.filter(pk=member.pk).exists()


@pytest.mark.django_db
def test_member_mutations_require_csrf(csrf_client: Client, course: Course) -> None:
    _login(csrf_client, "instructor@example.com")
    # Unsafe request without a CSRF token is rejected.
    response = csrf_client.post(
        _member_url(course),
        data=json.dumps({"email": "x@example.com", "role": "ta"}),
        content_type="application/json",
    )
    assert response.status_code == 403
    assert _json(response)["code"] == "csrf_failed"


@pytest.mark.django_db
def test_roster_endpoint_paginates_large_enrollments(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    """P10-05: the roster endpoint must page large rosters, never return
    every enrollment in one response."""
    from apps.lms.models import Enrollment, LmsConnection, Student

    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://roster-paging.fake.invalid",
    )
    for i in range(60):
        student = Student.objects.create(
            connection=connection,
            provider_user_id=f"pager-student-{i:03d}",
            name=f"Pager Student {i:03d}",
        )
        Enrollment.objects.create(course=course, student=student)

    _login(csrf_client, "instructor@example.com")
    url = f"{COURSES_URL}{course.pk}/roster/"

    first = _json(csrf_client.get(url))
    assert first["count"] == 60
    assert len(first["results"]) == 50
    assert first["next"] is not None

    second = _json(csrf_client.get(f"{url}?page=2"))
    assert len(second["results"]) == 10
    assert second["next"] is None


@pytest.mark.django_db(transaction=True)
def test_concurrent_add_member_serializes_to_single_member(course: Course) -> None:
    """Two simultaneous adds of the same user: the course-row lock
    serializes the check-then-insert so exactly one wins and the loser
    gets ConflictError — never an unhandled IntegrityError/500."""
    User.objects.create_user(email="race-member@example.com", password="pw")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            course_services.add_member(
                course=course, email="race-member@example.com", role=CourseMember.Role.TA
            )
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)

    assert sorted(outcomes) == ["ConflictError", "ok"]
    assert (
        CourseMember.objects.filter(course=course, user__email="race-member@example.com").count()
        == 1
    )


# --- roster review acknowledgment ------------------------------------------


def _lms_connection(owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://roster-review.fake.invalid",
    )


def _flagged_enrollment(
    course: Course, connection: LmsConnection, provider_user_id: str, *, flagged: bool = True
) -> Enrollment:
    student = Student.objects.create(
        connection=connection,
        provider_user_id=provider_user_id,
        name=f"Student {provider_user_id}",
    )
    return Enrollment.objects.create(course=course, student=student, needs_review=flagged)


def _roster_review_url(course: Course) -> str:
    return f"{COURSES_URL}{course.pk}/roster/review/"


@pytest.mark.django_db
def test_roster_review_clears_named_enrollments_only(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    first = _flagged_enrollment(course, connection, "u1")
    second = _flagged_enrollment(course, connection, "u2")
    other_course = Course.objects.create(name="Other")
    foreign = _flagged_enrollment(other_course, connection, "u3")
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client, "POST", _roster_review_url(course), {"enrollment_ids": [first.pk]}
    )
    assert response.status_code == 200
    assert _json(response) == {"cleared": 1}
    first.refresh_from_db()
    second.refresh_from_db()
    foreign.refresh_from_db()
    assert first.needs_review is False
    assert second.needs_review is True
    assert foreign.needs_review is True


@pytest.mark.django_db
def test_roster_review_all_flagged_scoped_to_course(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    _flagged_enrollment(course, connection, "u1")
    _flagged_enrollment(course, connection, "u2")
    _flagged_enrollment(course, connection, "u3", flagged=False)
    other_course = Course.objects.create(name="Other")
    foreign = _flagged_enrollment(other_course, connection, "u4")
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "POST", _roster_review_url(course), {"all_flagged": True})
    assert response.status_code == 200
    assert _json(response) == {"cleared": 2}
    assert not Enrollment.objects.filter(course=course, needs_review=True).exists()
    foreign.refresh_from_db()
    assert foreign.needs_review is True


@pytest.mark.django_db
def test_roster_review_rejects_ids_outside_course(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    other_course = Course.objects.create(name="Other")
    foreign = _flagged_enrollment(other_course, connection, "u1")
    _login(csrf_client, "instructor@example.com")

    for bad_id in (foreign.pk, 999999):
        response = _send(
            csrf_client,
            "POST",
            _roster_review_url(course),
            {"enrollment_ids": [bad_id]},
        )
        assert response.status_code == 400
        assert response.json()["code"] == "validation_error"
    foreign.refresh_from_db()
    assert foreign.needs_review is True


@pytest.mark.django_db
def test_roster_review_requires_exactly_one_scope(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    enrollment = _flagged_enrollment(course, connection, "u1")
    _login(csrf_client, "instructor@example.com")

    payloads: list[dict[str, Any]] = [
        {},
        {"all_flagged": False},
        {"enrollment_ids": []},
        {"enrollment_ids": [], "all_flagged": True},
    ]
    for payload in payloads:
        response = _send(csrf_client, "POST", _roster_review_url(course), payload)
        assert response.status_code == 400
    response = _send(
        csrf_client,
        "POST",
        _roster_review_url(course),
        {"enrollment_ids": [enrollment.pk], "all_flagged": True},
    )
    assert response.status_code == 400
    enrollment.refresh_from_db()
    assert enrollment.needs_review is True


@pytest.mark.django_db
def test_roster_review_unflagged_id_clears_nothing(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    connection = _lms_connection(instructor)
    enrollment = _flagged_enrollment(course, connection, "u1", flagged=False)
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _roster_review_url(course),
        {"enrollment_ids": [enrollment.pk]},
    )
    assert response.status_code == 200
    assert _json(response) == {"cleared": 0}


@pytest.mark.django_db
def test_roster_review_requires_instructor(
    csrf_client: Client, course: Course, instructor: User, ta: User, outsider: User
) -> None:
    connection = _lms_connection(instructor)
    enrollment = _flagged_enrollment(course, connection, "u1")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)

    # Unauthenticated → 401.
    response = csrf_client.post(
        _roster_review_url(course),
        data=json.dumps({"all_flagged": True}),
        content_type="application/json",
    )
    assert response.status_code == 401

    # TA member → 403.
    _login(csrf_client, "ta@example.com")
    response = _send(csrf_client, "POST", _roster_review_url(course), {"all_flagged": True})
    assert response.status_code == 403

    # Non-member → 404 (no existence leak).
    _login(csrf_client, "outsider@example.com")
    response = _send(csrf_client, "POST", _roster_review_url(course), {"all_flagged": True})
    assert response.status_code == 404

    enrollment.refresh_from_db()
    assert enrollment.needs_review is True
