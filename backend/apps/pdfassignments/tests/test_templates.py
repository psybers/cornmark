"""P30-01 fixed-length template tests: domain invariants, revision chain, API authz."""

from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.pdfassignments import services
from apps.pdfassignments import templates as template_services
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfTemplate,
    PdfTemplateRevision,
    SubmissionFormat,
)
from apps.pdfassignments.templates import TemplateError
from config.exceptions import ConflictError

TEMPLATE_PDF = build_pdf([PdfPage("Template"), PdfPage("Page 2")])


def _upload() -> SimpleUploadedFile:
    return SimpleUploadedFile("template.pdf", TEMPLATE_PDF, content_type="application/pdf")


BASE = "/api/v1/courses/{course}/pdf-assignments"


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-tpl1",
        name="Lab report",
        points_possible=Decimal("10"),
    )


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
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    return services.create_pdf_assignment(
        course=course, assignment=assignment, submission_format=SubmissionFormat.FIXED
    )


@pytest.fixture
def leaf_question(assignment: Assignment) -> Question:
    return Question.objects.create(
        assignment=assignment, title="Question 1", points=Decimal("5.00"), position=1
    )


def _url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/"


def _detail(course: Course, pdf: PdfAssignment) -> str:
    return f"{_url(course)}{pdf.pk}/"


def _template_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{_detail(course, pdf)}template/"


def _revision_url(course: Course, pdf: PdfAssignment, revision_id: int) -> str:
    return f"{_template_url(course, pdf)}revisions/{revision_id}/"


# --- service: submission format ---


def test_create_defaults_to_variable(course: Course, assignment: Assignment) -> None:
    pdf = services.create_pdf_assignment(course=course, assignment=assignment)
    assert pdf.submission_format == SubmissionFormat.VARIABLE


def test_create_rejects_unknown_format(course: Course, assignment: Assignment) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_pdf_assignment(
            course=course, assignment=assignment, submission_format="bogus"
        )


# --- service: template lifecycle ---


def test_create_template_builds_revision_one(pdf: PdfAssignment, instructor: User) -> None:
    template = template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    rev = template.current_revision
    assert rev is not None
    assert rev.revision == 1
    assert rev.page_count == 2
    assert rev.regions == []
    assert rev.sha256


def test_create_template_requires_fixed(
    course: Course, assignment: Assignment, instructor: User
) -> None:
    variable = services.create_pdf_assignment(course=course, assignment=assignment)
    with pytest.raises(exceptions.ValidationError):
        template_services.create_template(pdf=variable, actor=instructor, pdf_bytes=TEMPLATE_PDF)


def test_create_template_rejects_second(
    course: Course, pdf: PdfAssignment, instructor: User
) -> None:
    template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    with pytest.raises(exceptions.ValidationError):
        template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)


def test_create_revision_validates_regions(
    pdf: PdfAssignment,
    instructor: User,
    leaf_question: Question,
) -> None:
    template = template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    rev = template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=template.current_revision_id,
        regions=[
            {
                "kind": "question",
                "page": 0,
                "rect": [0.1, 0.1, 0.5, 0.2],
                "question_id": leaf_question.pk,
            }
        ],
    )
    assert rev.revision == 2
    assert rev.regions[0]["question_id"] == leaf_question.pk
    # Prior revision untouched.
    old = PdfTemplateRevision.objects.get(template=template, revision=1)
    assert old.regions == []


def test_create_revision_rejects_bad_regions(
    pdf: PdfAssignment, instructor: User, leaf_question: Question
) -> None:
    template = template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    base = template.current_revision_id
    with pytest.raises(TemplateError):
        template_services.create_revision(
            template=template,
            actor=instructor,
            expected_revision_id=base,
            regions=[{"kind": "name", "page": 0, "rect": [0, 0, 0.5, 0.2]}],
        )
    with pytest.raises(TemplateError):
        template_services.create_revision(
            template=template,
            actor=instructor,
            expected_revision_id=base,
            regions=[
                {
                    "kind": "question",
                    "page": 0,
                    "rect": [0, 0, 0.5, 0.2],
                    "question_id": 999999,
                }
            ],
        )
    with pytest.raises(TemplateError):
        template_services.create_revision(
            template=template,
            actor=instructor,
            expected_revision_id=base,
            regions=[
                {
                    "kind": "question",
                    "page": 5,
                    "rect": [0, 0, 0.5, 0.2],
                    "question_id": leaf_question.pk,
                }
            ],
        )


