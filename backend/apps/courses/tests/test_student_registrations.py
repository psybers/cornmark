"""Student registration approval workflow tests (P14-02, ADR 0038).

Covers the course-scoped instructor API (list/approve/reject/revoke),
the authorization matrix (TA/non-member/staff flags), learner scope,
state-transition conflicts, and real-PostgreSQL concurrency for the
approval races.
"""

import json
import threading
from typing import Any, cast

import pytest
from django.contrib.auth.hashers import make_password
from django.db import connection as db_connection
from django.test import Client

from apps.accounts import services as registration_services
from apps.accounts.models import StudentRegistration, StudentRegistrationEvent, User
from apps.courses.models import Course, CourseMember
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


def _list_url(course: Course) -> str:
    return f"{COURSES_URL}{course.pk}/registrations/"


def _action_url(course: Course, registration: StudentRegistration, action: str) -> str:
    return f"{_list_url(course)}{registration.pk}/{action}/"


# --- instructor queue ------------------------------------------------------


@pytest.mark.django_db
def test_instructor_lists_pending_and_course_linked_registrations(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    pending = _register(csrf_client)
    other_pending = _register(csrf_client, email="other@example.com")

    _login(csrf_client, "instructor@example.com")
    response = csrf_client.get(_list_url(course))
    assert response.status_code == 200
    results = _json(response)["results"]
    assert {r["id"] for r in results} == {str(pending.pk), str(other_pending.pk)}
    assert all(r["status"] == "pending" for r in results)
    assert all(r["enrollment"] is None for r in results)

    # After approval the registration stays visible via its course link.
    approved = _send(
        csrf_client,
        "POST",
        _action_url(course, pending, "approve"),
        {"enrollment_id": enrollment.pk},
    )
    assert approved.status_code == 200
    response = csrf_client.get(_list_url(course))
    statuses = {r["id"]: r["status"] for r in _json(response)["results"]}
    assert statuses[str(pending.pk)] == "approved"
    approved_row = next(r for r in _json(response)["results"] if r["id"] == str(pending.pk))
    assert approved_row["enrollment"]["student_name"] == "Roster Student"


@pytest.mark.django_db
def test_registration_list_supports_status_and_search_filters(
    csrf_client: Client, course: Course
) -> None:
    _register(csrf_client, email="ann@example.com", name="Ann Lee")
    _register(csrf_client, email="bob@example.com", name="Bob Ray")
    _login(csrf_client, "instructor@example.com")

    response = csrf_client.get(f"{_list_url(course)}?q=ann")
    assert [r["email"] for r in _json(response)["results"]] == ["ann@example.com"]

    response = csrf_client.get(f"{_list_url(course)}?status=approved")
    assert _json(response)["results"] == []

    response = csrf_client.get(f"{_list_url(course)}?status=bogus")
    assert response.status_code == 400


@pytest.mark.django_db
def test_ta_and_nonmember_cannot_read_registration_queue(
    csrf_client: Client, course: Course, ta: User, outsider: User
) -> None:
    _register(csrf_client)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)

    _login(csrf_client, "ta@example.com")
    assert csrf_client.get(_list_url(course)).status_code == 403

    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(_list_url(course)).status_code == 404


# --- approve / reject / revoke ---------------------------------------------


