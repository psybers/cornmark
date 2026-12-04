"""ADR 0114 PDF-assignment extension tests.

Covers instructor-only management API, target/grant validation, and
submission-window enforcement for extended due dates.
"""

import json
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
from apps.courses.models import Course, CourseMember
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.pdfassignments import extensions, groups, services, uploads
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentExtension,
    PdfAssignmentGroup,
    PdfAssignmentGroupMember,
)

BASE = "/api/v1/courses/{course}/pdf-assignment-extensions"
LEARNER_BASE = "/api/v1/learner/courses/{course}/pdf-assignments"


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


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
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://exts.fake.invalid",
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ps1",
        name="Problem Set 1",
        points_possible=Decimal("10"),
        due_at=timezone.now() + timedelta(days=7),
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    return services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=assignment)
    )


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


def _learner(
    course: Course, connection: LmsConnection, tag: str, name: str
) -> tuple[User, Enrollment]:
    student = Student.objects.create(connection=connection, provider_user_id=f"s-{tag}", name=name)
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=name)
    return user, enrollment


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _url(course: Course, suffix: str = "") -> str:
    return f"{BASE.format(course=course.pk)}/{suffix}"


def _future_due(**kwargs: Any) -> str:
    return (timezone.now() + timedelta(days=14)).isoformat()


# --- management API ---------------------------------------------------------


