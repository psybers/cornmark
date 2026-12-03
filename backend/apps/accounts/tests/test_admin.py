"""Admin access tests: account administration is superadmin-only.

PLAN.md: only the Django superadmin creates users through protected admin.
A staff user granted the standard user model permissions must not be able
to create accounts or change ``is_superuser``.
"""

import pytest
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.urls import reverse

from apps.accounts import services
from apps.accounts.models import (
    CourseJoinRequest,
    StudentRegistration,
    StudentRegistrationEvent,
    User,
)
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Enrollment, LmsConnection, Student


@pytest.fixture
def staff_with_all_user_permissions(db: None) -> User:
    user = User.objects.create_user(email="staff-admin@example.com", password="pw", is_staff=True)
    content_type = ContentType.objects.get(app_label="accounts", model="user")
    for codename in ("add_user", "change_user", "delete_user", "view_user"):
        user.user_permissions.add(
            Permission.objects.get(content_type=content_type, codename=codename)
        )
    return user


@pytest.fixture
def target_user(db: None) -> User:
    return User.objects.create_user(email="target@example.com", password="pw")


def _client_for(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


@pytest.mark.django_db
def test_staff_with_model_permissions_cannot_list_users(
    staff_with_all_user_permissions: User,
) -> None:
    response = _client_for(staff_with_all_user_permissions).get(
        reverse("admin:accounts_user_changelist")
    )
    assert response.status_code == 403


@pytest.mark.django_db
def test_staff_with_model_permissions_cannot_add_user(
    staff_with_all_user_permissions: User,
) -> None:
    client = _client_for(staff_with_all_user_permissions)
    add_url = reverse("admin:accounts_user_add")
    assert client.get(add_url).status_code == 403
    response = client.post(
        add_url,
        {
            "email": "newuser@example.com",
            "password1": "complex-pass-123",
            "password2": "complex-pass-123",
        },
    )
    assert response.status_code == 403
    assert not User.objects.filter(email="newuser@example.com").exists()


@pytest.mark.django_db
def test_staff_with_model_permissions_cannot_promote_or_edit(
    staff_with_all_user_permissions: User, target_user: User
) -> None:
    client = _client_for(staff_with_all_user_permissions)
    change_url = reverse("admin:accounts_user_change", args=[target_user.pk])
    assert client.get(change_url).status_code == 403
    response = client.post(
        change_url,
        {
            "email": target_user.email,
            "is_active": "on",
            "is_staff": "on",
            "is_superuser": "on",
        },
    )
    assert response.status_code == 403
    target_user.refresh_from_db()
    assert not target_user.is_superuser
    assert not target_user.is_staff


@pytest.mark.django_db
def test_superuser_can_access_user_admin(db: None) -> None:
    admin = User.objects.create_superuser(email="root@example.com", password="pw")
    client = _client_for(admin)
    assert client.get(reverse("admin:accounts_user_changelist")).status_code == 200
    assert client.get(reverse("admin:accounts_user_add")).status_code == 200


# --- Student registration admin (superadmin full edit) ---

REG_PASSWORD = "registration-pass-123"


@pytest.fixture
def admin_user(db: None) -> User:
    return User.objects.create_superuser(email="root@example.com", password="pw")


@pytest.fixture
def staff_user(db: None) -> User:
    return User.objects.create_user(email="staff@example.com", password="pw", is_staff=True)


@pytest.fixture
def connection(db: None, admin_user: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=admin_user,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://admin-test.fake.invalid",
    )


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Admin Test Course")


@pytest.fixture
def enrollment(db: None, course: Course, connection: LmsConnection) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-admin", name="Roster Student"
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def registration(db: None) -> StudentRegistration:
    return services.submit_registration(
        email="student-reg@example.com", name="Reg Student", password=REG_PASSWORD
    )


def _join_request(registration: StudentRegistration, course: Course) -> CourseJoinRequest:
    return CourseJoinRequest.objects.create(registration=registration, course=course)


def _change_url(registration: StudentRegistration) -> str:
    return reverse("admin:accounts_studentregistration_change", args=[registration.pk])


def _change_data(registration: StudentRegistration, **overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "email": registration.email,
        "name": registration.name,
        # Read-only inline events formset management fields.
        "events-TOTAL_FORMS": "0",
        "events-INITIAL_FORMS": "0",
        "events-MIN_NUM_FORMS": "0",
        "events-MAX_NUM_FORMS": "1000",
    }
    data.update(overrides)
    return data


def _jr_change_url(join_request: CourseJoinRequest) -> str:
    return reverse("admin:accounts_coursejoinrequest_change", args=[join_request.pk])


def _jr_change_data(join_request: CourseJoinRequest, **overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "status": join_request.status,
        "enrollment": join_request.enrollment_id or "",
        "auto_approved": "on" if join_request.auto_approved else "",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_staff_cannot_access_registration_admin(
    staff_user: User, registration: StudentRegistration
) -> None:
    client = _client_for(staff_user)
    assert client.get(reverse("admin:accounts_studentregistration_changelist")).status_code == 403
    assert client.get(_change_url(registration)).status_code == 403
    response = client.post(_change_url(registration), _change_data(registration, name="Hijack"))
    assert response.status_code == 403
    registration.refresh_from_db()
    assert registration.name == "Reg Student"


@pytest.mark.django_db
def test_superuser_can_edit_registration_fields(
    admin_user: User, registration: StudentRegistration
) -> None:
    client = _client_for(admin_user)
    assert client.get(reverse("admin:accounts_studentregistration_changelist")).status_code == 200
    response = client.post(
        _change_url(registration),
        _change_data(registration, name="Corrected Name", email="fixed@example.com"),
    )
    assert response.status_code == 302
    registration.refresh_from_db()
    assert registration.name == "Corrected Name"
    assert registration.email == "fixed@example.com"
    event = registration.events.get(action=StudentRegistrationEvent.Action.EDITED)
    assert event.actor == admin_user
    assert "email" in event.detail and "name" in event.detail


# --- Join request admin (superadmin lifecycle transitions) ---


@pytest.mark.django_db
def test_staff_cannot_access_join_request_admin(
    staff_user: User, registration: StudentRegistration, course: Course
) -> None:
    join_request = _join_request(registration, course)
    client = _client_for(staff_user)
    assert client.get(reverse("admin:accounts_coursejoinrequest_changelist")).status_code == 403
    assert client.get(_jr_change_url(join_request)).status_code == 403
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(
            join_request,
            status=CourseJoinRequest.Status.REJECTED,
        ),
    )
    assert response.status_code == 403
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.PENDING


@pytest.mark.django_db
def test_admin_approve_pending_creates_user_and_audits(
    admin_user: User,
    registration: StudentRegistration,
    course: Course,
    enrollment: Enrollment,
) -> None:
    join_request = _join_request(registration, course)
    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(
            join_request,
            status=CourseJoinRequest.Status.APPROVED,
            enrollment=str(enrollment.pk),
        ),
    )
    assert response.status_code == 302
    join_request.refresh_from_db()
    registration.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    assert join_request.enrollment == enrollment
    assert join_request.decided_by == admin_user
    assert join_request.decided_at is not None
    assert registration.status == StudentRegistration.Status.APPROVED
    assert registration.user is not None
    # The account uses the password the registrant submitted.
    assert check_password(REG_PASSWORD, registration.user.password)
    assert registration.user.first_name == "Reg Student"
    event = registration.events.get(action=StudentRegistrationEvent.Action.APPROVED)
    assert event.actor == admin_user
    assert event.join_request_id == join_request.pk