@pytest.mark.django_db
def test_approve_creates_learner_login_and_links_enrollment(
    csrf_client: Client, course: Course, enrollment: Enrollment, instructor: User
) -> None:
    registration = _register(csrf_client, name="Claimed Student")
    _login(csrf_client, "instructor@example.com")

    response = _send(
        csrf_client,
        "POST",
        _action_url(course, registration, "approve"),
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

    registration.refresh_from_db()
    assert registration.user is not None
    assert registration.enrollment_id == enrollment.pk
    assert registration.decided_by_id == instructor.pk
    assert registration.decided_at is not None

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
    assert actions == [("submitted", None), ("approved", instructor.pk)]


@pytest.mark.django_db
def test_approved_learner_can_login_but_only_sees_learner_scope(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    registration = _register(csrf_client)
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, registration, "approve"),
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
def test_learner_registration_status_shows_own_record_only(
    csrf_client: Client, course: Course, enrollment: Enrollment, outsider: User
) -> None:
    registration = _register(csrf_client, name="Claimed Student")
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, registration, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    learner = Client(enforce_csrf_checks=True)
    assert _login(learner, "student@example.com", PASSWORD).status_code == 200
    response = learner.get(LEARNER_REGISTRATION_URL)
    assert response.status_code == 200
    body = _json(response)
    assert body["status"] == "approved"
    assert body["email"] == "student@example.com"
    assert body["name"] == "Claimed Student"
    assert body["decided_by_email"] == "instructor@example.com"
    assert body["enrollment"]["course_id"] == str(course.pk)
    assert body["enrollment"]["course_name"] == "Biology 101"
    assert body["enrollment"]["student_name"] == "Roster Student"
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
def test_reject_is_terminal_for_row_but_allows_reregistration(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    registration = _register(csrf_client)
    _login(csrf_client, "instructor@example.com")

    response = _send(csrf_client, "POST", _action_url(course, registration, "reject"))
    assert response.status_code == 200
    assert _json(response)["status"] == "rejected"
    registration.refresh_from_db()
    decider = registration.decided_by
    assert decider is not None and decider.email == "instructor@example.com"
    assert not User.objects.filter(email="student@example.com").exists()

    # The rejected row cannot transition again — even with a valid
    # enrollment the service rejects the stale-state write with 409.
    assert (
        _send(csrf_client, "POST", _action_url(course, registration, "reject")).status_code == 409
    )
    assert (
        _send(
            csrf_client,
            "POST",
            _action_url(course, registration, "approve"),
            {
                "enrollment_id": enrollment.pk,
            },
        ).status_code
        == 409
    )

    # A fresh registration for the same email is allowed and stays pending.
    fresh = _register(csrf_client, name="Retry Student")
    assert fresh.pk != registration.pk
    assert fresh.status == StudentRegistration.Status.PENDING


@pytest.mark.django_db
def test_revoke_disables_login_and_learner_scope_immediately(
    csrf_client: Client, course: Course, enrollment: Enrollment
) -> None:
    registration = _register(csrf_client)
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, registration, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    learner = Client(enforce_csrf_checks=True)
    assert _login(learner, "student@example.com", PASSWORD).status_code == 200
    assert len(_json(learner.get(LEARNER_URL))["results"]) == 1

    response = _send(csrf_client, "POST", _action_url(course, registration, "revoke"))
    assert response.status_code == 200
    assert _json(response)["status"] == "revoked"

    # Revocation is effective on subsequent requests and new logins: the
    # dead session is anonymous, so learner scope is unreachable entirely.
    assert learner.get(ME_URL).status_code == 401
    assert learner.get(LEARNER_URL).status_code == 401
    assert _login(learner, "student@example.com", PASSWORD).status_code == 401

    registration.refresh_from_db()
    learner_user = registration.user
    assert learner_user is not None and learner_user.is_active is False
    # Links are preserved for audit; only status gates access.
    assert registration.enrollment_id == enrollment.pk
    assert registration.user_id is not None

    # A revoked registration cannot be re-approved or re-revoked.
    assert (
        _send(
            csrf_client,
            "POST",
            _action_url(course, registration, "approve"),
            {
                "enrollment_id": enrollment.pk,
            },
        ).status_code
        == 409
    )
    assert (
        _send(csrf_client, "POST", _action_url(course, registration, "revoke")).status_code == 404
    )


@pytest.mark.django_db
def test_approve_rejects_foreign_or_inactive_enrollments(
    csrf_client: Client, course: Course, enrollment: Enrollment, other_course: Course
) -> None:
    from apps.lms.models import Student as RosterStudent

    registration = _register(csrf_client)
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
        _action_url(course, registration, "approve"),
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
        _action_url(course, registration, "approve"),
        {"enrollment_id": enrollment.pk},
    )
    assert response.status_code == 400
    registration.refresh_from_db()
    assert registration.status == "pending"


@pytest.mark.django_db
def test_approve_conflicts_when_account_already_exists(
    csrf_client: Client, course: Course, enrollment: Enrollment, instructor: User
) -> None:
    # A student registers using a staff member's email: the pending
    # registration is recorded, but approval can never attach it to the
    # existing account.
    registration = _register(csrf_client, email="instructor@example.com")
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        _action_url(course, registration, "approve"),
        {"enrollment_id": enrollment.pk},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "conflict"
    registration.refresh_from_db()
    assert registration.status == "pending"


@pytest.mark.django_db
def test_ta_and_nonmember_cannot_decide_registrations(
    csrf_client: Client, course: Course, enrollment: Enrollment, ta: User, outsider: User
) -> None:
    registration = _register(csrf_client)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)

    _login(csrf_client, "ta@example.com")
    assert (
        _send(
            csrf_client,
            "POST",
            _action_url(course, registration, "approve"),
            {
                "enrollment_id": enrollment.pk,
            },
        ).status_code
        == 403
    )
    assert (
        _send(csrf_client, "POST", _action_url(course, registration, "reject")).status_code == 403
    )

    _login(csrf_client, "outsider@example.com")
    for action in ("approve", "reject", "revoke"):
        url = _action_url(course, registration, action)
        payload = {"enrollment_id": enrollment.pk} if action == "approve" else None
        assert _send(csrf_client, "POST", url, payload).status_code == 404

    registration.refresh_from_db()
    assert registration.status == "pending"


