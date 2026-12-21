"""Course-member authorization sweep across the staff exam API.

Every route in ``apps/exams/api_urls.py`` is hidden from non-members
(404). Scan ingestion, packet matching, OCR, and private packet evidence
and duplication target access are shared with course TAs (ADRs 0129
and 0135); template/structure management and post-grading identity
correction remain instructor-only. Auth runs before object resolution, so arbitrary numeric IDs
are sufficient; the sweep pins the status for the whole surface so a new route
cannot silently skip the role check.
"""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, LmsConnection

BASE = "/api/v1/courses/{course}/assignments/{assignment}"

# (method, path-suffix) for every route in apps/exams/api_urls.py.
# IDs are placeholders — authorization is checked before lookup.
ROUTES = [
    ("post", "exam-duplicate/"),
    ("get", "exam-template/"),
    ("post", "exam-template/"),
    ("delete", "exam-template/"),
    ("get", "exam-template/versions/"),
    ("post", "exam-template/versions/"),
    ("patch", "exam-template/versions/1/"),
    ("put", "exam-template/versions/1/questions/"),
    ("put", "exam-template/revisions/1/"),
    ("get", "exam-template/revisions/1/pages/0/render/"),
    ("post", "exam-template/revisions/1/preview-crops/"),
    ("get", "exam-batches/"),
    ("post", "exam-batches/"),
    ("get", "exam-batches/1/"),
    ("delete", "exam-batches/1/"),
    ("post", "exam-batches/version-suggest/"),
    ("put", "exam-batches/1/version/"),
    ("put", "exam-batches/1/page-order/"),
    ("get", "exam-batches/1/pages/0/render/"),
    ("put", "exam-packets/1/page-order/"),
    ("get", "exam-packets/"),
    ("post", "exam-match-bulk/"),
    ("get", "exam-verification/"),
    ("post", "exam-ocr/"),
    ("post", "exam-packets/1/confirm/"),
    ("post", "exam-packets/1/unconfirm/"),
    ("get", "exam-packets/1/identity-correction/"),
    ("post", "exam-packets/1/identity-correction/"),
    ("get", "exam-packets/1/file/"),
    ("get", "exam-packets/1/crops/"),
    ("get", "exam-packets/1/match-suggestion/"),
    ("get", "exam-packets/1/pages/0/render/"),
]

# Routes whose object read/write workflow is now shared with TAs. The
# complement stays instructor-only even when it shares a URL or helper
# with a shared route (for example GET vs POST exam-template versions).
TA_SHARED_ROUTES = {
    ("post", "exam-duplicate/"),
    ("get", "exam-template/"),
    ("post", "exam-template/"),
    ("delete", "exam-template/"),
    ("get", "exam-template/versions/"),
    ("get", "exam-batches/"),
    ("post", "exam-batches/"),
    ("get", "exam-batches/1/"),
    ("delete", "exam-batches/1/"),
    ("post", "exam-batches/version-suggest/"),
    ("put", "exam-batches/1/version/"),
    ("put", "exam-batches/1/page-order/"),
    ("get", "exam-batches/1/pages/0/render/"),
    ("put", "exam-packets/1/page-order/"),
    ("get", "exam-packets/"),
    ("post", "exam-match-bulk/"),
    ("get", "exam-verification/"),
    ("post", "exam-ocr/"),
    ("post", "exam-packets/1/confirm/"),
    ("post", "exam-packets/1/unconfirm/"),
    ("get", "exam-packets/1/file/"),
    ("get", "exam-packets/1/crops/"),
    ("get", "exam-packets/1/match-suggestion/"),
    ("get", "exam-packets/1/pages/0/render/"),
}
INSTRUCTOR_ONLY_ROUTES = [route for route in ROUTES if route not in TA_SHARED_ROUTES]
assert len(INSTRUCTOR_ONLY_ROUTES) + len(TA_SHARED_ROUTES) == len(ROUTES)

_WRITE_METHODS = {"post", "put", "patch"}


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def connection(db: None, owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="c1",
        last_roster_sync_at=timezone.now(),
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-a1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


def _request(client: Client, method: str, url: str) -> Any:
    handler = getattr(client, method)
    if method in _WRITE_METHODS:
        return handler(url, data={}, content_type="application/json")
    return handler(url)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "method,path", INSTRUCTOR_ONLY_ROUTES, ids=[f"{m} {p}" for m, p in INSTRUCTOR_ONLY_ROUTES]
)
def test_ta_gets_403_on_instructor_only_exam_routes(
    client: Client,
    ta: User,
    course: Course,
    assignment: Assignment,
    method: str,
    path: str,
) -> None:
    """Template/structure management and post-grading identity correction
    remain instructor-only."""
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    client.force_login(ta)
    url = f"{BASE.format(course=course.pk, assignment=assignment.pk)}/{path}"
    assert _request(client, method, url).status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize(
    "method,path", sorted(TA_SHARED_ROUTES), ids=[f"{m} {p}" for m, p in sorted(TA_SHARED_ROUTES)]
)
def test_ta_is_not_role_rejected_on_shared_exam_routes(
    client: Client,
    ta: User,
    course: Course,
    assignment: Assignment,
    method: str,
    path: str,
) -> None:
    """Shared scan/matching routes must pass role authorization for TAs.

    Placeholder object IDs mean most routes then fail object lookup or
    input validation; endpoint tests prove representative 200/201 TA
    workflows. This sweep specifically prevents the old blanket 403
    from returning.
    """
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    client.force_login(ta)
    url = f"{BASE.format(course=course.pk, assignment=assignment.pk)}/{path}"
    assert _request(client, method, url).status_code != 403


@pytest.mark.django_db
@pytest.mark.parametrize("method,path", ROUTES, ids=[f"{m} {p}" for m, p in ROUTES])
def test_non_member_gets_404_on_every_exam_route(
    client: Client,
    outsider: User,
    course: Course,
    assignment: Assignment,
    method: str,
    path: str,
) -> None:
    """Non-members must not learn whether exam resources exist — 404,
    never 403, across the same surface."""
    client.force_login(outsider)
    url = f"{BASE.format(course=course.pk, assignment=assignment.pk)}/{path}"
    assert _request(client, method, url).status_code == 404
