"""Admin access tests: account administration is superadmin-only.

PLAN.md: only the Django superadmin creates users through protected admin.
A staff user granted the standard user model permissions must not be able
to create accounts or change ``is_superuser``.
"""

import pytest
from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.urls import reverse

from apps.accounts import services
from apps.accounts.models import StudentRegistration, StudentRegistrationEvent, User
from apps.courses.models import Course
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
NEW_PASSWORD = "admin-reset-pass-456"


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
def enrollment(db: None, connection: LmsConnection) -> Enrollment:
    course = Course.objects.create(name="Admin Test Course")
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-admin", name="Roster Student"
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def registration(db: None) -> StudentRegistration:
    return services.submit_registration(
        email="student-reg@example.com", name="Reg Student", password=REG_PASSWORD
    )


def _change_url(registration: StudentRegistration) -> str:
    return reverse("admin:accounts_studentregistration_change", args=[registration.pk])


def _change_data(registration: StudentRegistration, **overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "email": registration.email,
        "name": registration.name,
        "status": registration.status,
        "enrollment": registration.enrollment_id or "",
        # Read-only inline events formset management fields.
        "events-TOTAL_FORMS": "0",
        "events-INITIAL_FORMS": "0",
        "events-MIN_NUM_FORMS": "0",
        "events-MAX_NUM_FORMS": "1000",
    }
    data.update(overrides)
    return data


def _approved_registration(
    registration: StudentRegistration, enrollment: Enrollment, admin_user: User
) -> StudentRegistration:
    return services.approve_registration(
        registration=registration, enrollment=enrollment, actor=admin_user
    )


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


@pytest.mark.django_db
def test_admin_approve_pending_creates_user_and_audits(
    admin_user: User,
    registration: StudentRegistration,
    enrollment: Enrollment,
) -> None:
    client = _client_for(admin_user)
    response = client.post(
        _change_url(registration),
        _change_data(
            registration,
            status=StudentRegistration.Status.APPROVED,
            enrollment=str(enrollment.pk),
        ),
    )
    assert response.status_code == 302
    registration.refresh_from_db()
    assert registration.status == StudentRegistration.Status.APPROVED
    assert registration.enrollment == enrollment
    assert registration.decided_by == admin_user
    assert registration.decided_at is not None
    assert registration.user is not None
    # The account uses the password the registrant submitted.
    assert check_password(REG_PASSWORD, registration.user.password)
    assert registration.user.first_name == "Reg Student"
    event = registration.events.get(action=StudentRegistrationEvent.Action.APPROVED)
    assert event.actor == admin_user


@pytest.mark.django_db
def test_admin_approve_requires_enrollment(
    admin_user: User, registration: StudentRegistration
) -> None:
    client = _client_for(admin_user)
    response = client.post(
        _change_url(registration),
        _change_data(registration, status=StudentRegistration.Status.APPROVED),
    )
    assert response.status_code == 200  # form error re-render
    registration.refresh_from_db()
    assert registration.status == StudentRegistration.Status.PENDING
    assert registration.user_id is None


@pytest.mark.django_db
def test_admin_reject_pending(admin_user: User, registration: StudentRegistration) -> None:
    client = _client_for(admin_user)
    response = client.post(
        _change_url(registration),
        _change_data(registration, status=StudentRegistration.Status.REJECTED),
    )
    assert response.status_code == 302
    registration.refresh_from_db()
    assert registration.status == StudentRegistration.Status.REJECTED
    assert registration.events.filter(
        action=StudentRegistrationEvent.Action.REJECTED, actor=admin_user
    ).exists()


@pytest.mark.django_db
def test_admin_revoke_approved_deactivates_user(
    admin_user: User,
    registration: StudentRegistration,
    enrollment: Enrollment,
) -> None:
    _approved_registration(registration, enrollment, admin_user)
    registration.refresh_from_db()
    user = registration.user
    assert user is not None and user.is_active

    client = _client_for(admin_user)
    response = client.post(
        _change_url(registration),
        _change_data(registration, status=StudentRegistration.Status.REVOKED),
    )
    assert response.status_code == 302
    registration.refresh_from_db()
    assert registration.status == StudentRegistration.Status.REVOKED
    user.refresh_from_db()
    assert not user.is_active


