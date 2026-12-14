"""Student registration + course-join approval workflow tests (P14-02,
ADR 0038 and its multi-course/invite amendment).

Covers the public registration and invite/join endpoints, the
course-scoped staff API (list/approve/reject/revoke on student join
requests), instructor-only invite management (create/rotate/disable,
auto-approve mode), multi-course account reuse, the authorization matrix
(TA/non-member/staff flags), learner scope, state-transition conflicts,
and real-PostgreSQL concurrency for the approval races.
"""

import json
import threading
from typing import Any, cast

import pytest
from cryptography.fernet import Fernet
from django.contrib.auth.hashers import make_password
from django.db import connection as db_connection
from django.test import Client, override_settings

from apps.accounts import services as registration_services
from apps.accounts.models import (
    CourseJoinRequest,
    StudentRegistration,
    StudentRegistrationEvent,
    User,
)
from apps.courses.models import Course, CourseInvite, CourseMember
from apps.lms.crypto import decrypt_token
from apps.lms.models import Enrollment, LmsConnection, Student

REGISTER_URL = "/api/v1/registrations/"
LOGIN_URL = "/api/v1/auth/login/"
ME_URL = "/api/v1/auth/me/"
COURSES_URL = "/api/v1/courses/"
LEARNER_URL = "/api/v1/learner/enrollments/"
LEARNER_REGISTRATION_URL = "/api/v1/learner/registration/"
CSRF_URL = "/api/v1/auth/csrf/"
PASSWORD = "a-perfectly-good-passphrase"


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
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Biology 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def other_course(db: None, outsider: User) -> Course:
    """A course the fixture instructor does NOT belong to."""
    course = Course.objects.create(name="Chemistry 202")
    CourseMember.objects.create(course=course, user=outsider, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://registrations.fake.invalid",
    )


@pytest.fixture
def enrollment(db: None, course: Course, connection: LmsConnection) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-1", name="Roster Student"
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    response = client.get(CSRF_URL)
    assert response.status_code == 200
    return str(_json(response)["csrf_token"])