@pytest.mark.django_db
def test_admin_approve_requires_enrollment(
    admin_user: User,
    registration: StudentRegistration,
    course: Course,
    connection: LmsConnection,
) -> None:
    # LMS-linked courses still require an explicit roster pick; only
    # disconnected courses (no lms_connection) may approve without one.
    course.lms_connection = connection
    course.save(update_fields=["lms_connection"])
    join_request = _join_request(registration, course)
    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(join_request, status=CourseJoinRequest.Status.APPROVED),
    )
    assert response.status_code == 200  # form error re-render
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert join_request.enrollment_id is None


@pytest.mark.django_db
def test_admin_approve_disconnected_course_creates_native_enrollment(
    admin_user: User, registration: StudentRegistration, course: Course
) -> None:
    """The ``course`` fixture has no LMS connection, so a blank enrollment
    approves against a CornMark-native enrollment (ADR 0109)."""
    join_request = _join_request(registration, course)
    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(
            join_request,
            status=CourseJoinRequest.Status.APPROVED,
            enrollment="",
        ),
    )
    assert response.status_code == 302
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    enrollment = join_request.enrollment
    assert enrollment is not None
    assert enrollment.course_id == course.pk
    assert enrollment.student.connection_id is None


@pytest.mark.django_db
def test_admin_reject_pending(
    admin_user: User, registration: StudentRegistration, course: Course
) -> None:
    join_request = _join_request(registration, course)
    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(join_request, status=CourseJoinRequest.Status.REJECTED),
    )
    assert response.status_code == 302
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.REJECTED
    assert registration.events.filter(
        action=StudentRegistrationEvent.Action.REJECTED,
        actor=admin_user,
        join_request=join_request,
    ).exists()


