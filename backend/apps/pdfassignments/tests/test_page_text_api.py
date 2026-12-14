"""Learner page-text endpoint tests for PDF assignments (LA-01/LA-09).

Extraction runs eagerly under pytest (CELERY_TASK_ALWAYS_EAGER), so the
first endpoint hit exercises the real lazy-dispatch → extraction →
stored-transcript pipeline end to end.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.pdfassignments import services

LONG_LINE = "The quick brown fox jumps over the lazy dog again and again."
UPLOAD_PDF = build_pdf([PdfPage("Problem set answers", lines=(LONG_LINE,))])

BASE = "/api/v1/learner/courses/{course}/assignments"


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://pt.fake.invalid",
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pt1",
        name="Problem set",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> Any:
    return services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=assignment)
    )


def _learner(course: Course, connection: LmsConnection, tag: str) -> tuple[User, Enrollment]:
    student = Student.objects.create(
        connection=connection, provider_user_id=f"s-{tag}", name=f"Student {tag}"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=f"Student {tag}")
    return user, enrollment


def _upload_own(
    client: Client, course: Course, pdf: Any, user: User, data: bytes = UPLOAD_PDF
) -> dict[str, Any]:
    client.force_login(user)
    resp = client.post(
        f"{BASE.format(course=course.pk)}/{pdf.pk}/submission/",
        {"file": SimpleUploadedFile("work.pdf", data, content_type="application/pdf")},
    )
    assert resp.status_code in (200, 201), resp.content
    detail = client.get(f"{BASE.format(course=course.pk)}/{pdf.pk}/")
    assert detail.status_code == 200
    payload: dict[str, Any] = detail.json()
    return payload


def _page_text_url(course: Course, pdf: Any, file_id: int) -> str:
    return f"{BASE.format(course=course.pk)}/{pdf.pk}/submission/files/{file_id}/page-text/"


@pytest.mark.django_db
def test_page_text_extracts_born_digital_upload_end_to_end(
    client: Client, course: Course, connection: LmsConnection, pdf: Any, private_root: Path
) -> None:
    """First read lazy-dispatches extraction; eager execution completes
    inline so the response already carries the transcript."""
    user, _enrollment = _learner(course, connection, "one")
    doc = _upload_own(client, course, pdf, user)
    file_id = doc["submission_detail"]["versions"][0]["files"][0]["id"]

    response = client.get(_page_text_url(course, pdf, file_id))
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["status"] == "complete"
    assert len(body["pages"]) == 1
    assert body["pages"][0]["source"] == "embedded"
    assert LONG_LINE in body["pages"][0]["text"]


@pytest.mark.django_db
def test_page_text_scoped_to_own_submission(
    client: Client, course: Course, connection: LmsConnection, pdf: Any, private_root: Path
) -> None:
    user, _enrollment = _learner(course, connection, "owner")
    other, _other_enrollment = _learner(course, connection, "other")
    doc = _upload_own(client, course, pdf, user)
    file_id = doc["submission_detail"]["versions"][0]["files"][0]["id"]

    client.force_login(other)
    assert client.get(_page_text_url(course, pdf, file_id)).status_code == 404

    outsider = User.objects.create_user(email="outsider@example.com", password="pw")
    client.force_login(outsider)
    assert client.get(_page_text_url(course, pdf, file_id)).status_code == 404


@pytest.mark.django_db
def test_page_text_404_without_submission(
    client: Client, course: Course, connection: LmsConnection, pdf: Any, private_root: Path
) -> None:
    user, _enrollment = _learner(course, connection, "nosub")
    client.force_login(user)
    assert client.get(_page_text_url(course, pdf, 999)).status_code == 404