@pytest.mark.django_db
def test_instructor_of_other_course_cannot_revoke_or_see_linked_registration(
    csrf_client: Client, course: Course, other_course: Course, enrollment: Enrollment
) -> None:
    registration = _register(csrf_client)
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        _action_url(course, registration, "approve"),
        {"enrollment_id": enrollment.pk},
    )

    # Log in as the other course's instructor.
    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(_list_url(other_course)).status_code == 200
    # The approved registration is not in the other course's queue: only
    # pending registrations plus this course's links are listed.
    ids = [r["id"] for r in _json(csrf_client.get(_list_url(other_course)))["results"]]
    assert str(registration.pk) not in ids
    # Revoke via the wrong course 404s; the approval stands.
    assert (
        _send(csrf_client, "POST", _action_url(other_course, registration, "revoke")).status_code
        == 404
    )
    registration.refresh_from_db()
    assert registration.status == "approved"


# --- concurrency (real PostgreSQL, independent connections) -----------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_approvals_to_same_enrollment_serialize(
    course: Course, connection: LmsConnection, instructor: User
) -> None:
    """Two pending registrations approved to the same roster enrollment:
    the partial unique index lets exactly one win; the loser gets 409."""
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-race", name="Race Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    regs = [
        StudentRegistration.objects.create(
            email=f"race{i}@example.com", name="R", password_hash=make_password("race-pw")
        )
        for i in range(2)
    ]
    barrier = threading.Barrier(2)
    outcomes: dict[int, str] = {}

    def worker(registration: StudentRegistration) -> None:
        try:
            barrier.wait(timeout=10)
            registration_services.approve_registration(
                registration=registration, enrollment=enrollment, actor=instructor
            )
            outcomes[registration.pk] = "ok"
        except Exception as exc:
            outcomes[registration.pk] = type(exc).__name__
        finally:
            db_connection.close()

    threads = [
        threading.Thread(
            target=worker,
            args=(reg,),
        )
        for reg in regs
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads)

    assert sorted(outcomes.values()) == ["ConflictError", "ok"]
    approved = StudentRegistration.objects.filter(status="approved", enrollment=enrollment)
    assert approved.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_approve_and_reject_on_same_registration(
    course: Course, connection: LmsConnection, instructor: User
) -> None:
    """Approve vs reject race on one registration: row lock serializes
    them; exactly one transition wins and the loser conflicts."""
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-race2", name="Race Two"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    registration = StudentRegistration.objects.create(
        email="race-single@example.com", name="R", password_hash=make_password("race-pw")
    )
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def approver() -> None:
        try:
            barrier.wait(timeout=10)
            registration_services.approve_registration(
                registration=registration, enrollment=enrollment, actor=instructor
            )
            outcomes["approve"] = "ok"
        except Exception as exc:
            outcomes["approve"] = type(exc).__name__
        finally:
            db_connection.close()

    def rejecter() -> None:
        try:
            barrier.wait(timeout=10)
            registration_services.reject_registration(registration=registration, actor=instructor)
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
    registration.refresh_from_db()
    assert registration.status in {"approved", "rejected"}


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
