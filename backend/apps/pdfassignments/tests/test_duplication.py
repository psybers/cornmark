"""PDF-assignment duplication tests: copied setup, authz, and clean targets."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments.models import OutlinePublication, Question, RubricEntry
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.pdfassignments import services
from apps.pdfassignments import templates as template_services
from apps.pdfassignments.models import PdfAssignment, PdfTemplate, SubmissionFormat
from apps.storage import default_store

TEMPLATE_PDF = build_pdf([PdfPage("Template"), PdfPage("Page 2")])
BASE = "/api/v1/courses/{course}/pdf-assignments"


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pdf-dup-source",
        name="Problem Set 1",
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


def _url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/duplicate/"


def _target(course: Course, suffix: str = "copy") -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-pdf-dup-{suffix}",
        name=f"Copied assignment {suffix}",
        points_possible=Decimal("10"),
    )


def test_duplicate_pdf_assignment_copies_settings_outline_rubric_and_template(
    course: Course, assignment: Assignment, instructor: User
) -> None:
    open_at = timezone.now() + timedelta(days=1)
    due_at = open_at + timedelta(days=7)
    source = services.create_pdf_assignment(
        course=course,
        assignment=assignment,
        open_at=open_at,
        due_at=due_at,
        group_submissions=True,
        group_max_size=3,
        description="# Instructions",
        submission_format=SubmissionFormat.FIXED,
    )
    leaf = Question.objects.create(
        assignment=assignment, title="Question 1", points=Decimal("10.00"), position=0
    )
    RubricEntry.objects.create(
        question=leaf,
        kind=RubricEntry.Kind.ITEM,
        title="Correct",
        points=Decimal("10.00"),
        position=0,
    )
    template = template_services.create_template(
        pdf=source, actor=instructor, pdf_bytes=TEMPLATE_PDF
    )
    current = template_services.create_revision(
        template=template,
        actor=instructor,
        expected_revision_id=template.current_revision_id,
        regions=[
            {
                "kind": "question",
                "page": 1,
                "rect": [0.1, 0.2, 0.5, 0.3],
                "question_id": leaf.pk,
            }
        ],
        settings={"rotation_degrees": 1.5},
    )

    target_course = Course.objects.create(name="Bio 102")
    target = _target(target_course)
    copied = services.duplicate_pdf_assignment(
        source=source, course=target_course, assignment=target, actor=instructor
    )

    assert copied.state == PdfAssignment.State.DRAFT
    assert copied.revision == 0
    assert copied.open_at == open_at
    assert copied.due_at == due_at
    assert copied.group_submissions is True
    assert copied.group_max_size == 3
    assert copied.description == "# Instructions"
    assert copied.submission_format == SubmissionFormat.FIXED

    copied_leaf = Question.objects.get(assignment=target, title="Question 1")
    assert copied_leaf.pk != leaf.pk
    assert copied_leaf.points == Decimal("10.00")
    copied_entry = RubricEntry.objects.get(question=copied_leaf)
    assert copied_entry.title == "Correct"
    assert copied_entry.points == Decimal("10.00")
    assert not OutlinePublication.objects.filter(assignment=target).exists()

    copied_template = PdfTemplate.objects.get(pdf=copied)
    copied_revision = copied_template.current_revision
    assert copied_revision is not None
    assert copied_revision.revision == 1
    assert copied_template.revisions.count() == 1
    assert copied_revision.page_count == current.page_count
    assert copied_revision.page_dimensions == current.page_dimensions
    assert copied_revision.settings == {"rotation_degrees": 1.5}
    assert copied_revision.regions == [
        {
            "kind": "question",
            "page": 1,
            "rect": [0.1, 0.2, 0.5, 0.3],
            "question_id": copied_leaf.pk,
        }
    ]
    assert copied_revision.object_key.startswith(f"pdf-templates/{target_course.pk}/{target.pk}/")
    assert default_store.open(copied_revision.object_key).read() == TEMPLATE_PDF


def test_duplicate_pdf_assignment_api_requires_instructor_source(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    source = services.create_pdf_assignment(course=course, assignment=assignment)
    target = _target(course)

    client.force_login(ta)
    resp = client.post(
        _url(course),
        {"source_pdf_assignment_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 403

    client.force_login(instructor)
    resp = client.post(
        _url(course),
        {"source_pdf_assignment_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["assignment_id"] == target.pk
    assert resp.json()["state"] == "draft"

    other_target = _target(course, "other")
    resp = client.post(
        _url(course),
        {"source_pdf_assignment_id": source.pk, "assignment_id": other_target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content


def test_duplicate_pdf_assignment_api_ta_target_can_copy_from_instructor_course(
    client: Client,
    course: Course,
    ta: User,
    members: None,
) -> None:
    """A TA in the target course can copy from a course they instruct."""
    source_course = Course.objects.create(name="TA-led source")
    CourseMember.objects.create(course=source_course, user=ta, role=CourseMember.Role.INSTRUCTOR)
    source_assignment = Assignment.objects.create(
        course=source_course,
        external_assignment_id="ext-ta-source-pdf",
        name="Source assignment",
        points_possible=Decimal("10"),
    )
    source = services.create_pdf_assignment(course=source_course, assignment=source_assignment)
    target = _target(course)
    hidden_course = Course.objects.create(name="Hidden source")
    hidden_assignment = Assignment.objects.create(
        course=hidden_course,
        external_assignment_id="ext-hidden-ta-source-pdf",
        name="Hidden source assignment",
        points_possible=Decimal("10"),
    )
    hidden_source = services.create_pdf_assignment(
        course=hidden_course, assignment=hidden_assignment
    )

    client.force_login(ta)
    resp = client.post(
        _url(course),
        {"source_pdf_assignment_id": hidden_source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 404

    resp = client.post(
        _url(course),
        {"source_pdf_assignment_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["assignment_id"] == target.pk
    assert resp.json()["state"] == "draft"


def test_duplicate_pdf_assignment_api_requires_source_instructor_and_clean_target(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    outsider: User,
    members: None,
) -> None:
    source = services.create_pdf_assignment(course=course, assignment=assignment)
    target_course = Course.objects.create(name="Target")
    CourseMember.objects.create(
        course=target_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    target = _target(target_course)

    hidden_course = Course.objects.create(name="Hidden")
    hidden_assignment = Assignment.objects.create(
        course=hidden_course,
        external_assignment_id="ext-hidden-pdf",
        name="Hidden assignment",
        points_possible=Decimal("10"),
    )
    hidden_source = services.create_pdf_assignment(
        course=hidden_course, assignment=hidden_assignment
    )

    client.force_login(outsider)
    resp = client.post(
        _url(target_course),
        {"source_pdf_assignment_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 404

    client.force_login(instructor)
    resp = client.post(
        _url(target_course),
        {"source_pdf_assignment_id": hidden_source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 404

    resp = client.post(
        _url(target_course),
        {"source_pdf_assignment_id": source.pk, "assignment_id": target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content

    second_target = _target(target_course, "second")
    PdfAssignment.objects.create(course=target_course, assignment=second_target)
    resp = client.post(
        _url(target_course),
        {"source_pdf_assignment_id": source.pk, "assignment_id": second_target.pk},
        content_type="application/json",
    )
    assert resp.status_code == 409