@pytest.mark.django_db
def test_admin_revoke_approved_deactivates_user(
    admin_user: User,
    registration: StudentRegistration,
    course: Course,
    enrollment: Enrollment,
) -> None:
    join_request = _join_request(registration, course)
    services.approve_join_request(
        join_request=join_request, enrollment=enrollment, actor=admin_user
    )
    join_request.refresh_from_db()
    registration.refresh_from_db()
    user = registration.user
    assert user is not None and user.is_active

    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(join_request, status=CourseJoinRequest.Status.REVOKED),
    )
    assert response.status_code == 302
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.REVOKED
    user.refresh_from_db()
    assert not user.is_active


@pytest.mark.django_db
def test_admin_cannot_reopen_approved_join_request(
    admin_user: User,
    registration: StudentRegistration,
    course: Course,
    enrollment: Enrollment,
) -> None:
    join_request = _join_request(registration, course)
    services.approve_join_request(
        join_request=join_request, enrollment=enrollment, actor=admin_user
    )
    join_request.refresh_from_db()
    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(join_request, status=CourseJoinRequest.Status.PENDING),
    )
    assert response.status_code == 200  # form error re-render
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.APPROVED


@pytest.mark.django_db
def test_admin_reopen_rejected_join_request(
    admin_user: User, registration: StudentRegistration, course: Course
) -> None:
    join_request = _join_request(registration, course)
    services.reject_join_request(join_request=join_request, actor=admin_user)
    join_request.refresh_from_db()
    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(join_request, status=CourseJoinRequest.Status.PENDING),
    )
    assert response.status_code == 302
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert join_request.decided_at is None
    assert registration.events.filter(
        action=StudentRegistrationEvent.Action.EDITED,
        actor=admin_user,
        join_request=join_request,
    ).exists()


@pytest.mark.django_db
def test_admin_cancel_pending_uses_service_path(
    admin_user: User, registration: StudentRegistration, course: Course
) -> None:
    join_request = _join_request(registration, course)
    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(join_request, status=CourseJoinRequest.Status.CANCELLED),
    )
    assert response.status_code == 302
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.CANCELLED
    assert join_request.decided_by == admin_user
    assert join_request.decided_at is not None
    assert registration.events.filter(
        action=StudentRegistrationEvent.Action.CANCELLED,
        actor=admin_user,
        join_request=join_request,
    ).exists()


