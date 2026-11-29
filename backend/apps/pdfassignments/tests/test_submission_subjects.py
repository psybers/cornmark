"""P20-03 submission-subject schema tests (ADR 0073).

Covers the exactly-one-subject check constraint, per-kind partial
unique constraints, ``student_upload`` source type with nullable
provider ids, group ``display_name`` labels under anonymous grading,
and newest-wins active-version semantics for student uploads.
"""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.pdfassignments import groups, services
from apps.pdfassignments.models import PdfAssignment, PdfAssignmentGroup


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://subjects.fake.invalid",
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-subj",
        name="Problem Set 1",
        points_possible=Decimal("10"),
    )


def _enrollment(course: Course, connection: LmsConnection, tag: str) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id=f"s-{tag}", name=f"Student {tag}"
    )
    return Enrollment.objects.create(course=course, student=student)


def _group_pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    return services.create_pdf_assignment(
        course=course, assignment=assignment, group_submissions=True, group_max_size=3
    )


# --- schema constraints ---


def test_submission_requires_exactly_one_subject(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    enrollment = _enrollment(course, connection, "a")
    with pytest.raises(IntegrityError), transaction.atomic():
        Submission.objects.create(assignment=assignment)
    pdf = _group_pdf(course, assignment)
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    with pytest.raises(IntegrityError), transaction.atomic():
        Submission.objects.create(
            assignment=assignment, enrollment=enrollment, submission_group=group
        )


def test_per_subject_uniqueness(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    enrollment = _enrollment(course, connection, "b")
    Submission.objects.create(assignment=assignment, enrollment=enrollment)
    with pytest.raises(IntegrityError), transaction.atomic():
        Submission.objects.create(assignment=assignment, enrollment=enrollment)
    # Group submissions need their own assignment: an existing submission
    # makes the assignment ineligible for a new PdfAssignment profile.
    group_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-subj-group",
        name="Problem Set 1 (group)",
        points_possible=Decimal("10"),
    )
    pdf = _group_pdf(course, group_assignment)
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    Submission.objects.create(assignment=group_assignment, submission_group=group)
    with pytest.raises(IntegrityError), transaction.atomic():
        Submission.objects.create(assignment=group_assignment, submission_group=group)
    # A second group on the same assignment gets its own row.
    other = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    Submission.objects.create(assignment=group_assignment, submission_group=other)
    assert Submission.objects.filter(assignment=group_assignment).count() == 2


def test_student_upload_version_nullable_provider_id(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    enrollment = _enrollment(course, connection, "c")
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    v1 = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
        provider_submission_id=None,
    )
    SubmissionVersion.objects.create(
        submission=submission,
        attempt=2,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
        provider_submission_id="cm-upload-2",
    )
    assert v1.provider_submission_id is None
    assert SubmissionVersion.objects.filter(submission=submission).count() == 2


def test_student_upload_newest_version_auto_active(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    """Last-submission-wins: no pending_replacement is ever set for
    student uploads, so the newest non-superseded version is active."""
    from apps.grading import services as grading_services

    enrollment = _enrollment(course, connection, "d")
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    )
    newest = SubmissionVersion.objects.create(
        submission=submission,
        attempt=2,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    )
    assert submission.pending_replacement is False
    assert grading_services.active_version(submission) == newest


# --- display_name ---


def test_display_name_individual_and_group(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    enrollment = _enrollment(course, connection, "e")
    individual = Submission.objects.create(assignment=assignment, enrollment=enrollment)
    assert individual.display_name == enrollment.student.name

    # A separate assignment: an existing submission blocks PdfAssignment
    # creation on the same assignment.
    group_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-subj-grp-e",
        name="Problem Set 1 (group)",
        points_possible=Decimal("10"),
    )
    pdf = _group_pdf(course, group_assignment)
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    grouped = Submission.objects.create(assignment=group_assignment, submission_group=group)
    assert grouped.display_name == f"Group {group.pk}"
    assert "Student" not in grouped.display_name


def test_display_name_anonymous_grading(
    course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    enrollment = _enrollment(course, connection, "f")
    individual = Submission.objects.create(assignment=assignment, enrollment=enrollment)
    assert individual.display_name == enrollment.anon_id
    assert individual.display_name != enrollment.student.name

    group_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-subj-grp-f",
        name="Problem Set 1 (group)",
        points_possible=Decimal("10"),
    )
    pdf = _group_pdf(course, group_assignment)
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    grouped = Submission.objects.create(assignment=group_assignment, submission_group=group)
    # The group label is stable and reveals no member identity.
    assert grouped.display_name == f"Group {group.pk}"


# --- group submission lifecycle ---


def test_group_creation_creates_submission_row(
    course: Course,
    pdf_and_assignment: tuple[PdfAssignment, Assignment],
    connection: LmsConnection,
) -> None:
    pdf, _assignment = pdf_and_assignment
    _ua, enroll_a = _learner(course, connection, "g", "Gus")
    _ub, enroll_b = _learner(course, connection, "h", "Hal")
    doc = groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk, enroll_b.pk])
    group = PdfAssignmentGroup.objects.get(pk=doc["group"]["id"])
    submission = Submission.objects.get(assignment=pdf.assignment, submission_group=group)
    assert submission.state == Submission.State.MISSING
    assert submission.enrollment_id is None


