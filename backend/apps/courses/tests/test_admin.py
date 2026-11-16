"""Admin tests: membership edits cannot bypass domain invariants.

PLAN.md: administrative tools must not bypass domain invariants. The
CourseMember admin is read-only so the final-instructor guard in
``apps.courses.services`` cannot be sidestepped through Django admin.
"""

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Biology 101")


@pytest.fixture
def member(db: None, course: Course) -> CourseMember:
    user = User.objects.create_user(email="instructor@example.com", password="pw")
    return CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.INSTRUCTOR)


def _admin_client() -> Client:
    admin = User.objects.create_superuser(email="root@example.com", password="pw")
    client = Client()
    client.force_login(admin)
    return client


@pytest.mark.django_db
def test_admin_can_view_memberships(course: Course, member: CourseMember) -> None:
    client = _admin_client()
    assert client.get(reverse("admin:courses_coursemember_changelist")).status_code == 200


@pytest.mark.django_db
def test_admin_cannot_add_member(course: Course) -> None:
    client = _admin_client()
    add_url = reverse("admin:courses_coursemember_add")
    assert client.get(add_url).status_code == 403
    user = User.objects.create_user(email="new@example.com", password="pw")
    response = client.post(
        add_url,
        {"course": course.pk, "user": user.pk, "role": CourseMember.Role.INSTRUCTOR},
    )
    assert response.status_code == 403
    assert not CourseMember.objects.filter(course=course, user=user).exists()


@pytest.mark.django_db
def test_admin_cannot_demote_final_instructor(course: Course, member: CourseMember) -> None:
    client = _admin_client()
    change_url = reverse("admin:courses_coursemember_change", args=[member.pk])
    # View permission still allows a read-only detail page...
    assert client.get(change_url).status_code == 200
    # ...but submitting changes is denied.
    response = client.post(
        change_url,
        {
            "course": course.pk,
            "user": member.user_id,
            "role": CourseMember.Role.TA,
        },
    )
    assert response.status_code == 403
    member.refresh_from_db()
    assert member.role == CourseMember.Role.INSTRUCTOR


@pytest.mark.django_db
def test_admin_cannot_delete_member(course: Course, member: CourseMember) -> None:
    client = _admin_client()
    delete_url = reverse("admin:courses_coursemember_delete", args=[member.pk])
    response = client.post(delete_url, {"post": "yes"})
    assert response.status_code == 403
    assert CourseMember.objects.filter(pk=member.pk).exists()