@pytest.mark.django_db
def test_admin_cannot_reopen_approved_registration(
    admin_user: User,
    registration: StudentRegistration,
    enrollment: Enrollment,
) -> None:
    _approved_registration(registration, enrollment, admin_user)
    registration.refresh_from_db()
    client = _client_for(admin_user)
    response = client.post(
        _change_url(registration),
        _change_data(registration, status=StudentRegistration.Status.PENDING),
    )
    assert response.status_code == 200  # form error re-render
    registration.refresh_from_db()
    assert registration.status == StudentRegistration.Status.APPROVED


@pytest.mark.django_db
def test_admin_reopen_rejected_registration(
    admin_user: User, registration: StudentRegistration
) -> None:
    services.reject_registration(registration=registration, actor=admin_user)
    registration.refresh_from_db()
    client = _client_for(admin_user)
    response = client.post(
        _change_url(registration),
        _change_data(registration, status=StudentRegistration.Status.PENDING),
    )
    assert response.status_code == 302
    registration.refresh_from_db()
    assert registration.status == StudentRegistration.Status.PENDING
    assert registration.decided_at is None
    assert registration.events.filter(
        action=StudentRegistrationEvent.Action.EDITED, actor=admin_user
    ).exists()


@pytest.mark.django_db
def test_set_password_action_updates_pending_hash(
    admin_user: User, registration: StudentRegistration
) -> None:
    client = _client_for(admin_user)
    changelist = reverse("admin:accounts_studentregistration_changelist")
    # First POST shows the intermediate form.
    response = client.post(
        changelist,
        {"action": "set_password", "_selected_action": [str(registration.pk)]},
    )
    assert response.status_code == 200
    assert b"Set password" in response.content
    # Apply with matching passwords.
    response = client.post(
        changelist,
        {
            "action": "set_password",
            "_selected_action": [str(registration.pk)],
            "apply": "1",
            "password1": NEW_PASSWORD,
            "password2": NEW_PASSWORD,
        },
    )
    assert response.status_code == 302
    registration.refresh_from_db()
    assert check_password(NEW_PASSWORD, registration.password_hash)
    assert registration.events.filter(
        action=StudentRegistrationEvent.Action.EDITED, detail="password set by admin"
    ).exists()


@pytest.mark.django_db
def test_set_password_action_updates_approved_user(
    admin_user: User,
    registration: StudentRegistration,
    enrollment: Enrollment,
) -> None:
    _approved_registration(registration, enrollment, admin_user)
    registration.refresh_from_db()
    user = registration.user
    assert user is not None
    client = _client_for(admin_user)
    changelist = reverse("admin:accounts_studentregistration_changelist")
    response = client.post(
        changelist,
        {
            "action": "set_password",
            "_selected_action": [str(registration.pk)],
            "apply": "1",
            "password1": NEW_PASSWORD,
            "password2": NEW_PASSWORD,
        },
    )
    assert response.status_code == 302
    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)


@pytest.mark.django_db
def test_set_password_action_skips_rejected(
    admin_user: User, registration: StudentRegistration
) -> None:
    services.reject_registration(registration=registration, actor=admin_user)
    registration.refresh_from_db()
    old_hash = registration.password_hash
    client = _client_for(admin_user)
    changelist = reverse("admin:accounts_studentregistration_changelist")
    response = client.post(
        changelist,
        {
            "action": "set_password",
            "_selected_action": [str(registration.pk)],
            "apply": "1",
            "password1": NEW_PASSWORD,
            "password2": NEW_PASSWORD,
        },
    )
    assert response.status_code == 302
    registration.refresh_from_db()
    assert registration.password_hash == old_hash


@pytest.mark.django_db
def test_set_password_action_rejects_mismatch(
    admin_user: User, registration: StudentRegistration
) -> None:
    client = _client_for(admin_user)
    changelist = reverse("admin:accounts_studentregistration_changelist")
    old_hash = registration.password_hash
    response = client.post(
        changelist,
        {
            "action": "set_password",
            "_selected_action": [str(registration.pk)],
            "apply": "1",
            "password1": NEW_PASSWORD,
            "password2": "different-pass-789",
        },
    )
    assert response.status_code == 200  # form error re-render
    registration.refresh_from_db()
    assert registration.password_hash == old_hash
