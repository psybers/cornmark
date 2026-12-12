"""P20-02 PDF-assignment group tests (ADR 0073/0064 parity).

Covers membership constraints, learner/staff service rules, API
authorization, and PostgreSQL concurrency on simultaneous membership
mutations.
"""

import threading
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.db import IntegrityError, transaction
from django.db import connection as db_connection
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student, Submission
from apps.pdfassignments import groups, services
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentGroup,
    PdfAssignmentGroupMember,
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
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pg1",
        name="Problem Set 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://pdfgroups.fake.invalid",
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    # Learner group endpoints require the published state (ADR 0098).
    return services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course, assignment=assignment, group_submissions=True, group_max_size=3
        )
    )


def _learner(
    course: Course, connection: LmsConnection, tag: str, name: str
) -> tuple[User, Enrollment]:
    student = Student.objects.create(connection=connection, provider_user_id=f"s-{tag}", name=name)
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=name)
    return user, enrollment


def _staff_group_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{BASE.format(course=course.pk)}/{pdf.pk}/groups/"


def _learner_group_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{LEARNER_BASE.format(course=course.pk)}/{pdf.pk}/group/"


# --- service: membership rules ---


def test_learner_add_creates_group_and_bumps_results_revision(
    course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    user_a, enroll_a = _learner(course, connection, "a", "Alice")
    _user_b, enroll_b = _learner(course, connection, "b", "Bob")
    results_revision = pdf.results_revision
    revision = pdf.revision
    doc = groups.learner_add_member(
        pdf=pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_b.pk
    )
    assert doc["group"] is not None
    assert {m["enrollment_id"] for m in doc["group"]["members"]} == {enroll_a.pk, enroll_b.pk}
    pdf.refresh_from_db()
    assert pdf.results_revision == results_revision + 1
    assert pdf.revision == revision
    assert groups.group_for(pdf, enroll_a) is not None
    assert groups.group_for(pdf, enroll_b) is not None


def test_group_disabled_rejects_mutations(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    solo = services.create_pdf_assignment(course=course, assignment=assignment)
    _user, enroll = _learner(course, connection, "c", "Carol")
    with pytest.raises(exceptions.NotFound):
        groups.learner_add_member(
            pdf=solo, enrollment=enroll, actor=_user, target_enrollment_id=enroll.pk
        )


def test_add_rejects_self_and_already_grouped(
    course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    user_a, enroll_a = _learner(course, connection, "d", "Dan")
    _user_b, enroll_b = _learner(course, connection, "e", "Eve")
    with pytest.raises(exceptions.ValidationError):
        groups.learner_add_member(
            pdf=pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_a.pk
        )
    groups.learner_add_member(
        pdf=pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_b.pk
    )
    _user_c, enroll_c = _learner(course, connection, "f", "Fay")
    # enroll_c is free; adding enroll_b (already grouped) conflicts.
    with pytest.raises(ConflictError):
        groups.learner_add_member(
            pdf=pdf, enrollment=enroll_c, actor=_user_c, target_enrollment_id=enroll_b.pk
        )


def test_group_max_size_enforced(
    course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    user_a, enroll_a = _learner(course, connection, "g", "Gus")
    _ub, enroll_b = _learner(course, connection, "h", "Hal")
    _uc, enroll_c = _learner(course, connection, "i", "Ivy")
    groups.learner_add_member(
        pdf=pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_b.pk
    )
    # max_size=3: a third member fits, a fourth does not.
    groups.learner_add_member(
        pdf=pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_c.pk
    )
    _ud, enroll_d = _learner(course, connection, "j", "Jo")
    with pytest.raises(exceptions.ValidationError):
        groups.learner_add_member(
            pdf=pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_d.pk
        )


def test_learner_remove_member_rules(
    course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    user_a, enroll_a = _learner(course, connection, "k", "Kim")
    _ub, enroll_b = _learner(course, connection, "l", "Lou")
    groups.learner_add_member(
        pdf=pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_b.pk
    )
    group = groups.group_for(pdf, enroll_a)
    assert group is not None
    with pytest.raises(exceptions.ValidationError):
        groups.learner_remove_member(pdf=pdf, enrollment=enroll_a, target_enrollment_id=enroll_a.pk)
    with pytest.raises(exceptions.NotFound):
        groups.learner_remove_member(pdf=pdf, enrollment=enroll_a, target_enrollment_id=999999)
    doc = groups.learner_remove_member(
        pdf=pdf, enrollment=enroll_a, target_enrollment_id=enroll_b.pk
    )
    assert doc["group"] is not None
    assert [m["enrollment_id"] for m in doc["group"]["members"]] == [enroll_a.pk]
    # Removed member no longer resolves a group.
    assert groups.group_for(pdf, enroll_b) is None
    assert PdfAssignmentGroupMember.objects.filter(group=group).count() == 1


def test_unique_constraints_enforced(pdf: PdfAssignment, connection: LmsConnection) -> None:
    _ua, enroll_a = _learner(pdf.course, connection, "m", "Max")
    _ub, enroll_b = _learner(pdf.course, connection, "n", "Nia")
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    PdfAssignmentGroupMember.objects.create(group=group, pdf_assignment=pdf, enrollment=enroll_a)
    with pytest.raises(IntegrityError), transaction.atomic():
        PdfAssignmentGroupMember.objects.create(
            group=group, pdf_assignment=pdf, enrollment=enroll_a
        )
    other = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    PdfAssignmentGroupMember.objects.create(group=other, pdf_assignment=pdf, enrollment=enroll_b)
    with pytest.raises(IntegrityError), transaction.atomic():
        # One group per learner per assignment, across groups.
        PdfAssignmentGroupMember.objects.create(
            group=group, pdf_assignment=pdf, enrollment=enroll_b
        )


# --- service: staff paths ---


def test_staff_create_set_delete_group(
    course: Course, pdf: PdfAssignment, connection: LmsConnection, owner: User
) -> None:
    _ua, enroll_a = _learner(course, connection, "o", "Ola")
    _ub, enroll_b = _learner(course, connection, "p", "Pat")
    doc = groups.staff_create_group(
        pdf=pdf, member_enrollment_ids=[enroll_a.pk, enroll_b.pk], actor=owner
    )
    group_id = doc["group"]["id"]
    assert len(doc["group"]["members"]) == 2
    # Replacing the roster with a single member works.
    doc = groups.staff_set_members(
        pdf=pdf,
        group=PdfAssignmentGroup.objects.get(pk=group_id),
        member_enrollment_ids=[enroll_a.pk],
    )
    assert [m["enrollment_id"] for m in doc["group"]["members"]] == [enroll_a.pk]
    groups.staff_delete_group(pdf=pdf, group=PdfAssignmentGroup.objects.get(pk=group_id))
    assert not PdfAssignmentGroup.objects.filter(pk=group_id).exists()


def test_placeholder_group_submission_does_not_block_pdf_delete(
    course: Course, pdf: PdfAssignment, assignment: Assignment, connection: LmsConnection
) -> None:
    """Group creation writes a version-less ``missing`` Submission row;
    that bookkeeping must not pin the profile or break the group cascade."""
    _ua, enroll_a = _learner(course, connection, "w", "Wren")
    groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk])
    placeholder = assignment.submissions.get()
    assert placeholder.state == "missing" and placeholder.versions.count() == 0
    services.delete_pdf_assignment(pdf=pdf)
    assert not PdfAssignment.objects.filter(pk=pdf.pk).exists()
    assert not Submission.objects.filter(pk=placeholder.pk).exists()
    assignment.refresh_from_db()
    assert assignment.ingestion_mode == "lms_submissions"


def test_staff_set_members_rejects_conflicts_and_oversize(
    course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _ua, enroll_a = _learner(course, connection, "q", "Quinn")
    _ub, enroll_b = _learner(course, connection, "r", "Rae")
    _uc, enroll_c = _learner(course, connection, "s", "Sam")
    _ud, enroll_d = _learner(course, connection, "t", "Tess")
    first = groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk, enroll_b.pk])
    second = groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_c.pk])
    group2 = PdfAssignmentGroup.objects.get(pk=second["group"]["id"])
    # Moving enroll_a (in group 1) into group 2 conflicts.
    with pytest.raises(ConflictError):
        groups.staff_set_members(
            pdf=pdf, group=group2, member_enrollment_ids=[enroll_a.pk, enroll_c.pk]
        )
    # max_size=3 allows at most 3 members.
    with pytest.raises(exceptions.ValidationError):
        groups.staff_set_members(
            pdf=pdf,
            group=group2,
            member_enrollment_ids=[enroll_c.pk, enroll_d.pk, enroll_a.pk, enroll_b.pk],
        )
    # Unknown/inactive enrollments rejected.
    with pytest.raises(exceptions.ValidationError):
        groups.staff_set_members(pdf=pdf, group=group2, member_enrollment_ids=[999999])
    assert first["group"]["id"] != second["group"]["id"]


