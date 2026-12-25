"""P31 fixed-length intake tests (ADR 0119).

Covers upload-time template matching (page count + per-page geometry),
the ``template_revision`` pin on accepted versions, page-selection
suppression, and the learner template download surface.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    SubmissionVersion,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.pdfassignments import selections, services, uploads
from apps.pdfassignments import templates as template_services
from apps.pdfassignments.models import (
    PageSelectionEntry,
    PdfAssignment,
    PdfTemplate,
    SubmissionFormat,
)

TEMPLATE_PDF = build_pdf([PdfPage("Template p1"), PdfPage("Template p2")])
MATCHING_PDF = build_pdf([PdfPage("Student p1"), PdfPage("Student p2")])
WRONG_COUNT_PDF = build_pdf([PdfPage("Only one page")])
WRONG_SIZE_PDF = build_pdf([PdfPage("A4-ish"), PdfPage("A4-ish 2")], media_box=(595.0, 842.0))

BASE = "/api/v1/courses/{course}/pdf-assignments"
LEARNER_BASE = "/api/v1/learner/courses/{course}/assignments"


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fixed.fake.invalid",
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-fixed1",
        name="Fixed worksheet",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    return services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course, assignment=assignment, submission_format=SubmissionFormat.FIXED
        )
    )


@pytest.fixture
def templated(pdf: PdfAssignment, owner: User) -> PdfAssignment:
    template_services.create_template(pdf=pdf, actor=owner, pdf_bytes=TEMPLATE_PDF)
    return pdf


def _learner(course: Course, connection: LmsConnection, tag: str) -> tuple[User, Enrollment]:
    student = Student.objects.create(
        connection=connection, provider_user_id=f"s-{tag}", name=f"Student {tag}"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=f"Student {tag}")
    return user, enrollment


def _learner_detail_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{LEARNER_BASE.format(course=course.pk)}/{pdf.pk}/"


def _learner_submission_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{_learner_detail_url(course, pdf)}submission/"


def _learner_template_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{_learner_detail_url(course, pdf)}template/file/"


def _upload(data: bytes = MATCHING_PDF, name: str = "work.pdf") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, data, content_type="application/pdf")


# --- service: template match on intake ---


def test_fixed_upload_requires_template(
    private_root: Path, templated: PdfAssignment, connection: LmsConnection, course: Course
) -> None:
    # A fixed assignment with no template rejects every upload.
    bare = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course,
            assignment=Assignment.objects.create(
                course=course,
                external_assignment_id="ext-fixed2",
                name="Unconfigured",
                points_possible=Decimal("5"),
            ),
            submission_format=SubmissionFormat.FIXED,
        )
    )
    _user, enrollment = _learner(course, connection, "bare")
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(pdf=bare, enrollment=enrollment, data=MATCHING_PDF, filename="w.pdf")


def test_fixed_upload_pins_current_revision(
    private_root: Path, templated: PdfAssignment, connection: LmsConnection, course: Course
) -> None:
    _user, enrollment = _learner(course, connection, "pin")
    version, created = uploads.submit_pdf(
        pdf=templated, enrollment=enrollment, data=MATCHING_PDF, filename="w.pdf"
    )
    assert created is True
    template = PdfTemplate.objects.get(pdf=templated)
    assert version.template_revision_id == template.current_revision_id


def test_fixed_upload_rejects_page_count_mismatch(
    private_root: Path, templated: PdfAssignment, connection: LmsConnection, course: Course
) -> None:
    _user, enrollment = _learner(course, connection, "count")
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(
            pdf=templated, enrollment=enrollment, data=WRONG_COUNT_PDF, filename="w.pdf"
        )


def test_fixed_upload_rejects_page_size_mismatch(
    private_root: Path, templated: PdfAssignment, connection: LmsConnection, course: Course
) -> None:
    _user, enrollment = _learner(course, connection, "size")
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(
            pdf=templated, enrollment=enrollment, data=WRONG_SIZE_PDF, filename="w.pdf"
        )


def test_fixed_upload_pins_new_revision_after_template_update(
    private_root: Path,
    templated: PdfAssignment,
    owner: User,
    connection: LmsConnection,
    course: Course,
) -> None:
    template = PdfTemplate.objects.get(pdf=templated)
    rev1 = template.current_revision_id
    template_services.create_revision(
        template=template,
        actor=owner,
        expected_revision_id=rev1,
        regions=[],
    )
    template.refresh_from_db()
    _user, enrollment = _learner(course, connection, "rev2")
    version, _created = uploads.submit_pdf(
        pdf=templated, enrollment=enrollment, data=MATCHING_PDF, filename="w.pdf"
    )
    assert version.template_revision_id == template.current_revision_id != rev1


# --- service: page selection suppression ---


def test_set_pages_rejected_for_fixed(
    private_root: Path, templated: PdfAssignment, connection: LmsConnection, course: Course
) -> None:
    _user, enrollment = _learner(course, connection, "sel")
    version, _ = uploads.submit_pdf(
        pdf=templated, enrollment=enrollment, data=MATCHING_PDF, filename="w.pdf"
    )
    with pytest.raises(exceptions.ValidationError):
        selections.set_pages(
            pdf=templated,
            version=version,
            question_id=1,
            pages=[1],
            actor=_user,
            source=PageSelectionEntry.Source.STUDENT,
            enrollment=enrollment,
        )


def test_selection_states_empty_for_fixed(
    private_root: Path, templated: PdfAssignment, connection: LmsConnection, course: Course
) -> None:
    _user, enrollment = _learner(course, connection, "states")
    version, _ = uploads.submit_pdf(
        pdf=templated, enrollment=enrollment, data=MATCHING_PDF, filename="w.pdf"
    )
    states = selections.selection_states_for_versions([version])
    assert states == {version.pk: []}


# --- API: learner surface ---


def test_learner_assignment_doc_exposes_format_and_template(
    client: Client,
    templated: PdfAssignment,
    connection: LmsConnection,
    course: Course,
    settings: Any,
) -> None:
    settings.LMS_MAX_FILE_BYTES = 12 * 1024 * 1024
    settings.LMS_MAX_FILE_PAGES = 37
    user, _enrollment = _learner(course, connection, "doc")
    client.force_login(user)
    resp = client.get(_learner_detail_url(course, templated))
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["submission_format"] == "fixed"
    assert body["template_available"] is True
    assert body["max_file_bytes"] == 12 * 1024 * 1024
    assert body["max_file_pages"] == 37
    assert body["template_page_count"] == 2


def test_learner_template_file_download(
    client: Client, templated: PdfAssignment, connection: LmsConnection, course: Course
) -> None:
    user, _enrollment = _learner(course, connection, "dl")
    client.force_login(user)
    resp = client.get(_learner_template_url(course, templated))
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/pdf"
    assert resp.content == TEMPLATE_PDF


def test_learner_template_file_404_for_variable(
    client: Client, course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    variable = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=assignment)
    )
    user, _enrollment = _learner(course, connection, "var")
    client.force_login(user)
    resp = client.get(_learner_template_url(course, variable))
    assert resp.status_code == 404


def test_learner_upload_api_enforces_template_match(
    client: Client,
    private_root: Path,
    templated: PdfAssignment,
    connection: LmsConnection,
    course: Course,
) -> None:
    user, _enrollment = _learner(course, connection, "api")
    client.force_login(user)
    url = _learner_submission_url(course, templated)

    resp = client.post(url, {"file": _upload(WRONG_COUNT_PDF)})
    assert resp.status_code == 400

    resp = client.post(url, {"file": _upload(MATCHING_PDF)})
    assert resp.status_code == 201, resp.content
    versions = resp.json()["versions"]
    assert versions[0]["page_count"] == 2
    assert SubmissionVersion.objects.get(pk=versions[0]["id"]).template_revision_id is not None
