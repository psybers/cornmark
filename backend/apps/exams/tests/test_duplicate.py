"""Exam duplication tests: outline + template copy service and API."""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import OutlinePublication, Question, RubricEntry
from apps.courses.models import Course, CourseMember
from apps.exams import services
from apps.exams.models import ExamTemplate
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import Assignment, LmsConnection
from apps.storage import default_store

PDF_BYTES = EXAM_PDF_3PAGE
DUPLICATE_URL = "/api/v1/courses/{course}/assignments/{assignment}/exam-duplicate/"


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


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
def other_course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 102",
        lms_connection=connection,
        external_course_id="c2",
        last_roster_sync_at=timezone.now(),
    )


@pytest.fixture
def source_assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-src",
        name="Midterm",
        points_possible=Decimal("20"),
    )


@pytest.fixture
def target_assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-tgt",
        name="Midterm copy",
        points_possible=Decimal("20"),
    )


@pytest.fixture
def other_target_assignment(other_course: Course) -> Assignment:
    return Assignment.objects.create(
        course=other_course,
        external_assignment_id="ext-otgt",
        name="Midterm copy",
        points_possible=Decimal("20"),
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


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _build_outline(assignment: Assignment) -> Question:
    """Parent group with two scored leaves, one carrying a rubric."""
    parent = outline_services.create_question(assignment=assignment, title="Section A", points=None)
    leaf1 = outline_services.create_question(
        assignment=assignment, title="Q1", points="5", parent_id=parent.id
    )
    leaf2 = outline_services.create_question(
        assignment=assignment, title="Q2", points="5", parent_id=parent.id
    )
    outline_services.create_question(assignment=assignment, title="Q3", points="10")
    group = outline_services.create_rubric_entry(question=leaf1, kind="group", title="Parts")
    outline_services.create_rubric_entry(
        question=leaf1, kind="item", title="Correct", points="3", parent_id=group.id
    )
    outline_services.create_rubric_entry(
        question=leaf1, kind="item", title="Partial", points="2", parent_id=group.id
    )
    return leaf2


# --- service tests -----------------------------------------------------


@pytest.mark.django_db
def test_duplicate_copies_outline_tree_and_rubrics(
    source_assignment: Assignment, target_assignment: Assignment, instructor: User
) -> None:
    _build_outline(source_assignment)
    result = services.duplicate_exam(
        source_assignment=source_assignment,
        target_assignment=target_assignment,
        actor=instructor,
    )
    assert result["questions"] == 4
    assert result["template_copied"] is False
    assert result["versions"] == 0

    target_questions = list(Question.objects.filter(assignment=target_assignment))
    assert sorted(q.title for q in target_questions) == [
        "Q1",
        "Q2",
        "Q3",
        "Section A",
    ]
    by_title = {q.title: q for q in target_questions}
    parent = by_title["Section A"]
    assert parent.points is None
    leaves = [by_title["Q1"], by_title["Q2"]]
    assert all(q.parent_id == parent.id for q in leaves)
    assert [q.points for q in leaves] == [Decimal("5"), Decimal("5")]
    assert by_title["Q3"].parent_id is None
    assert by_title["Q3"].points == Decimal("10")
    # Positions preserved per sibling group.
    assert [q.position for q in sorted(leaves, key=lambda q: q.position)] == [0, 1]

    copied_leaf1 = by_title["Q1"]
    entries = list(RubricEntry.objects.filter(question=copied_leaf1, parent__isnull=True))
    assert [e.title for e in entries] == ["Parts"]
    children = list(RubricEntry.objects.filter(parent=entries[0]).order_by("position", "id"))
    assert [c.title for c in children] == ["Correct", "Partial"]
    assert [c.points for c in children] == [Decimal("3"), Decimal("2")]

    # Draft copy: no publication or configuration snapshot.
    assert not OutlinePublication.objects.filter(assignment=target_assignment).exists()


@pytest.mark.django_db
def test_duplicate_copies_template_versions_regions_and_pdf(
    private_root: Path,
    source_assignment: Assignment,
    target_assignment: Assignment,
    instructor: User,
) -> None:
    _build_outline(source_assignment)
    leaf = Question.objects.get(assignment=source_assignment, title="Q1")
    template = services.create_template(
        assignment=source_assignment, actor=instructor, pdf_bytes=PDF_BYTES
    )
    version = template.versions.get()
    services.update_version_questions(
        version=version,
        actor=instructor,
        expected_revision=version.revision,
        question_ids=[leaf.id],
    )
    services.create_revision(
        version=version,
        actor=instructor,
        expected_revision_id=version.current_revision_id,
        regions=[
            {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]},
            {
                "kind": "question",
                "page": 0,
                "rect": [0.1, 0.3, 0.8, 0.1],
                "question_id": leaf.id,
            },
        ],
        settings={"rotation_degrees": 1.5},
    )

    result = services.duplicate_exam(
        source_assignment=source_assignment,
        target_assignment=target_assignment,
        actor=instructor,
    )
    assert result["template_copied"] is True
    assert result["versions"] == 1

    target_template = ExamTemplate.objects.get(assignment=target_assignment)
    target_version = target_template.versions.get()
    assert target_version.label == version.label
    new_leaf = Question.objects.get(assignment=target_assignment, title="Q1")
    assert target_version.applicable_questions == [new_leaf.id]

    new_rev = target_version.current_revision
    assert new_rev is not None
    assert new_rev.revision == 1
    assert new_rev.page_count == 3
    assert new_rev.settings == {"rotation_degrees": 1.5}
    question_regions = [r for r in new_rev.regions if r["kind"] == "question"]
    assert len(question_regions) == 1
    assert question_regions[0]["question_id"] == new_leaf.id
    # PDF bytes re-stored under the target assignment's keyspace.
    assert f"/{target_assignment.pk}/" in new_rev.object_key
    assert default_store.open(new_rev.object_key).read() == PDF_BYTES
    assert target_template.current_revision_id == new_rev.id

    target_assignment.refresh_from_db()
    assert target_assignment.ingestion_mode == "uploaded_scans"