def test_staff_groups_document_lists_ungrouped(
    course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _ua, enroll_a = _learner(course, connection, "u", "Uma")
    _ub, enroll_b = _learner(course, connection, "v", "Vic")
    groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk])
    doc = groups.staff_groups_document(pdf)
    by_id = {s["enrollment_id"]: s for s in doc["students"]}
    assert by_id[enroll_a.pk]["group_id"] is not None
    assert by_id[enroll_b.pk]["group_id"] is None
    assert len(doc["groups"]) == 1


def test_learner_group_document_candidates(
    course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _ua, enroll_a = _learner(course, connection, "w", "Wes")
    _ub, enroll_b = _learner(course, connection, "x", "Xan")
    doc = groups.learner_group_document(pdf, enroll_a)
    assert doc["enabled"] is True
    assert doc["group_max_size"] == 3
    assert {c["enrollment_id"] for c in doc["candidates"]} == {enroll_b.pk}


# --- API: authorization matrix ---


def test_learner_group_api_flow(
    client: Client, course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    user_a, enroll_a = _learner(course, connection, "y", "Yara")
    _ub, enroll_b = _learner(course, connection, "z", "Zed")
    client.force_login(user_a)
    resp = client.get(_learner_group_url(course, pdf))
    assert resp.status_code == 200
    assert resp.json()["group"] is None
    resp = client.post(
        _learner_group_url(course, pdf) + "members/",
        {"enrollment_id": enroll_b.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert len(resp.json()["group"]["members"]) == 2
    resp = client.delete(f"{_learner_group_url(course, pdf)}members/{enroll_b.pk}/")
    assert resp.status_code == 200
    assert [m["enrollment_id"] for m in resp.json()["group"]["members"]] == [enroll_a.pk]


def test_group_upload_identifies_the_uploading_member(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    """A group member's upload names that member in the shared attempt
    history (``submitted_by_name``); the staff-on-behalf provenance stays
    anonymous to learners (ADR 0118)."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.lms.fixtures import EXAM_PDF_3PAGE
    from apps.lms.models import SubmissionVersion

    user_a, _enroll_a = _learner(course, connection, "gu-a", "Ann")
    user_b, enroll_b = _learner(course, connection, "gu-b", "Bo")
    client.force_login(user_a)
    resp = client.post(
        _learner_group_url(course, pdf) + "members/",
        {"enrollment_id": enroll_b.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content

    # Bo uploads for the group; Ann sees the shared attempt naming Bo.
    client.force_login(user_b)
    upload = SimpleUploadedFile("g.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")
    submission_url = f"{LEARNER_BASE.format(course=course.pk)}/{pdf.pk}/submission/"
    resp = client.post(submission_url, {"file": upload})
    assert resp.status_code == 201, resp.content
    row = SubmissionVersion.objects.get(pk=resp.json()["versions"][0]["id"])
    assert row.submitted_by_id == user_b.pk
    assert row.submitted_on_behalf is False

    client.force_login(user_a)
    resp = client.get(submission_url)
    assert resp.status_code == 200
    version = resp.json()["versions"][0]
    assert version["submitted_by_name"] == "Bo"
    assert version["submitted_on_behalf"] is False
    assert "submitted_by_email" not in version


def test_group_upload_detail_endpoint_never_leaks_login_emails(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    """The learner assignment-detail response embeds the same sanitized
    submission document as the dedicated submission endpoint: the
    uploading member's roster name is visible to their group, but no
    login email is ever present."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.lms.fixtures import EXAM_PDF_3PAGE

    user_a, _enroll_a = _learner(course, connection, "gd-a", "Ann")
    user_b, enroll_b = _learner(course, connection, "gd-b", "Bo")
    client.force_login(user_a)
    resp = client.post(
        _learner_group_url(course, pdf) + "members/",
        {"enrollment_id": enroll_b.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content

    client.force_login(user_b)
    upload = SimpleUploadedFile("g.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")
    submission_url = f"{LEARNER_BASE.format(course=course.pk)}/{pdf.pk}/submission/"
    resp = client.post(submission_url, {"file": upload})
    assert resp.status_code == 201, resp.content

    client.force_login(user_a)
    detail_url = f"{LEARNER_BASE.format(course=course.pk)}/{pdf.pk}/"
    resp = client.get(detail_url)
    assert resp.status_code == 200
    version = resp.json()["submission_detail"]["versions"][0]
    assert version["submitted_by_name"] == "Bo"
    assert "submitted_by_email" not in version
    assert user_b.email not in resp.content.decode()


def test_anonymous_grading_course_still_names_uploader_for_learners(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    """ADR 0065 hides real names from *staff* in anonymous-grading
    courses; learner-facing views keep them, so group members still see
    which member uploaded each attempt."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.lms.fixtures import EXAM_PDF_3PAGE

    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])

    user_a, _enroll_a = _learner(course, connection, "ag-a", "Ann")
    user_b, enroll_b = _learner(course, connection, "ag-b", "Bo")
    client.force_login(user_a)
    resp = client.post(
        _learner_group_url(course, pdf) + "members/",
        {"enrollment_id": enroll_b.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content

    client.force_login(user_b)
    upload = SimpleUploadedFile("g.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")
    submission_url = f"{LEARNER_BASE.format(course=course.pk)}/{pdf.pk}/submission/"
    resp = client.post(submission_url, {"file": upload})
    assert resp.status_code == 201, resp.content

    client.force_login(user_a)
    resp = client.get(submission_url)
    assert resp.status_code == 200
    assert resp.json()["versions"][0]["submitted_by_name"] == "Bo"


def test_group_api_denies_non_learners_and_staff_on_learner_routes(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
    owner: User,
) -> None:
    _ua, _enroll_a = _learner(course, connection, "aa", "Abe")
    outsider = User.objects.create_user(email="out@example.com", password="pw")
    client.force_login(outsider)
    assert client.get(_learner_group_url(course, pdf)).status_code == 404
    # Staff hold no approved learner link → also 404 on learner routes.
    CourseMember.objects.create(course=course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    client.force_login(owner)
    assert client.get(_learner_group_url(course, pdf)).status_code == 404
    # ...but staff reach the staff routes.
    assert client.get(_staff_group_url(course, pdf)).status_code == 200


def test_staff_group_api_flow(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
    owner: User,
) -> None:
    _ua, enroll_a = _learner(course, connection, "ab", "Bea")
    _ub, enroll_b = _learner(course, connection, "ac", "Cid")
    CourseMember.objects.create(course=course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    client.force_login(owner)
    resp = client.get(_staff_group_url(course, pdf))
    assert resp.status_code == 200
    assert resp.json()["groups"] == []
    resp = client.post(
        _staff_group_url(course, pdf),
        {"member_enrollment_ids": [enroll_a.pk, enroll_b.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    group_id = resp.json()["id"]
    resp = client.put(
        f"{_staff_group_url(course, pdf)}{group_id}/members/",
        {"member_enrollment_ids": [enroll_a.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert [m["enrollment_id"] for m in resp.json()["members"]] == [enroll_a.pk]
    resp = client.delete(f"{_staff_group_url(course, pdf)}{group_id}/")
    assert resp.status_code == 204
    # Learners cannot reach staff routes.
    user_a, _ = _learner(course, connection, "ad", "Dee")
    client.force_login(user_a)
    assert client.get(_staff_group_url(course, pdf)).status_code == 404


def test_staff_group_endpoints_ta_allowed(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    """TAs share the staff group surface (M5 broadening)."""
    _ua, enroll_a = _learner(course, connection, "ba", "Bea")
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    client.force_login(ta)
    resp = client.get(_staff_group_url(course, pdf))
    assert resp.status_code == 200
    resp = client.post(
        _staff_group_url(course, pdf),
        {"member_enrollment_ids": [enroll_a.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 201


def test_learner_remove_member_of_other_group_404(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    user_a, _enroll_a = _learner(course, connection, "bb", "Bo")
    _ub, enroll_b = _learner(course, connection, "bc", "Cy")
    _uc, enroll_c = _learner(course, connection, "bd", "Di")
    groups.learner_add_member(
        pdf=pdf, enrollment=enroll_b, actor=_ub, target_enrollment_id=enroll_c.pk
    )
    client.force_login(user_a)
    # enroll_c belongs to a different group → 404, not a cross-group remove.
    resp = client.delete(f"{_learner_group_url(course, pdf)}members/{enroll_c.pk}/")
    assert resp.status_code == 404
    # enroll_a has no group at all → also 404.
    resp = client.delete(f"{_learner_group_url(course, pdf)}members/{enroll_b.pk}/")
    assert resp.status_code == 404


def test_staff_group_from_other_pdf_assignment_404(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    assignment: Assignment,
    connection: LmsConnection,
    owner: User,
) -> None:
    other_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pg2",
        name="Problem Set 2",
        points_possible=Decimal("10"),
    )
    other_pdf = services.create_pdf_assignment(
        course=course, assignment=other_assignment, group_submissions=True, group_max_size=3
    )
    _ua, enroll_a = _learner(course, connection, "be", "Ed")
    doc = groups.staff_create_group(pdf=other_pdf, member_enrollment_ids=[enroll_a.pk])
    other_group_id = doc["group"]["id"]
    CourseMember.objects.create(course=course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    client.force_login(owner)
    # The group exists but belongs to a different pdf assignment.
    resp = client.put(
        f"{_staff_group_url(course, pdf)}{other_group_id}/members/",
        {"member_enrollment_ids": []},
        content_type="application/json",
    )
    assert resp.status_code == 404
    resp = client.delete(f"{_staff_group_url(course, pdf)}{other_group_id}/")
    assert resp.status_code == 404


def test_staff_delete_group_allowed_when_disabled(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    """Cleanup deletes stale groups even after group_submissions is off."""
    pdf = services.create_pdf_assignment(
        course=course, assignment=assignment, group_submissions=True, group_max_size=3
    )
    _ua, enroll_a = _learner(course, connection, "bf", "Fi")
    doc = groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk])
    group = PdfAssignmentGroup.objects.get(pk=doc["group"]["id"])
    services.update_pdf_assignment(pdf=pdf, group_submissions=False, group_submissions_set=True)
    groups.staff_delete_group(pdf=pdf, group=group)
    assert not PdfAssignmentGroup.objects.filter(pk=group.pk).exists()


def test_group_api_when_groups_disabled(
    client: Client, course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    """Reads report enabled=false; mutations 404 like the project pattern."""
    solo = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=assignment)
    )
    user_a, enroll_a = _learner(course, connection, "ae", "Eli")
    _ub, enroll_b = _learner(course, connection, "af", "Fay")
    client.force_login(user_a)
    resp = client.get(_learner_group_url(course, solo))
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False
    resp = client.post(
        _learner_group_url(course, solo) + "members/",
        {"enrollment_id": enroll_b.pk},
        content_type="application/json",
    )
    assert resp.status_code == 404
    # Staff group management is likewise unavailable while disabled.
    CourseMember.objects.create(course=course, user=user_a, role=CourseMember.Role.INSTRUCTOR)
    # user_a is both learner and staff here; staff route still 404s on
    # the disabled assignment.
    assert client.get(_staff_group_url(course, solo)).status_code == 200
    resp = client.post(
        _staff_group_url(course, solo),
        {"member_enrollment_ids": [enroll_a.pk]},
        content_type="application/json",
    )
    assert resp.status_code == 404


# --- PostgreSQL concurrency ---


@pytest.mark.django_db(transaction=True)
def test_concurrent_group_creates_serialize(
    course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    """Two learners adding each other concurrently: the pdf row lock
    serializes them so exactly one group forms."""
    user_a, enroll_a = _learner(course, connection, "af", "Fay")
    user_b, enroll_b = _learner(course, connection, "ag", "Gus")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker(user: User, own: Enrollment, target: int) -> None:
        try:
            barrier.wait(timeout=10)
            groups.learner_add_member(
                pdf=pdf, enrollment=own, actor=user, target_enrollment_id=target
            )
            outcomes.append("ok")
        except (ConflictError, exceptions.ValidationError, exceptions.NotFound):
            outcomes.append("rejected")
        except IntegrityError:
            outcomes.append("rejected")
        finally:
            db_connection.close()

    threads = [
        threading.Thread(target=worker, args=(user_a, enroll_a, enroll_b.pk)),
        threading.Thread(target=worker, args=(user_b, enroll_b, enroll_a.pk)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(outcomes) == ["ok", "rejected"]
    assert PdfAssignmentGroup.objects.filter(pdf_assignment=pdf).count() == 1
    assert PdfAssignmentGroupMember.objects.filter(pdf_assignment=pdf).count() == 2
