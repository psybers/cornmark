"""Learner answer-crop tests for fixed-length PDF assignments."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.pdfassignments import answer_crops, groups, uploads
from apps.pdfassignments import grades as grade_services
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments import templates as template_services
from apps.pdfassignments.models import PdfAssignment, PdfTemplate, SubmissionFormat

TEMPLATE_PDF = build_pdf([PdfPage("Fixed worksheet template")])
STUDENT_PDF = build_pdf([PdfPage("Fixed worksheet template", ("student answer",))])
FAKE_PNG = b"\x89PNG\r\n\x1a\nanswer-crop"

LEARNER_BASE = "/api/v1/learner/courses/{course}/pdf-assignments/{pdf}"


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="inst@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Bio 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://crops.fake.invalid",
    )


def _region(question: Question, *, x: float = 0.05) -> dict[str, Any]:
    return {
        "kind": "question",
        "page": 0,
        "rect": [x, 0.05, 0.85, 0.35],
        "question_id": question.pk,
    }


def _fixed_assignment(
    course: Course,
    instructor: User,
    tag: str,
    *,
    group_submissions: bool = False,
    second_leaf: bool = False,
    duplicate_regions: bool = False,
) -> tuple[PdfAssignment, Question, Question | None]:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-crops-{tag}",
        name=f"Fixed worksheet {tag}",
        points_possible=Decimal("10"),
    )
    pdf = pdf_services.publish_pdf_assignment(
        pdf=pdf_services.create_pdf_assignment(
            course=course,
            assignment=assignment,
            submission_format=SubmissionFormat.FIXED,
            group_submissions=group_submissions,
            group_max_size=2 if group_submissions else None,
        )
    )
    leaf = outline_services.create_question(
        assignment=assignment, title="Problem 1", points=Decimal("10.00")
    )
    leaf2 = None
    if second_leaf:
        leaf2 = outline_services.create_question(
            assignment=assignment, title="Problem 2", points=Decimal("5.00"), position=1
        )
        assignment.points_possible = Decimal("15")
        assignment.save(update_fields=["points_possible"])
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Core", points=Decimal("10.00")
    )
    if leaf2 is not None:
        outline_services.create_rubric_entry(
            question=leaf2, kind="item", title="Core", points=Decimal("5.00")
        )
    outline_services.publish_outline(assignment=assignment, actor=instructor)

    template_services.create_template(pdf=pdf, actor=instructor, pdf_bytes=TEMPLATE_PDF)
    template = PdfTemplate.objects.get(pdf=pdf)
    regions = [_region(leaf)]
    if duplicate_regions:
        regions.append(_region(leaf, x=0.10))
    template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=template.current_revision_id,
        regions=regions,
    )
    template.refresh_from_db()
    return pdf, leaf, leaf2


def _learner(course: Course, connection: LmsConnection, tag: str) -> tuple[User, Enrollment]:
    student = Student.objects.create(
        connection=connection, provider_user_id=f"s-{tag}", name=f"Student {tag}"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=f"Student {tag}")
    return user, enrollment


def _grades_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{LEARNER_BASE.format(course=course.pk, pdf=pdf.pk)}/grades/"


def _crop_url(course: Course, pdf: PdfAssignment, question: Question) -> str:
    return f"{_grades_url(course, pdf)}questions/{question.pk}/answer-crop/"


def _submit(pdf: PdfAssignment, enrollment: Enrollment, data: bytes = STUDENT_PDF) -> None:
    uploads.submit_pdf(pdf=pdf, enrollment=enrollment, data=data, filename="work.pdf")


def _stub_extract(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_extract(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        calls.append({"args": args, "kwargs": kwargs})
        return [{"kind": "question", "png": FAKE_PNG, "ink_png": None, "mask_png": None}]

    monkeypatch.setattr(answer_crops, "extract_crops", fake_extract)
    return calls


def test_released_fixed_grade_document_exposes_crop_availability(
    client: Client,
    private_root: Path,
    course: Course,
    instructor: User,
    connection: LmsConnection,
) -> None:
    pdf, leaf, leaf2 = _fixed_assignment(course, instructor, "doc", second_leaf=True)
    assert leaf2 is not None
    user, enrollment = _learner(course, connection, "doc")
    _submit(pdf, enrollment)
    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)

    client.force_login(user)
    resp = client.get(_grades_url(course, pdf))
    assert resp.status_code == 200, resp.content
    questions = {q["id"]: q for q in resp.json()["questions"]}
    assert questions[leaf.pk]["answer_crop_available"] is True
    assert questions[leaf2.pk]["answer_crop_available"] is False


def test_answer_crop_endpoint_renders_real_png_and_reuses_cache(
    client: Client,
    private_root: Path,
    course: Course,
    instructor: User,
    connection: LmsConnection,
) -> None:
    pdf, leaf, _leaf2 = _fixed_assignment(course, instructor, "real")
    user, enrollment = _learner(course, connection, "real")
    _submit(pdf, enrollment)
    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)

    client.force_login(user)
    resp = client.get(_crop_url(course, pdf, leaf))
    assert resp.status_code == 200, resp.content
    assert resp["Content-Type"] == "image/png"
    assert resp["Cache-Control"] == "private, no-store"
    assert resp["X-Content-Type-Options"] == "nosniff"
    assert resp.content.startswith(b"\x89PNG")
    cached = list(private_root.rglob("fixed-answer-crops/**/*.png"))
    assert len(cached) == 1

    second = client.get(_crop_url(course, pdf, leaf))
    assert second.status_code == 200
    assert second.content == resp.content
    assert list(private_root.rglob("fixed-answer-crops/**/*.png")) == cached


def test_answer_crop_uses_pinned_revision_and_renders_once(
    client: Client,
    private_root: Path,
    course: Course,
    instructor: User,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf, leaf, _leaf2 = _fixed_assignment(course, instructor, "pin")
    user, enrollment = _learner(course, connection, "pin")
    _submit(pdf, enrollment)
    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)
    template = PdfTemplate.objects.get(pdf=pdf)
    pinned = template.current_revision
    assert pinned is not None
    # A later immutable revision may move the region; the learner's
    # attempt must still crop with the revision it matched at intake.
    template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=pinned.pk,
        regions=[_region(leaf, x=0.10)],
    )
    calls = _stub_extract(monkeypatch)

    client.force_login(user)
    resp = client.get(_crop_url(course, pdf, leaf))
    assert resp.status_code == 200, resp.content
    assert resp.content == FAKE_PNG
    assert len(calls) == 1
    assert calls[0]["kwargs"]["regions"][0]["rect"] == pinned.regions[0]["rect"]
    assert calls[0]["kwargs"]["page_index"] == 0
    assert calls[0]["kwargs"]["align_page"] == 0

    second = client.get(_crop_url(course, pdf, leaf))
    assert second.status_code == 200
    assert second.content == FAKE_PNG
    assert len(calls) == 1


def test_answer_crop_requires_release_submission_and_learner_scope(
    client: Client,
    private_root: Path,
    course: Course,
    instructor: User,
    connection: LmsConnection,
) -> None:
    pdf, leaf, _leaf2 = _fixed_assignment(course, instructor, "auth")
    user, enrollment = _learner(course, connection, "owner")
    other, _other_enrollment = _learner(course, connection, "other")
    outsider = User.objects.create_user(email="outside@example.com", password="pw")
    _submit(pdf, enrollment)
    url = _crop_url(course, pdf, leaf)

    client.force_login(user)
    assert client.get(url).status_code == 404

    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)
    client.force_login(other)
    assert client.get(url).status_code == 404
    client.force_login(outsider)
    assert client.get(url).status_code == 404
    client.force_login(user)
    assert client.get(url).status_code == 200


def test_answer_crop_404_for_missing_region_duplicate_region_or_variable_format(
    client: Client,
    private_root: Path,
    course: Course,
    instructor: User,
    connection: LmsConnection,
) -> None:
    duplicate, dup_leaf, _ = _fixed_assignment(course, instructor, "dup", duplicate_regions=True)
    user, enrollment = _learner(course, connection, "dup")
    _submit(duplicate, enrollment)
    grade_services.release_pdf_grades(pdf=duplicate, actor=instructor)
    client.force_login(user)
    assert client.get(_crop_url(course, duplicate, dup_leaf)).status_code == 404

    variable_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-crops-variable",
        name="Variable worksheet",
        points_possible=Decimal("10"),
    )
    variable = pdf_services.publish_pdf_assignment(
        pdf=pdf_services.create_pdf_assignment(course=course, assignment=variable_assignment)
    )
    variable_leaf = outline_services.create_question(
        assignment=variable_assignment, title="Problem", points=Decimal("10.00")
    )
    outline_services.create_rubric_entry(
        question=variable_leaf, kind="item", title="Core", points=Decimal("10.00")
    )
    outline_services.publish_outline(assignment=variable_assignment, actor=instructor)
    _submit(variable, enrollment)
    grade_services.release_pdf_grades(pdf=variable, actor=instructor)
    assert client.get(_crop_url(course, variable, variable_leaf)).status_code == 404


def test_group_member_can_read_shared_answer_crop(
    client: Client,
    private_root: Path,
    course: Course,
    instructor: User,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf, leaf, _leaf2 = _fixed_assignment(course, instructor, "group", group_submissions=True)
    uploader, uploader_enrollment = _learner(course, connection, "uploader")
    member, member_enrollment = _learner(course, connection, "member")
    groups.learner_add_member(
        pdf=pdf,
        enrollment=uploader_enrollment,
        actor=uploader,
        target_enrollment_id=member_enrollment.pk,
    )
    _submit(pdf, uploader_enrollment)
    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)
    calls = _stub_extract(monkeypatch)

    client.force_login(member)
    resp = client.get(_crop_url(course, pdf, leaf))
    assert resp.status_code == 200, resp.content
    assert resp.content == FAKE_PNG
    assert len(calls) == 1