@pytest.mark.django_db
def test_admin_cannot_cancel_approved_join_request(
    admin_user: User,
    registration: StudentRegistration,
    course: Course,
    enrollment: Enrollment,
) -> None:
    """Approved links must be revoked — cancelling would bypass the
    user-deactivation and claim-status sync that revoke performs."""
    join_request = _join_request(registration, course)
    services.approve_join_request(
        join_request=join_request, enrollment=enrollment, actor=admin_user
    )
    join_request.refresh_from_db()
    client = _client_for(admin_user)
    response = client.post(
        _jr_change_url(join_request),
        _jr_change_data(join_request, status=CourseJoinRequest.Status.CANCELLED),
    )
    assert response.status_code == 200  # form error re-render
    join_request.refresh_from_db()
    assert join_request.status == CourseJoinRequest.Status.APPROVED


# --- User admin course-role filter ---


def _changelist_emails(client: Client, query: str = "") -> set[str]:
    response = client.get(reverse("admin:accounts_user_changelist") + query)
    assert response.status_code == 200
    return {user.email for user in response.context["cl"].result_list}


def _course_member(course: Course, email: str, role: str) -> User:
    user = User.objects.create_user(email=email, password="pw")
    CourseMember.objects.create(course=course, user=user, role=role)
    return user


@pytest.mark.django_db
def test_user_admin_filter_instructor(admin_user: User, db: None) -> None:
    course = Course.objects.create(name="Role Filter Course")
    instructor = _course_member(course, "instructor@example.com", CourseMember.Role.INSTRUCTOR)
    _course_member(course, "ta@example.com", CourseMember.Role.TA)
    User.objects.create_user(email="plain@example.com", password="pw")
    client = _client_for(admin_user)
    emails = _changelist_emails(client, "?course_role=instructor")
    assert instructor.email in emails
    assert "ta@example.com" not in emails
    assert "plain@example.com" not in emails


@pytest.mark.django_db
def test_user_admin_filter_ta(admin_user: User, db: None) -> None:
    course = Course.objects.create(name="Role Filter Course")
    _course_member(course, "instructor@example.com", CourseMember.Role.INSTRUCTOR)
    ta = _course_member(course, "ta@example.com", CourseMember.Role.TA)
    client = _client_for(admin_user)
    emails = _changelist_emails(client, "?course_role=ta")
    assert ta.email in emails
    assert "instructor@example.com" not in emails


@pytest.mark.django_db
def test_user_admin_filter_student(
    admin_user: User,
    enrollment: Enrollment,
    db: None,
) -> None:
    student_user = User.objects.create_user(email="student@example.com", password="pw")
    approved_learner_link(user=student_user, enrollment=enrollment)
    _course_member(
        Course.objects.create(name="Role Filter Course"),
        "instructor@example.com",
        CourseMember.Role.INSTRUCTOR,
    )
    client = _client_for(admin_user)
    emails = _changelist_emails(client, "?course_role=student")
    assert student_user.email in emails
    assert "instructor@example.com" not in emails


@pytest.mark.django_db
def test_admin_password_change_syncs_open_registration_hash(
    admin_user: User, target_user: User
) -> None:
    """The admin reset path must keep the claim hash in sync — otherwise
    the stale hash keeps validating the pre-reset password on join reuse."""
    registration = StudentRegistration.objects.create(
        email=target_user.email,
        name="Target",
        password_hash=make_password("submitted-pass"),
        status=StudentRegistration.Status.APPROVED,
        user=target_user,
    )
    client = _client_for(admin_user)
    response = client.post(
        reverse("admin:auth_user_password_change", args=[target_user.pk]),
        {
            "password1": "reset-by-admin-123",
            "password2": "reset-by-admin-123",
            "usable_password": "true",
        },
    )
    assert response.status_code == 302
    target_user.refresh_from_db()
    assert check_password("reset-by-admin-123", target_user.password)
    registration.refresh_from_db()
    assert check_password("reset-by-admin-123", registration.password_hash)
    assert registration.events.filter(
        action=StudentRegistrationEvent.Action.EDITED, detail="password changed"
    ).exists()