def test_replacement_pdf_revalidates_carried_regions(
    pdf: PdfAssignment, instructor: User, leaf_question: Question
) -> None:
    """A replacement PDF with fewer pages must not produce an immutable
    revision whose carried-forward regions reference out-of-range pages."""
    template = template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=template.current_revision_id,
        regions=[
            {
                "kind": "question",
                "page": 1,
                "rect": [0.1, 0.1, 0.5, 0.2],
                "question_id": leaf_question.pk,
            }
        ],
    )
    one_page = build_pdf([PdfPage("Template")])
    template.refresh_from_db()
    # Omitting ``regions`` carries the page-1 region forward onto a
    # 1-page template — rejected instead of written immutably.
    with pytest.raises(TemplateError):
        template_services.create_revision(
            template=template,
            actor=instructor,
            expected_revision_id=template.current_revision_id,
            pdf_bytes=one_page,
        )
    # Explicitly passing fitting regions with the replacement succeeds.
    rev = template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=template.current_revision_id,
        pdf_bytes=one_page,
        regions=[
            {
                "kind": "question",
                "page": 0,
                "rect": [0.1, 0.1, 0.5, 0.2],
                "question_id": leaf_question.pk,
            }
        ],
    )
    assert rev.page_count == 1


def test_create_revision_cas_conflict(pdf: PdfAssignment, instructor: User) -> None:
    template = template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    stale_id = template.current_revision_id
    template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=stale_id,
        regions=[],
    )
    with pytest.raises(ConflictError):
        template_services.create_revision(
            template=template,
            actor=instructor,
            expected_revision_id=stale_id,
            regions=[],
        )


# --- API ---


def test_template_api_requires_membership(
    client: Client, course: Course, pdf: PdfAssignment, outsider: User
) -> None:
    client.force_login(outsider)
    assert client.get(_template_url(course, pdf)).status_code == 404
    assert client.post(_template_url(course, pdf), {"file": _upload()}).status_code == 404


def test_template_api_flow_as_staff(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    instructor: User,
    ta: User,
    members: None,
    leaf_question: Question,
) -> None:
    url = _template_url(course, pdf)
    client.force_login(instructor)
    assert client.get(url).status_code == 404

    resp = client.post(url, {"file": _upload()})
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["current_revision"]["revision"] == 1
    assert body["current_revision"]["page_count"] == 2
    rev1_id = body["current_revision"]["id"]

    regions = [
        {
            "kind": "question",
            "page": 0,
            "rect": [0.1, 0.1, 0.8, 0.3],
            "question_id": leaf_question.pk,
        }
    ]
    resp = client.put(
        _revision_url(course, pdf, rev1_id),
        {"regions": regions, "settings": {"rotation_degrees": 0}},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["revision"] == 2

    resp = client.get(url)
    assert resp.status_code == 200
    assert resp.json()["current_revision"]["revision"] == 2
    assert resp.json()["current_revision"]["regions"][0]["question_id"] == leaf_question.pk

    # Extending a non-current revision is rejected.
    resp = client.put(
        _revision_url(course, pdf, rev1_id),
        {"regions": []},
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_template_api_is_instructor_only(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    """Template management matches exam templates: instructor-only.
    TAs get 403 on every staff template endpoint, reads included."""
    template = template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    rev_id = template.current_revision_id
    assert rev_id is not None
    url = _template_url(course, pdf)
    client.force_login(ta)
    assert client.get(url).status_code == 403
    assert client.post(url, {"file": _upload()}).status_code == 403
    assert client.get(f"{url}file/").status_code == 403
    assert (
        client.put(
            _revision_url(course, pdf, rev_id),
            {"regions": []},
            content_type="application/json",
        ).status_code
        == 403
    )
    assert client.get(f"{url}revisions/{rev_id}/pages/0/render/").status_code == 403


def test_template_api_rejects_non_pdf(
    client: Client, course: Course, pdf: PdfAssignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    bad = SimpleUploadedFile("bad.pdf", b"not a pdf", content_type="application/pdf")
    resp = client.post(_template_url(course, pdf), {"file": bad})
    assert resp.status_code == 400


def test_template_file_and_page_render(
    client: Client, course: Course, pdf: PdfAssignment, instructor: User, members: None
) -> None:
    template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    client.force_login(instructor)
    resp = client.get(f"{_template_url(course, pdf)}file/")
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/pdf"
    assert resp.content == TEMPLATE_PDF

    template = PdfTemplate.objects.get(pdf=pdf)
    rev_id = template.current_revision_id
    resp = client.get(f"{_template_url(course, pdf)}revisions/{rev_id}/pages/0/render/")
    assert resp.status_code == 200
    assert resp["Content-Type"] == "image/png"


def test_format_not_patchable(
    client: Client, course: Course, pdf: PdfAssignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    resp = client.patch(
        _detail(course, pdf),
        {"submission_format": "variable", "expected_revision": pdf.revision},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    pdf.refresh_from_db()
    assert pdf.submission_format == SubmissionFormat.FIXED
