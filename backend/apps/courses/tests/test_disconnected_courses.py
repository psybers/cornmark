"""Disconnected (no LMS/LTI) course tests (ADR 0109).

Covers course creation via ``POST /api/v1/courses/`` (non-learner
accounts only), CornMark-native ``cm-local`` assignments on disconnected
courses, and join-request approval without a roster enrollment — which
creates a ``Student``/``Enrollment`` pair with ``connection=None`` so
every enrollment-keyed surface works unchanged.
"""

import json
from typing import Any, cast

import pytest
from django.test import Client
from rest_framework import exceptions

from apps.accounts import services as registration_services
from apps.accounts.models import (
    CourseJoinRequest,
    StudentRegistration,
    User,
)
from apps.courses import services as course_services
from apps.courses.models import Course, CourseInvite, CourseMember
from apps.exams.services import require_roster_synced
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student

COURSES_URL = "/api/v1/courses/"
CSRF_URL = "/api/v1/auth/csrf/"
LOGIN_URL = "/api/v1/auth/login/"
PASSWORD = "a-perfectly-good-passphrase"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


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
    response = _send(client, "POST", LOGIN_URL, {"email": email, "password": password})
    assert response.status_code == 200


def _create_course(client: Client, **fields: Any) -> Any:
    return _send(client, "POST", COURSES_URL, fields)


# --- course creation -------------------------------------------------------


@pytest.mark.django_db
def test_create_course_requires_auth(csrf_client: Client) -> None:
    response = _create_course(csrf_client, name="Study Hall")
    assert response.status_code in (401, 403)


@pytest.mark.django_db
def test_create_course_makes_creator_instructor(csrf_client: Client, instructor: User) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _create_course(
        csrf_client,
        name="Study Hall",
        description="No LMS here",
        term="fall",
        year=2026,
    )
    assert response.status_code == 201, response.content
    body = _json(response)
    assert body["name"] == "Study Hall"
    assert body["description"] == "No LMS here"
    assert body["term"] == "fall"
    assert body["year"] == 2026
    assert body["role"] == CourseMember.Role.INSTRUCTOR
    assert body["has_lms"] is False
    assert body["lms_connection"] is None

    course = Course.objects.get(pk=int(body["id"]))
    assert course.lms_connection_id is None
    assert course.external_course_id is None
    member = CourseMember.objects.get(course=course, user=instructor)
    assert member.role == CourseMember.Role.INSTRUCTOR

    # The new course shows up in the member-scoped list.
    listing = csrf_client.get(COURSES_URL)
    assert listing.status_code == 200
    assert [c["name"] for c in _json(listing)["results"]] == ["Study Hall"]


@pytest.mark.django_db
def test_create_course_requires_name(csrf_client: Client, instructor: User) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _create_course(csrf_client, description="no name")
    assert response.status_code == 400
    assert "name" in _json(response)["field_errors"]


@pytest.mark.django_db
def test_create_course_rejects_learner_accounts(csrf_client: Client, instructor: User) -> None:
    """A user backed by a student registration cannot create courses."""
    learner = User.objects.create_user(email="learner@example.com", password="pw")
    StudentRegistration.objects.create(
        email="learner@example.com",
        name="Learner",
        password_hash="x",
        user=learner,
    )
    _login(csrf_client, "learner@example.com")
    response = _create_course(csrf_client, name="Not Allowed")
    assert response.status_code == 403
    assert not Course.objects.filter(name="Not Allowed").exists()


@pytest.mark.django_db
def test_create_course_allows_plain_non_learner(csrf_client: Client, outsider: User) -> None:
    """Any non-learner account may create a course, not just staff."""
    _login(csrf_client, "outsider@example.com")
    response = _create_course(csrf_client, name="Homeroom")
    assert response.status_code == 201, response.content


# --- unlinked assignments ---------------------------------------------------


