"""Admin access tests: account administration is superadmin-only.

PLAN.md: only the Django superadmin creates users through protected admin.
A staff user granted the standard user model permissions must not be able
to create accounts or change ``is_superuser``.
"""

import pytest
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User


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
