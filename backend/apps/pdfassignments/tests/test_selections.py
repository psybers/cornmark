"""P22-01 page-selection tests (ADR 0074).

Covers per-attempt scoping, page-bound validation, audit completeness
for both writers (student until deadline, staff override anytime),
deadline freeze, permission matrix, and score-neutrality (selection
writes never touch submission/version/grading state).
"""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.pdfassignments import grades, selections, services, uploads
from apps.pdfassignments.models import (
    PageSelectionEntry,
    PdfAssignment,
    QuestionPageSelection,
)
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/pdf-assignments"
LEARNER_BASE = "/api/v1/learner/courses/{course}/pdf-assignments"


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
        base_url="https://sel.fake.invalid",
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-sel1",
        name="Problem Set 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    # Learner selection endpoints and submit_pdf require published (ADR 0098).
    return services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=assignment)
    )


@pytest.fixture
def leaf(pdf: PdfAssignment) -> Question:
    return Question.objects.create(
        assignment=pdf.assignment, title="Problem 1", points=Decimal("10.00"), position=0
    )


@pytest.fixture
def parent_question(pdf: PdfAssignment) -> Question:
    return Question.objects.create(assignment=pdf.assignment, title="Section", position=1)


def _learner(
    course: Course, connection: LmsConnection, tag: str, name: str
) -> tuple[User, Enrollment]:
    student = Student.objects.create(connection=connection, provider_user_id=f"s-{tag}", name=name)
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=name)
    return user, enrollment


def _staff(course: Course, user: User, role: str = CourseMember.Role.INSTRUCTOR) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


def _learner_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{LEARNER_BASE.format(course=course.pk)}/{pdf.pk}/selections/"


def _staff_url(
    course: Course, pdf: PdfAssignment, submission: Submission, version: SubmissionVersion
) -> str:
    return (
        f"{BASE.format(course=course.pk)}/{pdf.pk}/submissions/{submission.pk}"
        f"/versions/{version.pk}/selections/"
    )


def _upload(
    pdf: PdfAssignment, enrollment: Enrollment, data: bytes = EXAM_PDF_3PAGE
) -> SubmissionVersion:
    version, _created = uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=data, filename="ps.pdf"
    )
    return version


# --- service: validation + audit ---