@pytest.mark.django_db
def test_local_assignment_on_disconnected_course(csrf_client: Client, instructor: User) -> None:
    course = Course.objects.create(name="Study Hall")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        f"{COURSES_URL}{course.pk}/assignments/local/",
        {"name": "Quiz 1", "points_possible": "25"},
    )
    assert response.status_code == 201, response.content
    body = _json(response)
    assert body["lms_linked"] is False
    assert body["external_assignment_id"].startswith("cm-local-")
    assignment = Assignment.objects.get(pk=int(body["id"]))
    assert assignment.course_id == course.pk


@pytest.mark.django_db
def test_local_assignment_still_rejected_on_lms_course(
    csrf_client: Client, instructor: User
) -> None:
    """A course designated to a credentialed connection must link a real
    provider assignment — unlinked rows stay an LTI/disconnected feature."""
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://lms.example.com",
    )
    course = Course.objects.create(name="Linked", lms_connection=connection)
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        f"{COURSES_URL}{course.pk}/assignments/local/",
        {"name": "Quiz 1", "points_possible": "25"},
    )
    assert response.status_code == 400
    assert not Assignment.objects.filter(course=course).exists()


# --- native join approval ---------------------------------------------------


def _pending_join(
    course: Course,
    email: str = "student@example.com",
    name: str = "Claimed Name",
    student_id: str = "S001",
) -> tuple[StudentRegistration, CourseJoinRequest]:
    """Create a registration + pending join request directly via services."""
    registration = registration_services.submit_registration(
        email=email, name=name, password=PASSWORD
    )
    invite, _token = CourseInvite.create_for_course(
        course=course, approval_mode=CourseInvite.ApprovalMode.MANUAL
    )
    join_request = registration_services.request_join(
        registration=registration, course=course, invite=invite, student_id=student_id
    )
    assert join_request.status == CourseJoinRequest.Status.PENDING
    return registration, join_request


@pytest.mark.django_db
def test_approve_without_enrollment_creates_native_enrollment(
    csrf_client: Client, instructor: User
) -> None:
    course = Course.objects.create(name="Study Hall")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    _registration, join_request = _pending_join(course)

    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        f"{COURSES_URL}{course.pk}/registrations/{join_request.pk}/approve/",
        {},
    )
    assert response.status_code == 200, response.content
    body = _json(response)
    assert body["status"] == "approved"
    assert body["enrollment"]["student_name"] == "Claimed Name"

    join_request.refresh_from_db()
    enrollment = join_request.enrollment
    assert enrollment is not None
    assert enrollment.course_id == course.pk
    assert enrollment.state == Enrollment.State.ACTIVE
    student = enrollment.student
    assert student.connection_id is None
    assert student.provider_user_id == f"native-{join_request.registration.user_id}"
    assert student.login_id == "student@example.com"
    # ADR 0110: the claimed student ID becomes the native student's
    # sis_user_id so exam packet matching gets institutional-ID evidence.
    assert student.sis_user_id == "S001"

    # The learner login was created and can see the course enrollment.
    user = join_request.registration.user
    assert user is not None
    client = Client(enforce_csrf_checks=True)
    _login(client, "student@example.com", PASSWORD)
    learner = client.get("/api/v1/learner/enrollments/")
    assert learner.status_code == 200
    assert [e["student_name"] for e in _json(learner)["results"]] == ["Claimed Name"]


@pytest.mark.django_db
def test_manual_enrollment_can_be_explicitly_linked_and_survives_revoke(
    csrf_client: Client, instructor: User
) -> None:
    """A staff-entered manual row is a valid explicit join target (ADR 0130).

    Unlike join-created native rows, the manual roster row exists independently
    of the join decision, so revoking that join must not deactivate it.
    """
    course = Course.objects.create(name="Study Hall")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    manual = course_services.add_manual_student_enrollment(
        course=course,
        name="Alex Doe",
        email="alex@example.com",
        sis_user_id="00000001",
    )
    _registration, join_request = _pending_join(course)

    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        f"{COURSES_URL}{course.pk}/registrations/{join_request.pk}/approve/",
        {"enrollment_id": manual.pk},
    )
    assert response.status_code == 200, response.content
    join_request.refresh_from_db()
    assert join_request.enrollment_id == manual.pk
    manual.refresh_from_db()
    manual.student.refresh_from_db()
    assert manual.student.manually_added is True
    assert manual.student.name == "Alex Doe"
    assert manual.student.login_id == "alex@example.com"
    assert manual.student.sis_user_id == "00000001"

    registration_services.revoke_join_request(join_request=join_request, actor=instructor)
    manual.refresh_from_db()
    assert manual.state == Enrollment.State.ACTIVE