def _learner(
    course: Course, connection: LmsConnection, tag: str, name: str
) -> tuple[User, Enrollment]:
    student = Student.objects.create(connection=connection, provider_user_id=f"s-{tag}", name=name)
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=name)
    return user, enrollment


@pytest.fixture
def pdf_and_assignment(course: Course) -> tuple[PdfAssignment, Assignment]:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-grp",
        name="Group PS",
        points_possible=Decimal("10"),
    )
    pdf = services.create_pdf_assignment(
        course=course, assignment=assignment, group_submissions=True, group_max_size=3
    )
    return pdf, assignment


def test_group_delete_blocked_by_versions_and_allowed_when_missing(
    course: Course,
    pdf_and_assignment: tuple[PdfAssignment, Assignment],
    connection: LmsConnection,
) -> None:
    pdf, _assignment = pdf_and_assignment
    _ua, enroll_a = _learner(course, connection, "i", "Ivy")
    doc = groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk])
    group = PdfAssignmentGroup.objects.get(pk=doc["group"]["id"])
    submission = Submission.objects.get(assignment=pdf.assignment, submission_group=group)
    # A missing-only submission does not block cleanup.
    groups.staff_delete_group(pdf=pdf, group=group)
    assert not PdfAssignmentGroup.objects.filter(pk=group.pk).exists()
    assert not Submission.objects.filter(pk=submission.pk).exists()

    doc = groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk])
    group = PdfAssignmentGroup.objects.get(pk=doc["group"]["id"])
    submission = Submission.objects.get(assignment=pdf.assignment, submission_group=group)
    SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    )
    from rest_framework import exceptions

    with pytest.raises(exceptions.ValidationError):
        groups.staff_delete_group(pdf=pdf, group=group)
    assert PdfAssignmentGroup.objects.filter(pk=group.pk).exists()


def test_staff_set_members_heals_missing_group_submission(
    course: Course,
    pdf_and_assignment: tuple[PdfAssignment, Assignment],
    connection: LmsConnection,
) -> None:
    """Groups created before Submission rows existed get one on the next
    membership mutation (idempotent heal)."""
    pdf, _assignment = pdf_and_assignment
    _ua, enroll_a = _learner(course, connection, "j", "Jade")
    doc = groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk])
    group = PdfAssignmentGroup.objects.get(pk=doc["group"]["id"])
    Submission.objects.filter(submission_group=group).delete()
    assert not Submission.objects.filter(submission_group=group).exists()

    groups.staff_set_members(pdf=pdf, group=group, member_enrollment_ids=[enroll_a.pk])
    assert Submission.objects.filter(submission_group=group).exists()


def test_group_membership_rejects_learner_with_individual_work(
    course: Course,
    pdf_and_assignment: tuple[PdfAssignment, Assignment],
    connection: LmsConnection,
) -> None:
    """Exactly-one-accounting (ADR 0073): a learner with individual
    submission versions cannot join a group on the same assignment."""
    from config.exceptions import ConflictError

    pdf, _assignment = pdf_and_assignment
    user_a, enroll_a = _learner(course, connection, "k", "Kate")
    _ub, enroll_b = _learner(course, connection, "l", "Liam")
    # enroll_b already has individual submission work on this assignment.
    individual = Submission.objects.create(
        assignment=pdf.assignment, enrollment=enroll_b, state=Submission.State.SUBMITTED
    )
    SubmissionVersion.objects.create(
        submission=individual,
        attempt=1,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    )
    with pytest.raises(ConflictError):
        groups.learner_add_member(
            pdf=pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_b.pk
        )
    with pytest.raises(ConflictError):
        groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk, enroll_b.pk])
    # A version-less individual row does not block.
    other_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ind-missing",
        name="Individual PS",
        points_possible=Decimal("10"),
    )
    individual_pdf = services.create_pdf_assignment(
        course=course, assignment=other_assignment, group_submissions=True, group_max_size=3
    )
    Submission.objects.create(
        assignment=other_assignment, enrollment=enroll_b, state=Submission.State.MISSING
    )
    doc = groups.staff_create_group(
        pdf=individual_pdf, member_enrollment_ids=[enroll_a.pk, enroll_b.pk]
    )
    assert doc["group"] is not None