@pytest.mark.django_db
def test_duplicate_rejects_already_mapped_target(
    private_root: Path,
    source_assignment: Assignment,
    target_assignment: Assignment,
    instructor: User,
) -> None:
    _build_outline(source_assignment)
    outline_services.create_question(assignment=target_assignment, title="Existing")
    with pytest.raises(exceptions.APIException):
        services.duplicate_exam(
            source_assignment=source_assignment,
            target_assignment=target_assignment,
            actor=instructor,
        )
    # Nothing partially copied.
    assert Question.objects.filter(assignment=target_assignment).count() == 1


@pytest.mark.django_db
def test_duplicate_rejects_target_with_template(
    private_root: Path,
    source_assignment: Assignment,
    target_assignment: Assignment,
    instructor: User,
) -> None:
    _build_outline(source_assignment)
    services.create_template(assignment=target_assignment, actor=instructor, pdf_bytes=PDF_BYTES)
    with pytest.raises(exceptions.APIException):
        services.duplicate_exam(
            source_assignment=source_assignment,
            target_assignment=target_assignment,
            actor=instructor,
        )


@pytest.mark.django_db
def test_duplicate_rejects_empty_source(
    source_assignment: Assignment, target_assignment: Assignment, instructor: User
) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.duplicate_exam(
            source_assignment=source_assignment,
            target_assignment=target_assignment,
            actor=instructor,
        )


@pytest.mark.django_db
def test_duplicate_rejects_same_assignment(source_assignment: Assignment, instructor: User) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.duplicate_exam(
            source_assignment=source_assignment,
            target_assignment=source_assignment,
            actor=instructor,
        )


@pytest.mark.django_db
def test_duplicate_requires_roster_sync_on_target(
    source_assignment: Assignment,
    other_target_assignment: Assignment,
    other_course: Course,
    instructor: User,
) -> None:
    _build_outline(source_assignment)
    other_course.last_roster_sync_at = None
    other_course.save(update_fields=["last_roster_sync_at"])
    with pytest.raises(exceptions.ValidationError):
        services.duplicate_exam(
            source_assignment=source_assignment,
            target_assignment=other_target_assignment,
            actor=instructor,
        )


@pytest.mark.django_db
def test_duplicate_cross_course(
    private_root: Path,
    source_assignment: Assignment,
    other_target_assignment: Assignment,
    instructor: User,
) -> None:
    _build_outline(source_assignment)
    result = services.duplicate_exam(
        source_assignment=source_assignment,
        target_assignment=other_target_assignment,
        actor=instructor,
    )
    assert result["questions"] == 4
    assert Question.objects.filter(assignment=other_target_assignment).count() == 4


# --- API tests ---------------------------------------------------------


def _url(course: Course, assignment: Assignment) -> str:
    return DUPLICATE_URL.format(course=course.pk, assignment=assignment.pk)


@pytest.mark.django_db
def test_api_duplicate_requires_login(
    client: Client, course: Course, target_assignment: Assignment
) -> None:
    resp = client.post(
        _url(course, target_assignment),
        data=json.dumps({"source_assignment_id": 1}),
        content_type="application/json",
    )
    assert resp.status_code in (401, 403)