@pytest.mark.django_db
def test_native_enrollment_reused_across_disconnected_courses(
    csrf_client: Client, instructor: User
) -> None:
    """One native Student per login user, shared like provider students."""
    course_a = Course.objects.create(name="Course A")
    course_b = Course.objects.create(name="Course B")
    for c in (course_a, course_b):
        CourseMember.objects.create(course=c, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    _registration, join_a = _pending_join(course_a)
    _registration2, join_b = _pending_join(course_b)
    # Same email → same open registration is reused, so force a second
    # registration row the way re-registration after decisions does.
    assert _registration.pk == _registration2.pk

    _login(csrf_client, "instructor@example.com")
    for course, join_request in ((course_a, join_a), (course_b, join_b)):
        response = _send(
            csrf_client,
            "POST",
            f"{COURSES_URL}{course.pk}/registrations/{join_request.pk}/approve/",
            {},
        )
        assert response.status_code == 200, response.content

    enrollments = Enrollment.objects.filter(student__connection__isnull=True)
    assert enrollments.count() == 2
    assert len({e.student_id for e in enrollments}) == 1
    assert len({e.student.provider_user_id for e in enrollments}) == 1


@pytest.mark.django_db
def test_native_student_id_latest_nonempty_claim_wins(
    csrf_client: Client, instructor: User
) -> None:
    """The shared native Student's ``sis_user_id`` refreshes on each
    approved join's non-empty claim; an empty claim never wipes it
    (ADR 0110)."""
    course_a = Course.objects.create(name="Course A")
    course_b = Course.objects.create(name="Course B")
    for c in (course_a, course_b):
        CourseMember.objects.create(course=c, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    _registration, join_a = _pending_join(course_a, student_id="S111")
    # The same learner joins a second course: the open registration is
    # reused, so request a second join directly on it.
    registration = join_a.registration
    invite_b, _token = CourseInvite.create_for_course(
        course=course_b, approval_mode=CourseInvite.ApprovalMode.MANUAL
    )
    join_b = registration_services.request_join(
        registration=registration, course=course_b, invite=invite_b, student_id="S222"
    )

    _login(csrf_client, "instructor@example.com")
    for course, join_request in ((course_a, join_a), (course_b, join_b)):
        response = _send(
            csrf_client,
            "POST",
            f"{COURSES_URL}{course.pk}/registrations/{join_request.pk}/approve/",
            {},
        )
        assert response.status_code == 200, response.content

    students = Student.objects.filter(connection__isnull=True)
    assert students.count() == 1
    assert students.get().sis_user_id == "S222"


@pytest.mark.django_db
def test_approve_without_enrollment_rejected_for_lms_course(
    csrf_client: Client, instructor: User
) -> None:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://lms.example.com",
    )
    course = Course.objects.create(name="Linked", lms_connection=connection)
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    _registration, join_request = _pending_join(course)

    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        f"{COURSES_URL}{course.pk}/registrations/{join_request.pk}/approve/",
        {},
    )
    assert response.status_code == 400
    assert "enrollment_id" in _json(response)["field_errors"]
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert not Enrollment.objects.filter(course=course).exists()