def test_list_requires_staff(
    course: Course, members: None, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    staff = _client(User.objects.get(email="instructor@example.com"))
    assert staff.get(_url(course)).status_code == 200
    learner_user, _e = _learner(course, connection, "l1", "Lea")
    assert _client(learner_user).get(_url(course)).status_code == 404
    assert (
        _client(User.objects.create_user(email="o@example.com", password="pw"))
        .get(_url(course))
        .status_code
        == 404
    )


def test_create_update_delete_extension(
    course: Course, members: None, instructor: User, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _user, enrollment = _learner(course, connection, "s1", "Sam")
    staff = _client(instructor)
    due = _future_due()
    resp = staff.post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": due,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    ext_id = body["id"]
    assert body["pdf_assignment_id"] == pdf.pk
    assert body["target"]["type"] == "student"
    assert body["target"]["id"] == enrollment.pk
    assert body["effective_due_at"] is not None

    # Duplicate target -> conflict.
    resp = staff.post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": due,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 409

    # PATCH moves the deadline.
    new_due = (timezone.now() + timedelta(days=21)).isoformat()
    resp = staff.patch(
        _url(course, f"{ext_id}/"),
        data=json.dumps({"extended_due_at": new_due}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["extended_due_at"].startswith(new_due[:10])

    # PATCH validates a *changed* value: not-later-than-base and past -> 400.
    base_due = pdf.effective_window()[1]
    assert base_due is not None
    for bad in (
        (base_due - timedelta(days=1)).isoformat(),
        (timezone.now() - timedelta(hours=1)).isoformat(),
    ):
        resp = staff.patch(
            _url(course, f"{ext_id}/"),
            data=json.dumps({"extended_due_at": bad}),
            content_type="application/json",
        )
        assert resp.status_code == 400, bad
    # Re-sending the unchanged value is a no-op validation-wise.
    resp = staff.patch(
        _url(course, f"{ext_id}/"),
        data=json.dumps({"extended_due_at": new_due}),
        content_type="application/json",
    )
    assert resp.status_code == 200

    resp = staff.delete(_url(course, f"{ext_id}/"))
    assert resp.status_code == 204
    assert not PdfAssignmentExtension.objects.filter(pk=ext_id).exists()


def test_only_instructors_write(
    course: Course,
    members: None,
    instructor: User,
    ta: User,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    _user, enrollment = _learner(course, connection, "s2", "Sid")
    resp = _client(ta).post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 403
    # TA can still list and read detail.
    assert _client(ta).get(_url(course)).status_code == 200

    # TA cannot PATCH or DELETE an existing extension.
    resp = _client(instructor).post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    ext_id = resp.json()["id"]
    ta_client = _client(ta)
    assert (
        ta_client.patch(
            _url(course, f"{ext_id}/"),
            data=json.dumps({"extended_due_at": _future_due()}),
            content_type="application/json",
        ).status_code
        == 403
    )
    assert ta_client.delete(_url(course, f"{ext_id}/")).status_code == 403
    assert PdfAssignmentExtension.objects.filter(pk=ext_id).exists()


def test_create_validates_grant(
    course: Course, members: None, instructor: User, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _user, enrollment = _learner(course, connection, "s3", "Sal")
    staff = _client(instructor)
    base_due = pdf.effective_window()[1]
    assert base_due is not None

    def post(**over: Any) -> Any:
        payload: dict[str, Any] = {
            "pdf_assignment_id": pdf.pk,
            "target_type": "student",
            "target_id": enrollment.pk,
            "extended_due_at": _future_due(),
        }
        payload.update(over)
        return staff.post(_url(course), data=json.dumps(payload), content_type="application/json")

    # Missing extended_due_at -> 400.
    assert post(extended_due_at=None).status_code == 400
    # Not later than the assignment due -> 400.
    assert post(extended_due_at=(base_due - timedelta(days=1)).isoformat()).status_code == 400
    # In the past -> 400.
    assert (
        post(extended_due_at=(timezone.now() - timedelta(hours=1)).isoformat()).status_code == 400
    )
    # Unknown target type / target -> 400.
    assert post(target_type="group", target_id=9999).status_code == 400
    assert post(target_type="bogus").status_code == 400
    # Unknown pdf -> 404.
    assert post(pdf_assignment_id=999999).status_code == 404


def test_assignment_without_due_rejects_extension(
    course: Course, members: None, instructor: User, connection: LmsConnection
) -> None:
    no_due_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-nodue",
        name="No Due",
        points_possible=Decimal("10"),
    )
    pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=no_due_assignment)
    )
    _user, enrollment = _learner(course, connection, "s4", "Nia")
    resp = _client(instructor).post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_group_target_and_learner_alias(
    course: Course, members: None, instructor: User, connection: LmsConnection
) -> None:
    """Group submissions on -> ``learner`` resolves to the member's group."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-psg",
        name="Grouped PS",
        points_possible=Decimal("10"),
        due_at=timezone.now() + timedelta(days=7),
    )
    pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course, assignment=assignment, group_submissions=True, group_max_size=3
        )
    )
    _u1, e1 = _learner(course, connection, "g1", "Gail")
    _u2, e2 = _learner(course, connection, "g2", "Gus")
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    PdfAssignmentGroupMember.objects.create(group=group, pdf_assignment=pdf, enrollment=e1)
    PdfAssignmentGroupMember.objects.create(group=group, pdf_assignment=pdf, enrollment=e2)

    staff = _client(instructor)
    resp = staff.post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "learner",
                "target_id": e1.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["target"]["type"] == "group"
    assert body["target"]["id"] == group.pk
    ext = PdfAssignmentExtension.objects.get(pk=body["id"])
    assert ext.group_id == group.pk and ext.enrollment_id is None


# --- enforcement ------------------------------------------------------------


def test_extended_due_allows_upload_past_base_due(
    private_root: Path, course: Course, members: None, instructor: User, connection: LmsConnection
) -> None:
    """After the assignment due passes, only extended learners can upload."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ps2",
        name="PS 2",
        points_possible=Decimal("10"),
        due_at=timezone.now() - timedelta(hours=1),  # already past
    )
    pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=assignment)
    )
    _u1, extended = _learner(course, connection, "x1", "Xan")
    _u2, plain = _learner(course, connection, "x2", "Xen")

    # Without an extension the window is closed for everyone.
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(pdf=pdf, enrollment=plain, data=EXAM_PDF_3PAGE, filename="p.pdf")

    staff = _client(instructor)
    resp = staff.post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "student",
                "target_id": extended.pk,
                "extended_due_at": (timezone.now() + timedelta(hours=2)).isoformat(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()

    _version, created = uploads.submit_pdf(
        pdf=pdf, enrollment=extended, data=EXAM_PDF_3PAGE, filename="x.pdf"
    )
    assert created is True
    # The other learner is still frozen.
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(pdf=pdf, enrollment=plain, data=EXAM_PDF_3PAGE, filename="p.pdf")


def test_group_extension_covers_members_individual_does_not(
    private_root: Path, course: Course, members: None, instructor: User, connection: LmsConnection
) -> None:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ps3",
        name="PS 3",
        points_possible=Decimal("10"),
        due_at=timezone.now() - timedelta(hours=1),
    )
    pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course, assignment=assignment, group_submissions=True, group_max_size=3
        )
    )
    _u1, e1 = _learner(course, connection, "y1", "Yara")
    _u2, e2 = _learner(course, connection, "y2", "Yusuf")
    group = groups.group_for(pdf, e1)  # None yet
    assert group is None
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    PdfAssignmentGroupMember.objects.create(group=group, pdf_assignment=pdf, enrollment=e1)
    PdfAssignmentGroupMember.objects.create(group=group, pdf_assignment=pdf, enrollment=e2)

    staff = _client(instructor)
    due = (timezone.now() + timedelta(hours=2)).isoformat()
    # An *individual* extension on a grouped learner does not apply —
    # the group is the submission scope.
    resp = staff.post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "student",
                "target_id": e1.pk,
                "extended_due_at": due,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(pdf=pdf, enrollment=e1, data=EXAM_PDF_3PAGE, filename="g.pdf")

    # Grant the group instead; both members upload through the shared
    # group submission.
    staff.delete(_url(course, str(resp.json()["id"])))
    resp = staff.post(
        _url(course),
        data=json.dumps(
            {
                "pdf_assignment_id": pdf.pk,
                "target_type": "group",
                "target_id": group.pk,
                "extended_due_at": due,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()
    _version, created = uploads.submit_pdf(
        pdf=pdf, enrollment=e1, data=EXAM_PDF_3PAGE, filename="g.pdf"
    )
    assert created is True


def test_learner_document_shows_extended_due(
    private_root: Path, course: Course, members: None, instructor: User, connection: LmsConnection
) -> None:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ps4",
        name="PS 4",
        points_possible=Decimal("10"),
        due_at=timezone.now() - timedelta(hours=1),
    )
    pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=assignment)
    )
    _user, enrollment = _learner(course, connection, "z1", "Zed")
    extended_due = timezone.now() + timedelta(hours=3)
    extensions.create_extension(
        pdf=pdf,
        target_type="student",
        target_id=enrollment.pk,
        extended_due_at=extended_due,
        actor=instructor,
    )
    doc = uploads.learner_assignment_document(
        pdf, None, extension=extensions.extension_for_learner(pdf, enrollment)
    )
    assert doc["effective_due_at"] is not None
    assert doc["can_upload"] is True
    # A learner without the grant still sees the base (past) due.
    _u2, other = _learner(course, connection, "z2", "Zoe")
    doc2 = uploads.learner_assignment_document(pdf, None)
    assert doc2["can_upload"] is False
    assert services.submission_window_open(pdf, enrollment=other) is False
    assert services.submission_window_open(pdf, enrollment=enrollment) is True