@pytest.mark.django_db
def test_api_duplicate_rejects_ta_only_source(
    client: Client,
    ta: User,
    course: Course,
    source_assignment: Assignment,
    target_assignment: Assignment,
) -> None:
    _member(course, ta, CourseMember.Role.TA)
    client.force_login(ta)
    resp = client.post(
        _url(course, target_assignment),
        data=json.dumps({"source_assignment_id": source_assignment.pk}),
        content_type="application/json",
    )
    assert resp.status_code == 403


@pytest.mark.django_db
def test_api_duplicate_ta_target_can_copy_from_instructor_course(
    client: Client,
    private_root: Path,
    ta: User,
    course: Course,
    target_assignment: Assignment,
    connection: LmsConnection,
) -> None:
    """A TA in the target course can copy from a course they instruct."""
    source_course = Course.objects.create(
        name="TA-led source",
        lms_connection=connection,
        external_course_id="ta-source",
        last_roster_sync_at=timezone.now(),
    )
    source_assignment = Assignment.objects.create(
        course=source_course,
        external_assignment_id="ext-ta-source-exam",
        name="Source exam",
        points_possible=Decimal("20"),
    )
    hidden_course = Course.objects.create(name="Hidden source")
    hidden_source_assignment = Assignment.objects.create(
        course=hidden_course,
        external_assignment_id="ext-hidden-ta-source-exam",
        name="Hidden source exam",
        points_possible=Decimal("20"),
    )
    _member(course, ta, CourseMember.Role.TA)
    _member(source_course, ta, CourseMember.Role.INSTRUCTOR)
    _build_outline(source_assignment)
    services.create_template(assignment=source_assignment, actor=ta, pdf_bytes=PDF_BYTES)

    client.force_login(ta)
    resp = client.post(
        _url(course, target_assignment),
        data=json.dumps({"source_assignment_id": hidden_source_assignment.pk}),
        content_type="application/json",
    )
    assert resp.status_code == 404

    resp = client.post(
        _url(course, target_assignment),
        data=json.dumps({"source_assignment_id": source_assignment.pk}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    assert resp.json()["assignment_id"] == target_assignment.pk
    assert resp.json()["template_copied"] is True


@pytest.mark.django_db
def test_api_duplicate_source_requires_membership(
    client: Client,
    outsider: User,
    course: Course,
    other_course: Course,
    source_assignment: Assignment,
    other_target_assignment: Assignment,
) -> None:
    # Outsider is instructor on neither side.
    client.force_login(outsider)
    resp = client.post(
        _url(other_course, other_target_assignment),
        data=json.dumps({"source_assignment_id": source_assignment.pk}),
        content_type="application/json",
    )
    assert resp.status_code == 404


@pytest.mark.django_db
def test_api_duplicate_source_ta_forbidden(
    client: Client,
    ta: User,
    course: Course,
    other_course: Course,
    source_assignment: Assignment,
    other_target_assignment: Assignment,
) -> None:
    _member(course, ta, CourseMember.Role.TA)
    # Instructor target access does not make a TA-only source lawful.
    _member(other_course, ta, CourseMember.Role.INSTRUCTOR)
    client.force_login(ta)
    resp = client.post(
        _url(other_course, other_target_assignment),
        data=json.dumps({"source_assignment_id": source_assignment.pk}),
        content_type="application/json",
    )
    assert resp.status_code == 403


@pytest.mark.django_db
def test_api_duplicate_happy_path(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    source_assignment: Assignment,
    target_assignment: Assignment,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    _build_outline(source_assignment)
    services.create_template(assignment=source_assignment, actor=instructor, pdf_bytes=PDF_BYTES)
    client.force_login(instructor)
    resp = client.post(
        _url(course, target_assignment),
        data=json.dumps({"source_assignment_id": source_assignment.pk}),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["assignment_id"] == target_assignment.pk
    assert body["questions"] == 4
    assert body["template_copied"] is True
    assert body["versions"] == 1
    assert ExamTemplate.objects.filter(assignment=target_assignment).exists()


@pytest.mark.django_db
def test_api_duplicate_mapped_target_conflict(
    client: Client,
    private_root: Path,
    instructor: User,
    course: Course,
    source_assignment: Assignment,
    target_assignment: Assignment,
) -> None:
    _member(course, instructor, CourseMember.Role.INSTRUCTOR)
    _build_outline(source_assignment)
    outline_services.create_question(assignment=target_assignment, title="Existing")
    client.force_login(instructor)
    resp = client.post(
        _url(course, target_assignment),
        data=json.dumps({"source_assignment_id": source_assignment.pk}),
        content_type="application/json",
    )
    assert resp.status_code == 409