@pytest.mark.django_db
def test_native_students_outside_connection_scoped_sync(
    csrf_client: Client, instructor: User
) -> None:
    """Roster sync reconciliation filters on ``student__connection``,
    so a native enrollment is never marked inactive by an LMS sync even
    if the course later gains a connection."""
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://lms.example.com",
    )
    course = Course.objects.create(name="Study Hall")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    _registration, join_request = _pending_join(course)
    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        f"{COURSES_URL}{course.pk}/registrations/{join_request.pk}/approve/",
        {},
    )
    enrollment = Enrollment.objects.get(course=course)

    # The exact queryset roster sync reconciles is connection-scoped.
    reconcilable = Enrollment.objects.filter(
        course=course,
        state=Enrollment.State.ACTIVE,
        student__connection=connection,
    )
    assert enrollment not in reconcilable
    assert Student.objects.filter(connection=connection).count() == 0
    assert Student.objects.filter(connection__isnull=True).count() == 1


# --- exam roster gate --------------------------------------------------------


@pytest.mark.django_db
def test_exam_roster_gate_allows_disconnected_course(instructor: User) -> None:
    """Uploaded-exam setup requires a synced roster only for LMS-linked
    courses; a disconnected course's roster comes from join approvals."""
    disconnected = Course.objects.create(name="Study Hall")
    require_roster_synced(disconnected)  # must not raise

    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://lms.example.com",
    )
    linked = Course.objects.create(name="Linked", lms_connection=connection)
    with pytest.raises(exceptions.ValidationError):
        require_roster_synced(linked)

    # If the disconnected course is later LTI-linked, the gate re-engages
    # until the first roster sync completes.
    disconnected.lms_connection = connection
    disconnected.save(update_fields=["lms_connection"])
    with pytest.raises(exceptions.ValidationError):
        require_roster_synced(disconnected)


# --- revoke + auto-approve interplay -----------------------------------------


@pytest.mark.django_db
def test_revoke_deactivates_native_enrollment(csrf_client: Client, instructor: User) -> None:
    """A native enrollment exists only because an approved join created
    it, so revoking that join deactivates the roster row — there is no
    provider roster to keep it active (unlike LMS courses)."""
    course = Course.objects.create(name="Study Hall")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    registration, join_request = _pending_join(course)

    _login(csrf_client, "instructor@example.com")
    _send(
        csrf_client,
        "POST",
        f"{COURSES_URL}{course.pk}/registrations/{join_request.pk}/approve/",
        {},
    )
    join_request.refresh_from_db()
    enrollment = join_request.enrollment
    assert enrollment is not None
    assert enrollment.state == Enrollment.State.ACTIVE

    registration_services.revoke_join_request(join_request=join_request, actor=instructor)
    enrollment.refresh_from_db()
    assert enrollment.state == Enrollment.State.INACTIVE

    # Re-approval reactivates the same enrollment row.
    registration_services.request_join(
        registration=registration,
        course=course,
        invite=CourseInvite.objects.get(course=course),
        student_id="S001",
    )
    new_request = CourseJoinRequest.objects.get(
        registration=registration, course=course, status=CourseJoinRequest.Status.PENDING
    )
    registration_services.approve_join_request(
        join_request=new_request, enrollment=None, actor=instructor
    )
    enrollment.refresh_from_db()
    assert enrollment.state == Enrollment.State.ACTIVE


@pytest.mark.django_db
def test_auto_approve_never_matches_native_enrollments(instructor: User) -> None:
    """Native ``login_id`` is the self-asserted registration email, so it
    is not valid auto-approve evidence — only provider-roster-backed
    enrollments may auto-match (ADR 0038/0045 + ADR 0109)."""
    course = Course.objects.create(name="Study Hall")
    student = Student.objects.create(
        connection=None,
        provider_user_id="native-999",
        name="Claimed Name",
        login_id="match@example.com",
    )
    Enrollment.objects.create(course=course, student=student)
    CourseInvite.objects.create(
        course=course,
        token_hash=CourseInvite.hash_token("tok"),
        token_encrypted="x",
        approval_mode=CourseInvite.ApprovalMode.AUTO,
    )
    registration = registration_services.submit_registration(
        email="match@example.com", name="Claimed Name", password=PASSWORD
    )
    invite = CourseInvite.objects.get(course=course)
    join_request = registration_services.request_join(
        registration=registration, course=course, invite=invite, student_id="S999"
    )
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert join_request.enrollment_id is None