def _send(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    kwargs: dict[str, Any] = {"HTTP_X_CSRFTOKEN": _csrf_token(client)}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    return client.generic(method, url, **cast(Any, kwargs))


def _login(client: Client, email: str, password: str = "pw") -> Any:
    return _send(client, "POST", LOGIN_URL, {"email": email, "password": password})


def _register(
    client: Client, email: str = "student@example.com", name: str = "Claimed Name"
) -> StudentRegistration:
    response = _send(
        client,
        "POST",
        REGISTER_URL,
        {"email": email, "name": name, "password": PASSWORD},
    )
    assert response.status_code == 201
    # Re-registration after reject/revoke leaves multiple rows per email;
    # the highest pk is the newest submission.
    registration = (
        StudentRegistration.objects.filter(email=email.strip().lower()).order_by("-id").first()
    )
    assert registration is not None
    return registration


def _make_invite(course: Course, mode: str = "manual") -> tuple[CourseInvite, str]:
    return CourseInvite.create_for_course(course=course, approval_mode=mode)


def _join_url(token: str) -> str:
    return f"/api/v1/invites/{token}/join/"


def _join(
    token: str,
    email: str = "student@example.com",
    name: str = "Claimed Name",
    student_id: str = "S001",
) -> tuple[StudentRegistration, CourseJoinRequest]:
    """Anonymous join via invite: creates the registration + join request.

    Always uses a fresh unauthenticated client — the join endpoint routes
    authenticated callers through the session-identity path instead.
    """
    client = Client(enforce_csrf_checks=True)
    response = _send(
        client,
        "POST",
        _join_url(token),
        {
            "email": email,
            "name": name,
            "password": PASSWORD,
            "student_id": student_id,
        },
    )
    assert response.status_code == 201
    registration = (
        StudentRegistration.objects.filter(email=email.strip().lower()).order_by("-id").first()
    )
    assert registration is not None
    join_request = registration.join_requests.order_by("-id").first()
    assert join_request is not None
    return registration, join_request


def _join_request_for(registration: StudentRegistration, course: Course) -> CourseJoinRequest:
    return registration.join_requests.get(course=course)


def _list_url(course: Course) -> str:
    return f"{COURSES_URL}{course.pk}/registrations/"


def _action_url(course: Course, join_request: CourseJoinRequest, action: str) -> str:
    return f"{_list_url(course)}{join_request.pk}/{action}/"


# --- public invite endpoints ------------------------------------------------


@pytest.mark.django_db
def test_invite_info_and_join_reject_unknown_or_disabled_tokens(
    csrf_client: Client, course: Course
) -> None:
    response = csrf_client.get("/api/v1/invites/not-a-real-token/")
    assert response.status_code == 404
    response = _send(
        csrf_client,
        "POST",
        _join_url("not-a-real-token"),
        {"email": "a@example.com", "name": "A", "password": PASSWORD},
    )
    assert response.status_code == 404
    assert not StudentRegistration.objects.filter(email="a@example.com").exists()

    _invite, token = _make_invite(course)
    _invite.active = False
    _invite.save(update_fields=["active"])
    assert csrf_client.get(f"/api/v1/invites/{token}/").status_code == 404
    assert (
        _send(
            csrf_client,
            "POST",
            _join_url(token),
            {"email": "a@example.com", "name": "A", "password": PASSWORD},
        ).status_code
        == 404
    )


@pytest.mark.django_db
def test_invite_info_returns_course_name_and_mode(csrf_client: Client, course: Course) -> None:
    _invite, token = _make_invite(course, mode="auto")
    response = csrf_client.get(f"/api/v1/invites/{token}/")
    assert response.status_code == 200
    body = _json(response)
    assert body["course_name"] == "Biology 101"
    assert body["approval_mode"] == "auto"


@pytest.mark.django_db
def test_join_rejects_email_outside_allowed_domain(csrf_client: Client, course: Course) -> None:
    """The anonymous join path shares the registration domain rule."""
    _invite, token = _make_invite(course)
    with override_settings(REGISTRATION_ALLOWED_EMAIL_DOMAINS=["example.edu"]):
        response = _send(
            csrf_client,
            "POST",
            _join_url(token),
            {
                "email": "student@other.edu",
                "name": "A",
                "password": PASSWORD,
                "student_id": "S001",
            },
        )
        assert response.status_code == 400
        assert _json(response)["code"] == "validation_error"
        assert "email" in _json(response)["field_errors"]
        assert not StudentRegistration.objects.filter(email="student@other.edu").exists()
        assert not CourseJoinRequest.objects.exists()


# --- instructor queue --------------------------------------------------------


@pytest.mark.django_db
def test_instructor_lists_pending_and_course_linked_join_requests(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    _invite, token = _make_invite(course)
    _pending, pending_jr = _join(token)
    _other_reg, other_jr = _join(token, email="other@example.com")

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(_list_url(course))
    assert response.status_code == 200
    results = _json(response)["results"]
    assert {r["id"] for r in results} == {str(pending_jr.pk), str(other_jr.pk)}
    assert all(r["status"] == "pending" for r in results)
    assert all(r["enrollment"] is None for r in results)
    assert all(r["email"] for r in results)

    # After approval the join request stays visible via its course link.
    approved = _send(
        csrf_client,
        "POST",
        _action_url(course, pending_jr, "approve"),
        {"enrollment_id": enrollment.pk},
    )
    assert approved.status_code == 200
    response = csrf_client.get(_list_url(course))
    statuses = {r["id"]: r["status"] for r in _json(response)["results"]}
    assert statuses[str(pending_jr.pk)] == "approved"
    assert statuses[str(other_jr.pk)] == "pending"
    approved_row = next(r for r in _json(response)["results"] if r["id"] == str(pending_jr.pk))
    assert approved_row["enrollment"]["student_name"] == "Roster Student"
    assert approved_row["auto_approved"] is False


@pytest.mark.django_db
def test_course_queue_only_shows_join_requests_for_that_course(
    csrf_client: Client, course: Course, other_course: Course
) -> None:
    """Registrations and join requests aimed at other courses never
    appear in this course's queue."""
    _register(csrf_client)  # generic registration, no join request
    _invite, token = _make_invite(other_course)
    _other_reg, _other_jr = _join(token, email="other@example.com")

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(_list_url(course))
    assert _json(response)["results"] == []


@pytest.mark.django_db
def test_registration_list_supports_status_and_search_filters(
    csrf_client: Client, course: Course
) -> None:
    _invite, token = _make_invite(course)
    _join(token, email="ann@example.com", name="Ann Lee")
    _join(token, email="bob@example.com", name="Bob Ray")
    _login(csrf_client, "instructor@example.com")

    response = csrf_client.get(f"{_list_url(course)}?q=ann")
    assert [r["email"] for r in _json(response)["results"]] == ["ann@example.com"]

    response = csrf_client.get(f"{_list_url(course)}?status=approved")
    assert _json(response)["results"] == []

    response = csrf_client.get(f"{_list_url(course)}?status=bogus")
    assert response.status_code == 400


@pytest.mark.django_db
def test_ta_can_read_registration_queue_but_nonmember_cannot(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    _invite, token = _make_invite(course)
    _registration, join_request = _join(token)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)

    _login(csrf_client, "ta@example.com")
    response = csrf_client.get(_list_url(course))
    assert response.status_code == 200
    assert [r["id"] for r in _json(response)["results"]] == [str(join_request.pk)]

    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(_list_url(course)).status_code == 404


# --- approve / reject / revoke ----------------------------------------------


@pytest.mark.django_db
def test_approve_creates_learner_login_and_links_enrollment(
    csrf_client: Client, course: Course, enrollment: Enrollment, instructor: User
) -> None:
    registration, join_request = _join(_make_invite(course)[1], name="Claimed Student")
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )
    assert response.status_code == 200
    body = _json(response)
    assert body["status"] == "approved"
    assert body["decided_by_email"] == "instructor@example.com"
    assert body["enrollment"]["id"] == str(enrollment.pk)
    # Password hash and user linkage are never serialized.
    assert "password" not in json.dumps(body)
    assert "user" not in body

    join_request.refresh_from_db()
    registration.refresh_from_db()
    assert registration.user is not None
    assert join_request.enrollment_id == enrollment.pk
    assert join_request.decided_by_id == instructor.pk
    assert join_request.decided_at is not None
    assert registration.status == StudentRegistration.Status.APPROVED
    assert registration.decided_by_id == instructor.pk

    user = registration.user
    assert user.email == "student@example.com"
    assert user.first_name == "Claimed Student"
    assert user.is_active is True
    assert user.check_password(PASSWORD)
    assert not user.is_staff and not user.is_superuser
    # Learners are not course members — no staff privileges anywhere.
    assert not CourseMember.objects.filter(user=user).exists()

    actions = list(
        StudentRegistrationEvent.objects.filter(registration=registration)
        .order_by("created_at", "id")
        .values_list("action", "actor_id")
    )
    assert actions == [("submitted", None), ("submitted", None), ("approved", instructor.pk)]


@pytest.mark.django_db
def test_approved_learner_can_login_but_only_sees_learner_scope(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    _registration, join_request = _join(_make_invite(course)[1])
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    # Fresh session: the approved learner authenticates with the
    # self-asserted credentials.
    learner = Client(enforce_csrf_checks=True)
    response = _login(learner, "student@example.com", PASSWORD)
    assert response.status_code == 200
    assert _json(response)["email"] == "student@example.com"

    # Learner scope: only their linked enrollment, and staff surfaces 404.
    response = learner.get(LEARNER_URL)
    assert response.status_code == 200
    rows = _json(response)["results"]
    assert len(rows) == 1
    assert rows[0]["course_id"] == str(course.pk)
    assert rows[0]["course_name"] == "Biology 101"
    assert rows[0]["student_name"] == "Roster Student"

    assert _json(learner.get(COURSES_URL))["results"] == []
    assert learner.get(f"{COURSES_URL}{course.pk}/").status_code == 404
    assert learner.get(f"{COURSES_URL}{course.pk}/members/").status_code == 404
    # Learners hold no membership, so even the registration queue 404s.
    assert learner.get(f"{COURSES_URL}{course.pk}/registrations/").status_code == 404
    assert learner.get(ME_URL).status_code == 200


@pytest.mark.django_db
def test_learner_registration_status_shows_own_record_and_course_links(
    csrf_client: Client,
    course: Course,
    other_course: Course,
    enrollment: Enrollment,
    outsider: User,
) -> None:
    _registration, join_request = _join(_make_invite(course)[1], name="Claimed Student")
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    # A rejected join request in another course stays visible to the
    # learner — decided outcomes are not hidden from course_links.
    _invite_b, token_b = _make_invite(other_course)
    learner = Client(enforce_csrf_checks=True)
    assert _login(learner, "student@example.com", PASSWORD).status_code == 200
    assert _send(learner, "POST", _join_url(token_b), {"student_id": "S002"}).status_code == 201
    rejected = StudentRegistration.objects.get(email="student@example.com").join_requests.get(
        course=other_course
    )
    _login(csrf_client, "outsider@example.com")
    _send(csrf_client, "POST", _action_url(other_course, rejected, "reject"))

    response = learner.get(LEARNER_REGISTRATION_URL)
    assert response.status_code == 200
    body = _json(response)
    assert body["status"] == "approved"
    assert body["email"] == "student@example.com"
    assert body["name"] == "Claimed Student"
    # Rejection is per-course and does not rewrite the claim-level
    # decision that produced the surviving approved status.
    assert body["decided_by_email"] == "instructor@example.com"
    links = {link["course_id"]: link for link in body["course_links"]}
    assert set(links) == {str(course.pk), str(other_course.pk)}
    assert links[str(course.pk)]["status"] == "approved"
    assert links[str(course.pk)]["course_name"] == "Biology 101"
    assert links[str(course.pk)]["student_name"] == "Roster Student"
    assert links[str(other_course.pk)]["status"] == "rejected"
    # The self-view never exposes the stored password hash or internals.
    assert "password" not in json.dumps(body)
    assert "user" not in body

    # Staff/unrelated accounts hold no registration row: same 404 as any
    # out-of-scope record, and anonymous callers get 401.
    staff = Client(enforce_csrf_checks=True)
    assert _login(staff, "instructor@example.com").status_code == 200
    assert staff.get(LEARNER_REGISTRATION_URL).status_code == 404

    other = Client(enforce_csrf_checks=True)
    assert _login(other, "outsider@example.com").status_code == 200
    assert other.get(LEARNER_REGISTRATION_URL).status_code == 404

    assert Client().get(LEARNER_REGISTRATION_URL).status_code == 401


@pytest.mark.django_db
def test_reject_is_terminal_for_row_but_allows_rejoin(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    token = _make_invite(course)[1]
    _registration, join_request = _join(token)
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "POST", _action_url(course, join_request, "reject"))
    assert response.status_code == 200
    assert _json(response)["status"] == "rejected"
    join_request.refresh_from_db()
    decider = join_request.decided_by
    assert decider is not None and decider.email == "instructor@example.com"
    assert not User.objects.filter(email="student@example.com").exists()

    # The rejected row cannot transition again — even with a valid
    # enrollment the service rejects the stale-state write with 409.
    assert (
        _send(csrf_client, "POST", _action_url(course, join_request, "reject")).status_code == 409
    )
    assert (
        _send(
            csrf_client,
            "POST",
            _action_url(course, join_request, "approve"),
            {"enrollment_id": enrollment.pk},
        ).status_code
        == 409
    )

    # A fresh join request for the same course is allowed and stays pending.
    fresh = _join(token)
    assert fresh[1].pk != join_request.pk
    assert fresh[1].status == CourseJoinRequest.Status.PENDING


@pytest.mark.django_db
def test_revoke_disables_login_and_learner_scope_immediately(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    registration, join_request = _join(_make_invite(course)[1])
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    learner = Client(enforce_csrf_checks=True)
    assert _login(learner, "student@example.com", PASSWORD).status_code == 200
    assert len(_json(learner.get(LEARNER_URL))["results"]) == 1

    response = _send(csrf_client, "POST", _action_url(course, join_request, "revoke"))
    assert response.status_code == 200
    assert _json(response)["status"] == "revoked"

    # Revocation is effective on subsequent requests and new logins: the
    # dead session is anonymous, so learner scope is unreachable entirely.
    assert learner.get(ME_URL).status_code == 401
    assert learner.get(LEARNER_URL).status_code == 401
    assert _login(learner, "student@example.com", PASSWORD).status_code == 401

    registration.refresh_from_db()
    join_request.refresh_from_db()
    learner_user = registration.user
    assert learner_user is not None and learner_user.is_active is False
    # Links are preserved for audit; only status gates access.
    assert join_request.enrollment_id == enrollment.pk
    assert registration.user_id is not None
    assert registration.status == StudentRegistration.Status.REVOKED

    # A revoked join request cannot be re-approved or re-revoked.
    assert (
        _send(
            csrf_client,
            "POST",
            _action_url(course, join_request, "approve"),
            {"enrollment_id": enrollment.pk},
        ).status_code
        == 409
    )
    assert (
        _send(csrf_client, "POST", _action_url(course, join_request, "revoke")).status_code == 404
    )


@pytest.mark.django_db
def test_approve_rejects_foreign_or_inactive_enrollments(
    csrf_client: Client, course: Course, enrollment: Enrollment, other_course: Course
) -> None:
    from apps.lms.models import Student as RosterStudent

    _registration, join_request = _join(_make_invite(course)[1])
    _login(csrf_client, "instructor@example.com")

    # Enrollment from a course the instructor does not belong to.
    foreign_student = RosterStudent.objects.create(
        connection=enrollment.student.connection,
        provider_user_id="stu-foreign",
        name="Foreign Student",
    )
    foreign_enrollment = Enrollment.objects.create(course=other_course, student=foreign_student)
    response = _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": foreign_enrollment.pk},
    )
    assert response.status_code == 400
    assert "enrollment_id" in response.json()["field_errors"]

    # Inactive enrollment in the instructor's own course.
    enrollment.state = Enrollment.State.INACTIVE
    enrollment.save(update_fields=["state"])
    response = _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )
    assert response.status_code == 400
    join_request.refresh_from_db()
    assert join_request.status == "pending"


@pytest.mark.django_db
def test_approve_conflicts_when_account_already_exists(
    csrf_client: Client, course: Course, enrollment: Enrollment, instructor: User
) -> None:
    # A student registers using a staff member's email: the pending
    # join request is recorded, but approval can never attach it to the
    # existing account.
    _registration, join_request = _join(_make_invite(course)[1], email="instructor@example.com")
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "conflict"
    join_request.refresh_from_db()
    assert join_request.status == "pending"


@pytest.mark.django_db
def test_ta_can_decide_student_join_requests_but_nonmember_cannot(
    csrf_client: Client, course: Course, enrollment: Enrollment, ta: User, outsider: User
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    token = _make_invite(course)[1]
    _registration, approve_request = _join(token, email="approve-me@example.com", student_id="S101")

    _login(csrf_client, "ta@example.com")
    response = _send(
        csrf_client,
        "POST",
        _action_url(course, approve_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )
    assert response.status_code == 200
    body = _json(response)
    assert body["status"] == "approved"
    assert body["decided_by_email"] == "ta@example.com"
    approve_request.refresh_from_db()
    assert approve_request.decided_by == ta

    response = _send(csrf_client, "POST", _action_url(course, approve_request, "revoke"))
    assert response.status_code == 200
    assert _json(response)["status"] == "revoked"
    approve_request.refresh_from_db()
    assert approve_request.status == CourseJoinRequest.Status.REVOKED

    _registration, reject_request = _join(token, email="reject-me@example.com", student_id="S102")
    response = _send(csrf_client, "POST", _action_url(course, reject_request, "reject"))
    assert response.status_code == 200
    assert _json(response)["status"] == "rejected"
    reject_request.refresh_from_db()
    assert reject_request.status == CourseJoinRequest.Status.REJECTED
    assert reject_request.decided_by == ta

    outsider_join = _join(token, email="outsider-target@example.com", student_id="S103")[1]
    _login(csrf_client, "outsider@example.com")
    for action in ("approve", "reject", "revoke"):
        url = _action_url(course, outsider_join, action)
        payload = {"enrollment_id": enrollment.pk} if action == "approve" else None
        assert _send(csrf_client, "POST", url, payload).status_code == 404

    outsider_join.refresh_from_db()
    assert outsider_join.status == CourseJoinRequest.Status.PENDING


@pytest.mark.django_db
def test_instructor_of_other_course_cannot_revoke_or_see_join_request(
    csrf_client: Client, course: Course, other_course: Course, enrollment: Enrollment
) -> None:
    _registration, join_request = _join(_make_invite(course)[1])
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    # Log in as the other course's instructor.
    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(_list_url(other_course)).status_code == 200
    # The approved join request is not in the other course's queue.
    ids = [r["id"] for r in _json(csrf_client.get(_list_url(other_course)))["results"]]
    assert str(join_request.pk) not in ids
    # Revoke via the wrong course 404s; the approval stands.
    assert (
        _send(csrf_client, "POST", _action_url(other_course, join_request, "revoke")).status_code
        == 404
    )
    join_request.refresh_from_db()
    assert join_request.status == "approved"


# --- multi-course reuse -------------------------------------------------------


@pytest.mark.django_db
def test_one_account_joins_and_is_approved_per_course(
    csrf_client: Client, course: Course, other_course: Course, connection: LmsConnection
) -> None:
    """One registration claim can hold approved links in multiple
    courses; each course's instructor decides independently and the same
    login is reused."""
    student_a = Student.objects.create(
        connection=connection, provider_user_id="stu-a", name="Roster A"
    )
    enrollment_a = Enrollment.objects.create(course=course, student=student_a)
    student_b = Student.objects.create(
        connection=connection, provider_user_id="stu-b", name="Roster B"
    )
    enrollment_b = Enrollment.objects.create(course=other_course, student=student_b)

    _invite_a, token_a = _make_invite(course)
    _invite_b, token_b = _make_invite(other_course)
    registration, jr_a = _join(token_a)
    _registration, jr_b = _join(token_b)
    assert jr_b.registration_id == registration.pk

    # Course A's instructor approves; the account is created.
    _login(csrf_client, "instructor@example.com")
    assert (
        _send(
            csrf_client,
            "POST",
            _action_url(course, jr_a, "approve"),
            {"enrollment_id": enrollment_a.pk},
        ).status_code
        == 200
    )
    registration.refresh_from_db()
    user = registration.user
    assert user is not None

    # Course B's instructor approves independently — same login, no
    # re-registration, no new password.
    _login(csrf_client, "outsider@example.com")
    assert (
        _send(
            csrf_client,
            "POST",
            _action_url(other_course, jr_b, "approve"),
            {"enrollment_id": enrollment_b.pk},
        ).status_code
        == 200
    )
    jr_b.refresh_from_db()
    assert jr_b.enrollment_id == enrollment_b.pk
    registration.refresh_from_db()
    assert registration.user_id == user.pk
    assert User.objects.filter(email="student@example.com").count() == 1

    # Learner scope spans both courses.
    learner = Client(enforce_csrf_checks=True)
    assert _login(learner, "student@example.com", PASSWORD).status_code == 200
    rows = _json(learner.get(LEARNER_URL))["results"]
    assert {r["course_id"] for r in rows} == {str(course.pk), str(other_course.pk)}

    # Revoking course A leaves course B access (and the login) intact.
    _login(csrf_client, "instructor@example.com")
    assert _send(csrf_client, "POST", _action_url(course, jr_a, "revoke")).status_code == 200
    user.refresh_from_db()
    assert user.is_active is True
    rows = _json(learner.get(LEARNER_URL))["results"]
    assert [r["course_id"] for r in rows] == [str(other_course.pk)]
    registration.refresh_from_db()
    assert registration.status == StudentRegistration.Status.APPROVED

    # Revoking the last approved link deactivates the login.
    _login(csrf_client, "outsider@example.com")
    _send(csrf_client, "POST", _action_url(other_course, jr_b, "revoke"))
    user.refresh_from_db()
    assert user.is_active is False
    registration.refresh_from_db()
    assert registration.status == StudentRegistration.Status.REVOKED


@pytest.mark.django_db
def test_existing_account_joins_second_course_via_invite(
    csrf_client: Client, course: Course, other_course: Course, enrollment: Enrollment
) -> None:
    """An authenticated learner presents a second course's invite code:
    no credentials are re-submitted and the join lands on their existing
    registration claim."""
    _registration, jr_a = _join(_make_invite(course)[1])
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, jr_a, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    # The approved learner opens course B's invite and joins while
    # authenticated — only the claimed student ID is submitted; any
    # credential fields are ignored.
    _invite_b, token_b = _make_invite(other_course)
    learner = Client(enforce_csrf_checks=True)
    assert _login(learner, "student@example.com", PASSWORD).status_code == 200
    response = _send(
        learner,
        "POST",
        _join_url(token_b),
        {
            "student_id": "S002",
            "email": "attacker@example.com",
            "name": "X",
            "password": "whatever-pass-1",
        },
    )
    assert response.status_code == 201
    assert _json(response)["status"] == "pending"

    registration = StudentRegistration.objects.get(email="student@example.com")
    jr_b = registration.join_requests.get(course=other_course)
    assert jr_b.status == CourseJoinRequest.Status.PENDING
    # No new registration or account was created for the submitted email.
    assert not StudentRegistration.objects.filter(email="attacker@example.com").exists()


@pytest.mark.django_db
def test_anonymous_join_requires_password_for_existing_registration(
    csrf_client: Client, course: Course, other_course: Course, enrollment: Enrollment
) -> None:
    """An anonymous caller cannot attach join requests to an email that
    already holds an open registration without proving its password —
    including on auto-approve invites."""
    _invite_a, token_a = _make_invite(course)
    registration, jr_a = _join(token_a)
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, jr_a, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    # Approved registration + valid auto invite + victim's email + wrong
    # password: uniform 404, no join request, no account mutation.
    _invite_b, token_b = _make_invite(other_course, mode="auto")
    anon = Client(enforce_csrf_checks=True)
    response = _send(
        anon,
        "POST",
        _join_url(token_b),
        {
            "email": "student@example.com",
            "name": "X",
            "password": "wrong-password-1",
            "student_id": "S002",
        },
    )
    assert response.status_code == 404
    registration.refresh_from_db()
    assert registration.join_requests.filter(course=other_course).count() == 0

    # The correct password reuses the claim and creates the join request.
    response = _send(
        anon,
        "POST",
        _join_url(token_b),
        {
            "email": "student@example.com",
            "name": "X",
            "password": PASSWORD,
            "student_id": "S002",
        },
    )
    assert response.status_code == 201


@pytest.mark.django_db
def test_second_course_approval_preserves_user_credentials(
    csrf_client: Client, course: Course, other_course: Course, connection: LmsConnection
) -> None:
    """Approving a second course must not roll back a password reset or
    profile edit made after the first approval."""
    student_a = Student.objects.create(
        connection=connection, provider_user_id="stu-a", name="Roster A"
    )
    enrollment_a = Enrollment.objects.create(course=course, student=student_a)
    student_b = Student.objects.create(
        connection=connection, provider_user_id="stu-b", name="Roster B"
    )
    enrollment_b = Enrollment.objects.create(course=other_course, student=student_b)

    _invite_a, token_a = _make_invite(course)
    _invite_b, token_b = _make_invite(other_course)
    registration, jr_a = _join(token_a)
    _registration, jr_b = _join(token_b)

    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, jr_a, "approve"),
        {"enrollment_id": enrollment_a.pk},
    )
    registration.refresh_from_db()
    user = registration.user
    assert user is not None

    # The learner resets their password and edits their name.
    user.set_password("new-passphrase-2")
    user.first_name = "Renamed"
    user.save(update_fields=["password", "first_name"])

    _login(csrf_client, "outsider@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(other_course, jr_b, "approve"),
        {"enrollment_id": enrollment_b.pk},
    )

    user.refresh_from_db()
    assert user.check_password("new-passphrase-2")
    assert user.first_name == "Renamed"
    relogin = Client(enforce_csrf_checks=True)
    assert _login(relogin, "student@example.com", "new-passphrase-2").status_code == 200


# --- auto-approve invites ------------------------------------------------------


@pytest.mark.django_db
def test_auto_invite_approves_on_unique_roster_login_id_match(
    csrf_client: Client, course: Course, connection: LmsConnection
) -> None:
    student = Student.objects.create(
        connection=connection,
        provider_user_id="stu-auto",
        name="Auto Student",
        login_id="student@example.com",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    response = _send(
        csrf_client,
        "POST",
        _join_url(token),
        {
            "email": "student@example.com",
            "name": "Claimed",
            "password": PASSWORD,
            "student_id": "S777",
        },
    )
    assert response.status_code == 201
    assert _json(response)["status"] == "approved"

    join_request = CourseJoinRequest.objects.get(course=course)
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    assert join_request.auto_approved is True
    assert join_request.enrollment_id == enrollment.pk
    assert join_request.decided_by is None
    registration = join_request.registration
    assert registration.status == StudentRegistration.Status.APPROVED
    assert registration.user is not None
    assert registration.user.check_password(PASSWORD)
    # The auto-approval is audited with its roster-match basis.
    event = registration.events.get(action=StudentRegistrationEvent.Action.APPROVED)
    assert "auto-approved" in event.detail


@pytest.mark.django_db
def test_auto_invite_falls_back_to_manual_queue_without_unique_match(
    csrf_client: Client, course: Course, connection: LmsConnection
) -> None:
    # No roster match at all.
    _invite, token = _make_invite(course, mode="auto")
    _registration, join_request = _join(token)
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert join_request.auto_approved is False

    # An ambiguous match (two active enrollments sharing the login_id)
    # also stays pending.
    for pid in ("stu-x", "stu-y"):
        student = Student.objects.create(
            connection=connection,
            provider_user_id=pid,
            name="Dup",
            login_id="student2@example.com",
        )
        Enrollment.objects.create(course=course, student=student)
    _registration2, join_request2 = _join(token, email="student2@example.com", name="Second")
    assert join_request2.status == CourseJoinRequest.Status.PENDING
    assert join_request2.auto_approved is False


@pytest.mark.django_db
def test_auto_invite_does_not_match_inactive_or_sis_only_wrong_course(
    csrf_client: Client, course: Course, other_course: Course, connection: LmsConnection
) -> None:
    """Auto-match is scoped to the invited course's active enrollments:
    a sis_user_id match in another course does not approve here."""
    student = Student.objects.create(
        connection=connection,
        provider_user_id="stu-other",
        name="Other",
        sis_user_id="student3@example.com",
    )
    Enrollment.objects.create(course=other_course, student=student)
    _invite, token = _make_invite(course, mode="auto")
    _registration, join_request = _join(token, email="student3@example.com", name="Third")
    assert join_request.status == CourseJoinRequest.Status.PENDING

    # An inactive enrollment in this course does not match either.
    student2 = Student.objects.create(
        connection=connection,
        provider_user_id="stu-inactive",
        name="Inactive",
        login_id="student4@example.com",
    )
    inactive = Enrollment.objects.create(course=course, student=student2)
    inactive.state = Enrollment.State.INACTIVE
    inactive.save(update_fields=["state"])
    _registration2, join_request2 = _join(token, email="student4@example.com", name="Fourth")
    assert join_request2.status == CourseJoinRequest.Status.PENDING


@pytest.mark.django_db
def test_auto_invite_never_uses_manual_roster_rows_as_evidence(course: Course) -> None:
    """Manual rows are instructor-entered, not provider-verified identity
    evidence; even an exact email/SIS match stays in the manual queue."""
    student = Student.objects.create(
        connection=None,
        provider_user_id="manual-auto-evidence",
        name="Manual Student",
        login_id="manual.auto@example.com",
        sis_user_id="S555",
        manually_added=True,
    )
    Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    _registration, join_request = _join(
        token, email="manual.auto@example.com", name="Manual Claim", student_id="S555"
    )
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert join_request.auto_approved is False
    assert join_request.enrollment is None


@pytest.mark.django_db
def test_auto_invite_roster_match_is_case_insensitive(
    course: Course, connection: LmsConnection
) -> None:
    student = Student.objects.create(
        connection=connection,
        provider_user_id="stu-case",
        name="Case Student",
        login_id="MixedCase@Example.com",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    _registration, join_request = _join(token, email="mixedcase@example.com", name="Lower")
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    assert join_request.auto_approved is True
    assert join_request.enrollment_id == enrollment.pk


@pytest.mark.django_db
def test_auto_invite_login_id_and_sis_id_on_different_students_is_ambiguous(
    course: Course, connection: LmsConnection
) -> None:
    """login_id on one roster row and sis_user_id on another is two
    matches — the join stays pending rather than guessing."""
    for pid, field, value in (
        ("stu-l", "login_id", "split@example.com"),
        ("stu-s", "sis_user_id", "split@example.com"),
    ):
        student = Student.objects.create(
            connection=connection,
            provider_user_id=pid,
            name="Split",
            **{field: value},
        )
        Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    _registration, join_request = _join(token, email="split@example.com", name="Split")
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert join_request.auto_approved is False


@pytest.mark.django_db
def test_auto_invite_approves_on_unique_roster_student_id_match(
    course: Course, connection: LmsConnection
) -> None:
    """ADR 0110: the claimed student ID matches a roster ``sis_user_id``
    even when the claimed email matches nothing."""
    student = Student.objects.create(
        connection=connection,
        provider_user_id="stu-sid",
        name="ID Student",
        login_id="other-login@example.com",
        sis_user_id="S12345",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    _registration, join_request = _join(
        token, email="id.student@example.com", name="ID Claim", student_id="S12345"
    )
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    assert join_request.auto_approved is True
    assert join_request.enrollment_id == enrollment.pk


@pytest.mark.django_db
def test_auto_invite_student_id_match_on_login_id(
    course: Course, connection: LmsConnection
) -> None:
    """The claimed student ID also matches roster ``login_id``."""
    student = Student.objects.create(
        connection=connection,
        provider_user_id="stu-lid",
        name="Login ID Student",
        login_id="S67890",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    _registration, join_request = _join(
        token, email="lid.student@example.com", name="LID Claim", student_id="S67890"
    )
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    assert join_request.enrollment_id == enrollment.pk


@pytest.mark.django_db
def test_auto_invite_split_email_and_student_id_claims_stay_pending(
    course: Course, connection: LmsConnection
) -> None:
    """Email matching enrollment A while the student ID matches
    enrollment B is ambiguous — the join stays pending rather than
    guessing which claim is real."""
    for pid, field, value in (
        ("stu-e", "login_id", "split2@example.com"),
        ("stu-i", "sis_user_id", "S24680"),
    ):
        student = Student.objects.create(
            connection=connection,
            provider_user_id=pid,
            name="Split",
            **{field: value},
        )
        Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    _registration, join_request = _join(
        token, email="split2@example.com", name="Split", student_id="S24680"
    )
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert join_request.auto_approved is False


@pytest.mark.django_db
def test_pending_join_resubmission_corrects_student_id_and_rematches(
    course: Course, connection: LmsConnection
) -> None:
    """Resubmitting a pending join with a corrected student ID updates
    the request and re-runs auto-approval (ADR 0110)."""
    student = Student.objects.create(
        connection=connection,
        provider_user_id="stu-fix",
        name="Fix Student",
        sis_user_id="S13579",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    registration, join_request = _join(
        token, email="fix.student@example.com", name="Fix", student_id="S00000"
    )
    assert join_request.status == CourseJoinRequest.Status.PENDING

    # Same email + password proves ownership of the claim; the corrected
    # ID updates the pending row and auto-approves against the roster.
    client = Client(enforce_csrf_checks=True)
    response = _send(
        client,
        "POST",
        _join_url(token),
        {
            "email": "fix.student@example.com",
            "name": "Fix",
            "password": PASSWORD,
            "student_id": "S13579",
        },
    )
    assert response.status_code == 201
    assert _json(response)["status"] == "approved"

    join_request.refresh_from_db()
    assert join_request.student_id == "S13579"
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    assert join_request.auto_approved is True
    assert join_request.enrollment_id == enrollment.pk
    registration.refresh_from_db()
    assert registration.student_id == "S13579"


@pytest.mark.django_db
def test_join_requires_student_id(csrf_client: Client, course: Course) -> None:
    _invite, token = _make_invite(course)
    response = _send(
        csrf_client,
        "POST",
        _join_url(token),
        {
            "email": "missing.id@example.com",
            "name": "Missing ID",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 400
    assert "student_id" in _json(response)["field_errors"]


@pytest.mark.django_db
def test_authenticated_join_requires_student_id(csrf_client: Client, course: Course) -> None:
    """The session-identity join path also requires the claimed ID."""
    registration_services.submit_registration(
        email="authed.join@example.com", name="Authed", password=PASSWORD
    )
    # The learner login exists the way approval creates it.
    User.objects.create_user(email="authed.join@example.com", password=PASSWORD)
    _invite, token = _make_invite(course)
    _login(csrf_client, "authed.join@example.com", PASSWORD)

    response = _send(csrf_client, "POST", _join_url(token), {})
    assert response.status_code == 400

    response = _send(csrf_client, "POST", _join_url(token), {"student_id": "S555"})
    assert response.status_code == 201
    assert _json(response)["status"] == "pending"
    assert CourseJoinRequest.objects.get(course=course).student_id == "S555"


@pytest.mark.django_db
def test_registration_student_id_optional_and_exposed_to_learner(
    csrf_client: Client, course: Course
) -> None:
    """Standalone registration accepts an optional student ID; once the
    learner is approved, ``/learner/registration/`` exposes it for the
    join-page pre-fill (ADR 0110)."""
    response = _send(
        csrf_client,
        "POST",
        REGISTER_URL,
        {
            "email": "prefill@example.com",
            "name": "Prefill",
            "password": PASSWORD,
            "student_id": "S99999",
        },
    )
    assert response.status_code == 201
    registration = StudentRegistration.objects.get(email="prefill@example.com")
    assert registration.student_id == "S99999"

    # Registration without the field still works.
    response = _send(
        csrf_client,
        "POST",
        REGISTER_URL,
        {
            "email": "noid@example.com",
            "name": "No ID",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 201
    assert StudentRegistration.objects.get(email="noid@example.com").student_id == ""


@pytest.mark.django_db
def test_auto_invite_approval_failure_falls_back_to_pending(
    course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If auto-approval hits an invariant (here: a conflict), the join
    request stays pending for manual review instead of erroring."""
    from config.exceptions import ConflictError

    student = Student.objects.create(
        connection=connection,
        provider_user_id="stu-fail",
        name="Fail Student",
        login_id="fail@example.com",
    )
    Enrollment.objects.create(course=course, student=student)
    _invite, token = _make_invite(course, mode="auto")

    def boom(**kwargs: Any) -> Any:
        raise ConflictError("simulated approval conflict")

    monkeypatch.setattr(registration_services, "approve_join_request", boom)
    _registration, join_request = _join(token, email="fail@example.com", name="Fail")
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert join_request.auto_approved is False


# --- invite management (instructor API) ---------------------------------------


@pytest.mark.django_db
def test_instructor_manages_invite_lifecycle(
    csrf_client: Client, course: Course, outsider: User
) -> None:
    base = f"{COURSES_URL}{course.pk}/invite/"
    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(base).status_code == 404
    assert _send(csrf_client, "POST", base, {}).status_code == 404

    _login(csrf_client, "instructor@example.com")
    # No invite yet.
    assert csrf_client.get(base).status_code == 404

    created = _send(csrf_client, "POST", base, {"approval_mode": "auto"})
    assert created.status_code == 201
    body = _json(created)
    token = body["token"]
    assert body["approval_mode"] == "auto"
    assert body["active"] is True
    assert body["invite_path"] == f"/join/{token}"
    # Lookup still uses the hash; the raw token is additionally stored
    # Fernet-encrypted so instructors can re-display the current code
    # (ADR 0059). The ciphertext must never contain the plaintext token.
    invite = CourseInvite.objects.get(course=course)
    assert invite.token_hash == CourseInvite.hash_token(token)
    assert token not in invite.token_hash
    assert invite.token_encrypted
    assert token not in invite.token_encrypted
    assert decrypt_token(invite.token_encrypted) == token

    # Duplicate create conflicts; rotate replaces the token.
    assert _send(csrf_client, "POST", base, {}).status_code == 409
    rotated = _send(csrf_client, "POST", f"{base}rotate/")
    assert rotated.status_code == 200
    new_token = _json(rotated)["token"]
    assert new_token != token
    # The old token is dead; the new one resolves.
    assert csrf_client.get(f"/api/v1/invites/{token}/").status_code == 404
    assert csrf_client.get(f"/api/v1/invites/{new_token}/").status_code == 200

    # Disable and mode change via PATCH.
    patched = _send(csrf_client, "PATCH", base, {"active": False, "approval_mode": "manual"})
    assert patched.status_code == 200
    assert _json(patched)["active"] is False
    assert _json(patched)["approval_mode"] == "manual"
    assert csrf_client.get(f"/api/v1/invites/{new_token}/").status_code == 404

    # TA cannot manage invites.
    ta = User.objects.create_user(email="ta2@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    _login(csrf_client, "ta2@example.com")
    assert csrf_client.get(base).status_code == 403


@pytest.mark.django_db
def test_invite_get_returns_current_code(csrf_client: Client, course: Course) -> None:
    """GET /invite/ decrypts and returns the current code so the roster
    page can display it after a reload (ADR 0059)."""
    base = f"{COURSES_URL}{course.pk}/invite/"
    _login(csrf_client, "instructor@example.com")

    invite, token = _make_invite(course)
    fetched = csrf_client.get(base)
    assert fetched.status_code == 200
    body = _json(fetched)
    assert body["token"] == token
    assert body["invite_path"] == f"/join/{token}"

    # Rotation is reflected on the next read.
    new_token = CourseInvite.rotate(invite)
    body = _json(csrf_client.get(base))
    assert body["token"] == new_token
    assert body["invite_path"] == f"/join/{new_token}"


@pytest.mark.django_db
def test_invite_get_token_null_when_undecryptable(csrf_client: Client, course: Course) -> None:
    """A missing/undecryptable ciphertext degrades to null fields rather
    than a 500 (e.g. key loss before rotation)."""
    base = f"{COURSES_URL}{course.pk}/invite/"
    _make_invite(course)
    _login(csrf_client, "instructor@example.com")
    with override_settings(LMS_TOKEN_KEY="not-a-fernet-key"):
        response = csrf_client.get(base)
    assert response.status_code == 200
    body = _json(response)
    assert body["token"] is None
    assert body["invite_path"] is None


@pytest.mark.django_db
def test_invite_get_token_null_when_ciphertext_under_other_key(
    csrf_client: Client, course: Course
) -> None:
    """Realistic rotation-without-reencrypt case: the stored ciphertext
    was produced under a different valid key, so decrypt fails."""
    base = f"{COURSES_URL}{course.pk}/invite/"
    key_a = Fernet.generate_key().decode()
    key_b = Fernet.generate_key().decode()
    with override_settings(LMS_TOKEN_KEY=key_a):
        _make_invite(course)
    _login(csrf_client, "instructor@example.com")
    with override_settings(LMS_TOKEN_KEY=key_b):
        response = csrf_client.get(base)
    assert response.status_code == 200
    body = _json(response)
    assert body["token"] is None
    assert body["invite_path"] is None


@pytest.mark.django_db
def test_invite_create_returns_503_without_encryption_key(
    csrf_client: Client, course: Course
) -> None:
    """Without CORNMARK_LMS_TOKEN_KEY the code cannot be encrypted at
    rest, so create fails cleanly instead of 500ing."""
    base = f"{COURSES_URL}{course.pk}/invite/"
    _login(csrf_client, "instructor@example.com")
    with override_settings(LMS_TOKEN_KEY=""):
        created = _send(csrf_client, "POST", base, {})
    assert created.status_code == 503
    assert _json(created)["code"] == "invite_crypto_unavailable"
    assert not CourseInvite.objects.filter(course=course).exists()


@pytest.mark.django_db
def test_invite_rotate_returns_503_without_encryption_key(
    csrf_client: Client, course: Course
) -> None:
    """Same clean failure on rotate; the stored hash/token are untouched."""
    base = f"{COURSES_URL}{course.pk}/invite/"
    invite, token = _make_invite(course)
    original_hash = invite.token_hash
    _login(csrf_client, "instructor@example.com")
    with override_settings(LMS_TOKEN_KEY=""):
        rotated = _send(csrf_client, "POST", f"{base}rotate/")
    assert rotated.status_code == 503
    assert _json(rotated)["code"] == "invite_crypto_unavailable"
    invite.refresh_from_db()
    assert invite.token_hash == original_hash
    # The pre-existing code still resolves.
    assert csrf_client.get(f"/api/v1/invites/{token}/").status_code == 200


# --- concurrency (real PostgreSQL, independent connections) -------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_approvals_to_same_enrollment_serialize(
    course: Course, connection: LmsConnection, instructor: User
) -> None:
    """Two pending join requests approved to the same roster enrollment:
    the partial unique index lets exactly one win; the loser gets 409."""
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-race", name="Race Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    join_requests = []
    for i in range(2):
        registration = StudentRegistration.objects.create(
            email=f"race{i}@example.com", name="R", password_hash=make_password("race-pw")
        )
        join_requests.append(
            CourseJoinRequest.objects.create(registration=registration, course=course)
        )
    barrier = threading.Barrier(2)
    outcomes: dict[int, str] = {}

    def worker(join_request: CourseJoinRequest) -> None:
        try:
            barrier.wait(timeout=10)
            registration_services.approve_join_request(
                join_request=join_request, enrollment=enrollment, actor=instructor
            )
            outcomes[join_request.pk] = "ok"
        except Exception as exc:
            outcomes[join_request.pk] = type(exc).__name__
        finally:
            db_connection.close()

    threads = [threading.Thread(target=worker, args=(jr,)) for jr in join_requests]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)

    assert sorted(outcomes.values()) == ["ConflictError", "ok"]
    approved = CourseJoinRequest.objects.filter(status="approved", enrollment=enrollment)
    assert approved.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_approve_and_reject_on_same_join_request(
    course: Course, connection: LmsConnection, instructor: User
) -> None:
    """Approve vs reject race on one join request: row lock serializes
    them; exactly one transition wins and the loser conflicts."""
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-race2", name="Race Two"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    registration = StudentRegistration.objects.create(
        email="race-single@example.com", name="R", password_hash=make_password("race-pw")
    )
    join_request = CourseJoinRequest.objects.create(registration=registration, course=course)
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def approver() -> None:
        try:
            barrier.wait(timeout=10)
            registration_services.approve_join_request(
                join_request=join_request, enrollment=enrollment, actor=instructor
            )
            outcomes["approve"] = "ok"
        except Exception as exc:
            outcomes["approve"] = type(exc).__name__
        finally:
            db_connection.close()

    def rejecter() -> None:
        try:
            barrier.wait(timeout=10)
            registration_services.reject_join_request(join_request=join_request, actor=instructor)
            outcomes["reject"] = "ok"
        except Exception as exc:
            outcomes["reject"] = type(exc).__name__
        finally:
            db_connection.close()

    threads = [threading.Thread(target=approver), threading.Thread(target=rejecter)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert outcomes["approve"] in {"ok", "ConflictError"}
    assert outcomes["reject"] in {"ok", "ConflictError"}
    assert sorted(outcomes.values()).count("ok") == 1
    join_request.refresh_from_db()
    assert join_request.status in {"approved", "rejected"}


@pytest.mark.django_db(transaction=True)
def test_concurrent_duplicate_submissions_create_one_registration(
    db: None,
) -> None:
    """Two simultaneous submissions for the same email: the unique-open
    index plus IntegrityError fallback yields exactly one row."""
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def submit() -> None:
        try:
            barrier.wait(timeout=10)
            registration_services.submit_registration(
                email="dupe@example.com", name="Dupe", password=PASSWORD
            )
        except BaseException as exc:
            errors.append(exc)
        finally:
            db_connection.close()

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == []
    assert StudentRegistration.objects.filter(email="dupe@example.com").count() == 1


@pytest.mark.django_db
def test_learner_cancels_own_pending_join_request(
    csrf_client: Client,
    course: Course,
    other_course: Course,
    enrollment: Enrollment,
) -> None:
    # An approved link in `course` gives the learner a login account.
    _registration, join_request = _join(_make_invite(course)[1])
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    learner = Client(enforce_csrf_checks=True)
    assert _login(learner, "student@example.com", PASSWORD).status_code == 200

    # A second pending request is cancellable by its owner.
    _invite_b, token_b = _make_invite(other_course)
    assert _send(learner, "POST", _join_url(token_b), {"student_id": "S002"}).status_code == 201
    registration = StudentRegistration.objects.get(email="student@example.com")
    pending = registration.join_requests.get(course=other_course)
    cancel_url = f"/api/v1/learner/join-requests/{pending.pk}/cancel/"

    response = _send(learner, "POST", cancel_url)
    assert response.status_code == 200
    assert _json(response)["status"] == "cancelled"
    pending.refresh_from_db()
    assert pending.status == CourseJoinRequest.Status.CANCELLED
    assert pending.decided_by is not None
    assert pending.decided_by.email == "student@example.com"
    assert StudentRegistrationEvent.objects.filter(
        join_request=pending,
        action=StudentRegistrationEvent.Action.CANCELLED,
    ).exists()

    # The cancelled link stays visible in the learner's registration view
    # and surfaces in the course's instructor queue as a decided row.
    links = {
        link["course_id"]: link
        for link in _json(learner.get(LEARNER_REGISTRATION_URL))["course_links"]
    }
    assert links[str(other_course.pk)]["status"] == "cancelled"
    _login(csrf_client, "outsider@example.com")
    decided = _json(csrf_client.get(f"{_list_url(other_course)}?status=cancelled"))["results"]
    assert [row["id"] for row in decided] == [str(pending.pk)]

    # Cancellation is terminal for the row; a fresh request is allowed.
    assert _send(learner, "POST", cancel_url).status_code == 409
    assert _send(learner, "POST", _join_url(token_b), {"student_id": "S002"}).status_code == 201
    fresh = registration.join_requests.get(
        course=other_course, status=CourseJoinRequest.Status.PENDING
    )
    assert fresh.pk != pending.pk


@pytest.mark.django_db
def test_learner_cannot_cancel_foreign_approved_or_anonymous_requests(
    csrf_client: Client,
    course: Course,
    other_course: Course,
    enrollment: Enrollment,
) -> None:
    _registration, join_request = _join(_make_invite(course)[1])
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, join_request, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    learner = Client(enforce_csrf_checks=True)
    assert _login(learner, "student@example.com", PASSWORD).status_code == 200
    _invite_b, token_b = _make_invite(other_course)
    assert _send(learner, "POST", _join_url(token_b), {"student_id": "S002"}).status_code == 201
    pending = StudentRegistration.objects.get(email="student@example.com").join_requests.get(
        course=other_course
    )
    cancel_url = f"/api/v1/learner/join-requests/{pending.pk}/cancel/"

    # Anonymous callers get 401; unrelated staff get 404 (no registration row
    # under their user), never another learner's request.
    assert Client(enforce_csrf_checks=True).post(cancel_url).status_code == 401
    outsider_client = Client(enforce_csrf_checks=True)
    assert _login(outsider_client, "outsider@example.com").status_code == 200
    assert _send(outsider_client, "POST", cancel_url).status_code == 404

    # An approved request is not pending and cannot be cancelled.
    approved_url = f"/api/v1/learner/join-requests/{join_request.pk}/cancel/"
    assert _send(learner, "POST", approved_url).status_code == 409
    pending.refresh_from_db()
    assert pending.status == CourseJoinRequest.Status.PENDING