def test_set_pages_dedupes_preserves_order_and_audits(
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    _user, enrollment = _learner(course, connection, "a", "Alice")
    actor = User.objects.create_user(email="staff@example.com", password="pw")
    version = _upload(pdf, enrollment)

    sel = selections.set_pages(
        pdf=pdf,
        version=version,
        question_id=leaf.pk,
        pages=[3, 1, 3, 2],
        actor=actor,
        source=PageSelectionEntry.Source.STAFF,
    )
    assert sel.pages == [3, 1, 2]

    entry = PageSelectionEntry.objects.get(version=version, question_id=leaf.pk)
    assert entry.before is None
    assert entry.after == [3, 1, 2]
    assert entry.source == "staff"
    assert entry.actor_id == actor.pk

    # Second write audits the previous pages.
    selections.set_pages(
        pdf=pdf,
        version=version,
        question_id=leaf.pk,
        pages=[2],
        actor=actor,
        source=PageSelectionEntry.Source.STAFF,
    )
    entries = list(
        PageSelectionEntry.objects.filter(version=version, question_id=leaf.pk).order_by("id")
    )
    assert len(entries) == 2
    assert entries[1].before == [3, 1, 2]
    assert entries[1].after == [2]

    # Identical rewrite is a no-op: no extra audit row.
    selections.set_pages(
        pdf=pdf,
        version=version,
        question_id=leaf.pk,
        pages=[2],
        actor=actor,
        source=PageSelectionEntry.Source.STAFF,
    )
    assert PageSelectionEntry.objects.filter(version=version, question_id=leaf.pk).count() == 2


def test_set_pages_validates_bounds_and_leaf(
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    parent_question: Question,
    connection: LmsConnection,
) -> None:
    _user, enrollment = _learner(course, connection, "b", "Bob")
    actor = User.objects.create_user(email="staff2@example.com", password="pw")
    version = _upload(pdf, enrollment)  # EXAM_PDF_3PAGE -> 3 pages
    Question.objects.create(
        assignment=pdf.assignment, parent=parent_question, title="Child", position=0
    )

    with pytest.raises(exceptions.ValidationError):
        selections.set_pages(
            pdf=pdf, version=version, question_id=leaf.pk, pages=[0], actor=actor, source="staff"
        )
    with pytest.raises(exceptions.ValidationError):
        selections.set_pages(
            pdf=pdf, version=version, question_id=leaf.pk, pages=[4], actor=actor, source="staff"
        )
    with pytest.raises(exceptions.ValidationError):
        selections.set_pages(
            pdf=pdf,
            version=version,
            question_id=parent_question.pk,
            pages=[1],
            actor=actor,
            source="staff",
        )
    # Unknown question id is a validation error.
    with pytest.raises(exceptions.ValidationError):
        selections.set_pages(
            pdf=pdf, version=version, question_id=999999, pages=[1], actor=actor, source="staff"
        )
    assert not QuestionPageSelection.objects.exists()
    assert not PageSelectionEntry.objects.exists()


def test_student_source_rejects_superseded_and_closed_window(
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    user, enrollment = _learner(course, connection, "c", "Cara")
    v1 = _upload(pdf, enrollment)
    v2 = _upload(pdf, enrollment, data=EXAM_PDF_3PAGE + b"%rev")
    assert v2.attempt == 2

    # Student source cannot write the superseded attempt.
    with pytest.raises(exceptions.ValidationError):
        selections.set_pages(
            pdf=pdf,
            version=v1,
            question_id=leaf.pk,
            pages=[1],
            actor=user,
            source=PageSelectionEntry.Source.STUDENT,
            enrollment=enrollment,
        )
    # Staff can still override the frozen attempt.
    selections.set_pages(
        pdf=pdf,
        version=v1,
        question_id=leaf.pk,
        pages=[1],
        actor=user,
        source=PageSelectionEntry.Source.STAFF,
    )
    assert QuestionPageSelection.objects.get(version=v1, question=leaf).pages == [1]

    # Deadline passed -> student writes freeze; staff unaffected.
    services.update_pdf_assignment(
        pdf=pdf, due_at=timezone.now() - timedelta(hours=1), due_at_set=True
    )
    with pytest.raises(exceptions.ValidationError):
        selections.set_pages(
            pdf=pdf,
            version=v2,
            question_id=leaf.pk,
            pages=[2],
            actor=user,
            source=PageSelectionEntry.Source.STUDENT,
            enrollment=enrollment,
        )
    selections.set_pages(
        pdf=pdf,
        version=v2,
        question_id=leaf.pk,
        pages=[2],
        actor=user,
        source=PageSelectionEntry.Source.STAFF,
    )
    assert QuestionPageSelection.objects.get(version=v2, question=leaf).pages == [2]


def test_grade_release_freezes_learner_page_selections(
    client: Client,
    private_root: Path,
    owner: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    """Student selection edits close with grade release; staff overrides
    remain available because they do not alter the submitted PDF."""
    user, enrollment = _learner(course, connection, "rel", "Rae")
    version = _upload(pdf, enrollment)
    grades.release_pdf_grades(pdf=pdf, actor=owner)

    with pytest.raises(ConflictError, match="Grades have been released"):
        selections.set_pages(
            pdf=pdf,
            version=version,
            question_id=leaf.pk,
            pages=[1],
            actor=user,
            source=PageSelectionEntry.Source.STUDENT,
            enrollment=enrollment,
        )

    client.force_login(user)
    resp = client.get(_learner_url(course, pdf))
    assert resp.status_code == 200
    assert resp.json()["editable"] is False
    resp = client.put(
        _learner_url(course, pdf),
        {"question_id": leaf.pk, "pages": [1]},
        content_type="application/json",
    )
    assert resp.status_code == 409

    selections.set_pages(
        pdf=pdf,
        version=version,
        question_id=leaf.pk,
        pages=[1],
        actor=owner,
        source=PageSelectionEntry.Source.STAFF,
    )
    assert QuestionPageSelection.objects.get(version=version, question=leaf).pages == [1]


def test_selections_do_not_touch_submission_state(
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    """Score-neutrality: selection writes leave submission/version fields alone."""
    _user, enrollment = _learner(course, connection, "d", "Dan")
    version = _upload(pdf, enrollment)
    submission = version.submission
    before = {
        "state": submission.state,
        "pending_replacement": submission.pending_replacement,
        "version_attempt": version.attempt,
        "version_score": version.score,
        "version_superseded": version.superseded,
    }
    selections.set_pages(
        pdf=pdf,
        version=version,
        question_id=leaf.pk,
        pages=[1, 2],
        actor=None,
        source=PageSelectionEntry.Source.STUDENT,
        enrollment=enrollment,
    )
    submission.refresh_from_db()
    version.refresh_from_db()
    after = {
        "state": submission.state,
        "pending_replacement": submission.pending_replacement,
        "version_attempt": version.attempt,
        "version_score": version.score,
        "version_superseded": version.superseded,
    }
    assert before == after
    assert submission.state == Submission.State.SUBMITTED


# --- API: learner ---


def test_learner_selections_lifecycle(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    user, enrollment = _learner(course, connection, "e", "Eve")
    client.force_login(user)
    url = _learner_url(course, pdf)

    # No submission yet: empty document, not editable target.
    resp = client.get(url)
    assert resp.status_code == 200
    assert resp.json()["version_id"] is None
    assert resp.json()["selections"] == []
    resp = client.put(url, {"question_id": leaf.pk, "pages": [1]}, content_type="application/json")
    assert resp.status_code == 404

    version = _upload(pdf, enrollment)
    resp = client.get(url)
    assert resp.status_code == 200
    body = resp.json()
    assert body["version_id"] == version.pk
    assert body["attempt"] == 1
    assert body["editable"] is True

    resp = client.put(
        url, {"question_id": leaf.pk, "pages": [2, 1, 2]}, content_type="application/json"
    )
    assert resp.status_code == 200
    items = resp.json()["selections"]
    assert items == [
        {"question_id": leaf.pk, "title": "Problem 1", "points": "10.00", "pages": [2, 1]}
    ]
    entry = PageSelectionEntry.objects.get()
    assert entry.source == "student"
    assert entry.actor_id == user.pk

    # Out-of-range page rejected.
    resp = client.put(url, {"question_id": leaf.pk, "pages": [9]}, content_type="application/json")
    assert resp.status_code == 400

    # Resubmit: selections stay on attempt 1; the new active attempt starts empty.
    _upload(pdf, enrollment, data=EXAM_PDF_3PAGE + b"%two")
    resp = client.get(url)
    body = resp.json()
    assert body["attempt"] == 2
    assert body["selections"] == [
        {"question_id": leaf.pk, "title": "Problem 1", "points": "10.00", "pages": []}
    ]
    # Attempt 1's selection is preserved as history (staff view proves it).
    staff = User.objects.create_user(email="inst@example.com", password="pw")
    _staff(course, staff)
    client.force_login(staff)
    resp = client.get(_staff_url(course, pdf, version.submission, version))
    assert resp.status_code == 200
    assert resp.json()["selections"][0]["pages"] == [2, 1]


def test_learner_cannot_select_for_other_subject_or_after_deadline(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    user_a, enroll_a = _learner(course, connection, "f", "Fay")
    _user_b, enroll_b = _learner(course, connection, "g", "Gus")
    client.force_login(user_a)
    url = _learner_url(course, pdf)

    # Learner B uploads; learner A has no submission -> 404 on PUT.
    _upload(pdf, enroll_b)
    resp = client.put(url, {"question_id": leaf.pk, "pages": [1]}, content_type="application/json")
    assert resp.status_code == 404

    # A uploads, then deadline passes -> PUT frozen.
    _upload(pdf, enroll_a)
    services.update_pdf_assignment(
        pdf=pdf, due_at=timezone.now() - timedelta(hours=1), due_at_set=True
    )
    resp = client.put(url, {"question_id": leaf.pk, "pages": [1]}, content_type="application/json")
    assert resp.status_code == 400
    # GET still reports the frozen state honestly.
    resp = client.get(url)
    assert resp.json()["editable"] is False


def test_non_learner_and_non_member_get_404(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    _user, enrollment = _learner(course, connection, "h", "Hana")
    _upload(pdf, enrollment)
    outsider = User.objects.create_user(email="out@example.com", password="pw")
    client.force_login(outsider)
    assert client.get(_learner_url(course, pdf)).status_code == 404
    assert (
        client.put(
            _learner_url(course, pdf),
            {"question_id": leaf.pk, "pages": [1]},
            content_type="application/json",
        ).status_code
        == 404
    )


# --- API: staff ---


def test_staff_override_any_attempt_with_audit(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    _user, enrollment = _learner(course, connection, "i", "Ivy")
    v1 = _upload(pdf, enrollment)
    v2 = _upload(pdf, enrollment, data=EXAM_PDF_3PAGE + b"%two")
    submission = v2.submission

    instructor = User.objects.create_user(email="inst2@example.com", password="pw")
    _staff(course, instructor)
    client.force_login(instructor)

    # TA gets the same override rights (M5 broadening parity).
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    _staff(course, ta, role=CourseMember.Role.TA)
    client.force_login(ta)
    url = _staff_url(course, pdf, submission, v1)
    resp = client.put(
        url, {"question_id": leaf.pk, "pages": [1, 3]}, content_type="application/json"
    )
    assert resp.status_code == 200
    assert resp.json()["selections"][0]["pages"] == [1, 3]

    entry = PageSelectionEntry.objects.get(version=v1, question_id=leaf.pk)
    assert entry.source == "staff"
    assert entry.actor_id == ta.pk

    # Staff read of the active attempt too.
    resp = client.get(_staff_url(course, pdf, submission, v2))
    assert resp.status_code == 200
    assert resp.json()["selections"] == [
        {"question_id": leaf.pk, "title": "Problem 1", "points": "10.00", "pages": []}
    ]

    # A version from a different submission subject 404s.
    other = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-other",
        name="Other",
        points_possible=Decimal("5"),
    )
    other_pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=other)
    )
    _u2, enroll2 = _learner(course, connection, "j", "Jay")
    ov = _upload(other_pdf, enroll2)
    bad = client.put(
        _staff_url(course, pdf, ov.submission, ov),
        {"question_id": leaf.pk, "pages": [1]},
        content_type="application/json",
    )
    assert bad.status_code == 404


def test_staff_routes_hide_from_non_members(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    _user, enrollment = _learner(course, connection, "k", "Kim")
    version = _upload(pdf, enrollment)
    outsider = User.objects.create_user(email="out2@example.com", password="pw")
    client.force_login(outsider)
    url = _staff_url(course, pdf, version.submission, version)
    assert client.get(url).status_code == 404
    assert (
        client.put(
            url, {"question_id": 1, "pages": [1]}, content_type="application/json"
        ).status_code
        == 404
    )


def test_explicit_empty_selection_is_audited(
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    _user, enrollment = _learner(course, connection, "l", "Lou")
    actor = User.objects.create_user(email="staff3@example.com", password="pw")
    version = _upload(pdf, enrollment)

    # First write of [] creates the row AND an audit entry (explicit
    # "whole document" is a real choice, distinct from no row).
    selections.set_pages(
        pdf=pdf,
        version=version,
        question_id=leaf.pk,
        pages=[],
        actor=actor,
        source=PageSelectionEntry.Source.STAFF,
    )
    sel = QuestionPageSelection.objects.get(version=version, question=leaf)
    assert sel.pages == []
    entry = PageSelectionEntry.objects.get(version=version, question_id=leaf.pk)
    assert entry.before is None
    assert entry.after == []

    # Select then clear: audit preserves the previous non-empty pages.
    selections.set_pages(
        pdf=pdf, version=version, question_id=leaf.pk, pages=[1, 2], actor=actor, source="staff"
    )
    selections.set_pages(
        pdf=pdf, version=version, question_id=leaf.pk, pages=[], actor=actor, source="staff"
    )
    entries = list(
        PageSelectionEntry.objects.filter(version=version, question_id=leaf.pk).order_by("id")
    )
    assert [e.before for e in entries] == [None, [], [1, 2]]
    assert [e.after for e in entries] == [[], [1, 2], []]


def test_audit_survives_question_deletion(
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    """Outline cleanup must not erase the append-only audit (ADR 0074)."""
    from apps.assignments import services as assignment_services

    _user, enrollment = _learner(course, connection, "m", "Meg")
    actor = User.objects.create_user(email="staff4@example.com", password="pw")
    version = _upload(pdf, enrollment)
    selections.set_pages(
        pdf=pdf, version=version, question_id=leaf.pk, pages=[1], actor=actor, source="staff"
    )
    assignment_services.delete_question(question=leaf)
    entry = PageSelectionEntry.objects.get(version=version, question_id=leaf.pk)
    assert entry.question_title == "Problem 1"
    assert entry.after == [1]
    # The current-state row cascades with its question; the audit does not.
    assert not QuestionPageSelection.objects.filter(version=version).exists()


def test_group_member_edits_shared_attempt(
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    connection: LmsConnection,
) -> None:
    """Any current group member may select on the shared active attempt."""
    from apps.pdfassignments import groups

    grouped = services.update_pdf_assignment(
        pdf=pdf,
        group_submissions=True,
        group_submissions_set=True,
        group_max_size=3,
        group_max_size_set=True,
    )
    _ua, enroll_a = _learner(course, connection, "n", "Nia")
    user_b, enroll_b = _learner(course, connection, "o", "Omar")
    groups.staff_create_group(pdf=grouped, member_enrollment_ids=[enroll_a.pk, enroll_b.pk])
    version = _upload(grouped, enroll_a)

    selections.set_pages(
        pdf=grouped,
        version=version,
        question_id=leaf.pk,
        pages=[2],
        actor=user_b,
        source=PageSelectionEntry.Source.STUDENT,
        enrollment=enroll_b,
    )
    assert QuestionPageSelection.objects.get(version=version, question=leaf).pages == [2]
    entry = PageSelectionEntry.objects.get(version=version, question_id=leaf.pk)
    assert entry.source == "student"
    assert entry.actor_id == user_b.pk
