"""P20-01 PDF-assignment tests: profile invariants, effective window, API authz."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading.models import ExamGradeRelease
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.pdfassignments import services
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentGroup,
    PdfAssignmentGroupMember,
)
from apps.projects.models import CodeProject
from config.exceptions import ConflictError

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
        external_assignment_id="ext-pa1",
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


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    return services.create_pdf_assignment(course=course, assignment=assignment)


def _url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/"


def _detail(course: Course, pdf: PdfAssignment) -> str:
    return f"{_url(course)}{pdf.pk}/"


# --- service: creation and field validation ---


def test_create_links_assignment_and_sets_ingestion_mode(
    course: Course, assignment: Assignment
) -> None:
    pdf = services.create_pdf_assignment(course=course, assignment=assignment)
    assignment.refresh_from_db()
    assert pdf.assignment_id == assignment.pk
    assert pdf.course_id == course.pk
    assert assignment.ingestion_mode == "student_uploads"


def test_create_rejects_foreign_assignment(course: Course, assignment: Assignment) -> None:
    other_course = Course.objects.create(name="Other")
    with pytest.raises(exceptions.ValidationError):
        services.create_pdf_assignment(course=other_course, assignment=assignment)


def test_create_rejects_in_use_assignment(course: Course, assignment: Assignment) -> None:
    Question.objects.create(assignment=assignment, title="Q1", points=Decimal("5.00"))
    with pytest.raises(ConflictError):
        services.create_pdf_assignment(course=course, assignment=assignment)


def test_create_rejects_exam_template_assignment(course: Course, assignment: Assignment) -> None:
    from apps.exams.models import ExamTemplate

    ExamTemplate.objects.create(assignment=assignment)
    with pytest.raises(ConflictError):
        services.create_pdf_assignment(course=course, assignment=assignment)


def test_create_rejects_code_project_assignment(course: Course, assignment: Assignment) -> None:
    CodeProject.objects.create(course=course, assignment=assignment)
    with pytest.raises(ConflictError):
        services.create_pdf_assignment(course=course, assignment=assignment)


def test_create_rejects_submitted_assignment(course: Course, assignment: Assignment) -> None:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="o2@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://x.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="S")
    enrollment = Enrollment.objects.create(course=course, student=student)
    Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    with pytest.raises(ConflictError):
        services.create_pdf_assignment(course=course, assignment=assignment)


def test_create_rejects_uploaded_scans_assignment(course: Course, assignment: Assignment) -> None:
    assignment.ingestion_mode = "uploaded_scans"
    assignment.save(update_fields=["ingestion_mode"])
    with pytest.raises(ConflictError):
        services.create_pdf_assignment(course=course, assignment=assignment)


def test_create_duplicate_conflicts(
    course: Course, assignment: Assignment, pdf: PdfAssignment
) -> None:
    with pytest.raises(ConflictError):
        services.create_pdf_assignment(course=course, assignment=assignment)


def test_create_validates_schedule_and_groups(course: Course, assignment: Assignment) -> None:
    now = timezone.now()
    with pytest.raises(exceptions.ValidationError):
        services.create_pdf_assignment(
            course=course, assignment=assignment, open_at=now, due_at=now - timedelta(hours=1)
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_pdf_assignment(course=course, assignment=assignment, group_submissions=True)
    with pytest.raises(exceptions.ValidationError):
        services.create_pdf_assignment(
            course=course, assignment=assignment, group_submissions=True, group_max_size=1
        )


def test_effective_window_prefers_overrides(course: Course, assignment: Assignment) -> None:
    assignment.unlock_at = timezone.now() - timedelta(days=1)
    assignment.due_at = timezone.now() + timedelta(days=7)
    assignment.save(update_fields=["unlock_at", "due_at"])
    override_open = timezone.now() + timedelta(days=1)
    pdf = services.create_pdf_assignment(
        course=course, assignment=assignment, open_at=override_open
    )
    open_at, due_at = pdf.effective_window()
    assert open_at == override_open
    assert due_at == assignment.due_at  # due falls back to Canvas cache


def test_submission_window_open_boundaries(pdf: PdfAssignment) -> None:
    now = timezone.now()
    assert services.submission_window_open(pdf, now=now)
    pdf.due_at = now - timedelta(seconds=1)
    pdf.save(update_fields=["due_at"])
    assert not services.submission_window_open(pdf, now=now)
    pdf.due_at = None
    pdf.open_at = now + timedelta(seconds=1)
    pdf.save(update_fields=["due_at", "open_at"])
    assert not services.submission_window_open(pdf, now=now)
    pdf.open_at = now - timedelta(seconds=1)
    pdf.save(update_fields=["open_at"])
    assert services.submission_window_open(pdf, now=now)


# --- service: update / delete ---


def test_update_partial_and_cas(pdf: PdfAssignment) -> None:
    updated = services.update_pdf_assignment(
        pdf=pdf,
        expected_revision=pdf.revision,
        description="Do the problems.",
        description_set=True,
        group_submissions=True,
        group_submissions_set=True,
        group_max_size=3,
        group_max_size_set=True,
    )
    assert updated.revision == pdf.revision + 1
    assert updated.description == "Do the problems."
    assert updated.group_submissions and updated.group_max_size == 3
    with pytest.raises(ConflictError):
        services.update_pdf_assignment(
            pdf=pdf, expected_revision=pdf.revision, description="x", description_set=True
        )


def test_update_group_disable_keeps_max_size(pdf: PdfAssignment) -> None:
    services.update_pdf_assignment(
        pdf=pdf,
        group_submissions=True,
        group_submissions_set=True,
        group_max_size=4,
        group_max_size_set=True,
    )
    updated = services.update_pdf_assignment(
        pdf=pdf, group_submissions=False, group_submissions_set=True
    )
    assert not updated.group_submissions
    assert updated.group_max_size == 4


def test_delete_blocked_by_submission(
    course: Course, pdf: PdfAssignment, assignment: Assignment
) -> None:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="o3@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://y.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s2", name="S2")
    enrollment = Enrollment.objects.create(course=course, student=student)
    Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    with pytest.raises(ConflictError):
        services.delete_pdf_assignment(pdf=pdf)


def test_exam_template_rejected_on_pdf_assignment(
    course: Course, pdf: PdfAssignment, assignment: Assignment
) -> None:
    """Reverse exclusivity: an exam template cannot claim a pdf assignment."""
    from apps.exams import services as exam_services

    course.last_roster_sync_at = timezone.now()
    course.save(update_fields=["last_roster_sync_at"])
    with pytest.raises(exceptions.ValidationError):
        exam_services.create_template(
            assignment=assignment, actor=User.objects.create_user(email="a@x.com"), pdf_bytes=b""
        )


def test_code_project_rejected_on_pdf_assignment(
    course: Course, pdf: PdfAssignment, assignment: Assignment
) -> None:
    from apps.projects import services as project_services

    with pytest.raises(ConflictError):
        project_services.create_project(course=course, assignment=assignment)


def test_exam_duplicate_rejected_on_pdf_assignment(
    course: Course, pdf: PdfAssignment, assignment: Assignment
) -> None:
    """Exam duplication cannot target a pdf assignment."""
    from apps.exams import services as exam_services

    source = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-src",
        name="Source exam",
        points_possible=Decimal("10"),
    )
    Question.objects.create(assignment=source, title="Q1", points=Decimal("5.00"))
    with pytest.raises(ConflictError):
        exam_services.duplicate_exam(
            source_assignment=source,
            target_assignment=assignment,
            actor=User.objects.create_user(email="a2@x.com"),
        )


def test_delete_reverts_ingestion_mode(
    course: Course, pdf: PdfAssignment, assignment: Assignment
) -> None:
    services.delete_pdf_assignment(pdf=pdf)
    assignment.refresh_from_db()
    assert assignment.ingestion_mode == "lms_submissions"
    assert not PdfAssignment.objects.filter(pk=pdf.pk).exists()


# --- API: authorization and documents ---


def test_list_requires_membership(
    client: Client, course: Course, pdf: PdfAssignment, outsider: User
) -> None:
    client.force_login(outsider)
    assert client.get(_url(course)).status_code == 404


def test_list_and_create_as_instructor_and_ta(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    client.force_login(instructor)
    resp = client.post(
        _url(course),
        {"assignment_id": assignment.pk, "group_submissions": True, "group_max_size": 2},
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["assignment_id"] == assignment.pk
    assert body["effective_due_at"] is None
    assert body["can_delete"] is True
    pdf_id = body["id"]

    client.force_login(ta)
    resp = client.get(_url(course))
    assert resp.status_code == 200
    assert [row["id"] for row in resp.json()] == [pdf_id]
    resp = client.get(_detail(course, PdfAssignment.objects.get(pk=pdf_id)))
    assert resp.status_code == 200
    assert resp.json()["group_max_size"] == 2


def test_create_rejects_linked_assignment_via_api(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    pdf: PdfAssignment,
) -> None:
    client.force_login(instructor)
    resp = client.post(
        _url(course), {"assignment_id": assignment.pk}, content_type="application/json"
    )
    assert resp.status_code == 409


def test_patch_delete_flow(
    client: Client, course: Course, pdf: PdfAssignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    resp = client.patch(
        _detail(course, pdf),
        {"expected_revision": pdf.revision, "description": "PS1", "due_at": None},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["description"] == "PS1"
    assert resp.json()["revision"] == pdf.revision + 1
    resp = client.delete(
        _detail(course, pdf),
        {"expected_revision": resp.json()["revision"]},
        content_type="application/json",
    )
    assert resp.status_code == 204


def test_stale_revision_conflicts(
    client: Client, course: Course, pdf: PdfAssignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    resp = client.patch(
        _detail(course, pdf),
        {"expected_revision": 0, "description": "stale"},
        content_type="application/json",
    )
    # pdf.revision is 0 until first mutation; bump once then retry stale.
    if resp.status_code == 200:
        resp = client.patch(
            _detail(course, pdf),
            {"expected_revision": 0, "description": "stale2"},
            content_type="application/json",
        )
    assert resp.status_code == 409


def test_list_reports_published_and_submission_counts(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    pdf: PdfAssignment,
) -> None:
    """List rows carry published state plus submitted/enrolled learner counts."""
    assignment.published = False
    assignment.save(update_fields=["published"])
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="o6@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://counts.fake.invalid",
    )

    def _enrollment(i: int, *, active: bool = True) -> Enrollment:
        enrollment = Enrollment.objects.create(
            course=course,
            student=Student.objects.create(
                connection=connection, provider_user_id=f"sc{i}", name=f"S{i}"
            ),
        )
        if not active:
            enrollment.state = Enrollment.State.INACTIVE
            enrollment.save(update_fields=["state"])
        return enrollment

    # e0 submits individually; e1+e2+e5 share a submitted group; e3 sits
    # in a group whose version-less missing placeholder is bookkeeping,
    # not work; e4 is inactive despite holding a submitted row; e5's
    # excluded individual submission does not block group membership, so
    # e5 is reachable through both subjects and must count once.
    e0, e1, e2, e3, e5 = (_enrollment(i) for i in (0, 1, 2, 3, 5))
    e4 = _enrollment(4, active=False)
    Submission.objects.create(
        assignment=assignment, enrollment=e0, state=Submission.State.SUBMITTED
    )
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    for enrollment in (e1, e2, e5):
        PdfAssignmentGroupMember.objects.create(
            group=group, pdf_assignment=pdf, enrollment=enrollment
        )
    Submission.objects.create(
        assignment=assignment, submission_group=group, state=Submission.State.SUBMITTED
    )
    Submission.objects.create(assignment=assignment, enrollment=e5, state=Submission.State.EXCLUDED)
    empty_group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    PdfAssignmentGroupMember.objects.create(group=empty_group, pdf_assignment=pdf, enrollment=e3)
    Submission.objects.create(
        assignment=assignment, submission_group=empty_group, state=Submission.State.MISSING
    )
    Submission.objects.create(
        assignment=assignment, enrollment=e4, state=Submission.State.SUBMITTED
    )

    client.force_login(instructor)
    resp = client.get(_url(course))
    assert resp.status_code == 200
    row = resp.json()[0]
    assert row["published"] is False
    assert row["enrolled_count"] == 5
    assert row["submitted_count"] == 4


def test_learner_gets_404(db: None, client: Client, course: Course, pdf: PdfAssignment) -> None:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="o4@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s3", name="S3")
    enrollment = Enrollment.objects.create(course=course, student=student)
    learner = User.objects.create_user(email="learner@example.com", password="pw")
    approved_learner_link(user=learner, enrollment=enrollment)
    client.force_login(learner)
    assert client.get(_url(course)).status_code == 404
    assert client.get(_detail(course, pdf)).status_code == 404


def test_submission_import_skips_pdf_assignments(
    course: Course, assignment: Assignment, pdf: PdfAssignment
) -> None:
    """Canvas submission import must not create items for student_uploads."""
    from apps.lms.sync import _submission_import_item_keys

    canvas_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-canvas",
        name="Canvas work",
        points_possible=Decimal("10"),
    )
    keys = _submission_import_item_keys(course, None)
    assert f"assignment:{canvas_assignment.pk}" in keys
    assert all(str(assignment.pk) not in key for key in keys)


def test_assignment_list_flags_pdf_assignment(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    pdf: PdfAssignment,
) -> None:
    client.force_login(instructor)
    resp = client.get(f"/api/v1/courses/{course.pk}/assignments/")
    assert resp.status_code == 200
    rows = {row["id"]: row for row in resp.json()["results"]}
    assert rows[str(assignment.pk)]["has_pdf_assignment"] is True


# --- service + API: draft/published lifecycle (ADR 0098) ---


def test_new_profile_starts_draft(pdf: PdfAssignment) -> None:
    assert pdf.state == PdfAssignment.State.DRAFT


def test_publish_and_unpublish_round_trip(pdf: PdfAssignment) -> None:
    published = services.publish_pdf_assignment(pdf=pdf, expected_revision=pdf.revision)
    assert published.state == PdfAssignment.State.PUBLISHED
    assert published.revision == pdf.revision + 1
    with pytest.raises(ConflictError):
        services.publish_pdf_assignment(pdf=pdf)
    draft = services.unpublish_pdf_assignment(pdf=pdf)
    assert draft.state == PdfAssignment.State.DRAFT
    with pytest.raises(ConflictError):
        services.unpublish_pdf_assignment(pdf=pdf)


def test_publish_unpublish_revision_cas(pdf: PdfAssignment) -> None:
    with pytest.raises(ConflictError):
        services.publish_pdf_assignment(pdf=pdf, expected_revision=99)
    services.publish_pdf_assignment(pdf=pdf)
    pdf.refresh_from_db()
    with pytest.raises(ConflictError):
        services.unpublish_pdf_assignment(pdf=pdf, expected_revision=0)


def test_unpublish_blocked_by_submission_work(
    course: Course, pdf: PdfAssignment, assignment: Assignment
) -> None:
    services.publish_pdf_assignment(pdf=pdf)
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="o7@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://pub.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s5", name="S5")
    enrollment = Enrollment.objects.create(course=course, student=student)
    Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    with pytest.raises(ConflictError):
        services.unpublish_pdf_assignment(pdf=pdf)


def test_unpublish_allowed_with_only_missing_group_rows(course: Course, pdf: PdfAssignment) -> None:
    """Placeholder missing submissions are bookkeeping, not work."""
    services.publish_pdf_assignment(pdf=pdf)
    group = PdfAssignmentGroup.objects.create(pdf_assignment=pdf)
    Submission.objects.create(
        assignment=pdf.assignment, submission_group=group, state=Submission.State.MISSING
    )
    draft = services.unpublish_pdf_assignment(pdf=pdf)
    assert draft.state == PdfAssignment.State.DRAFT


def test_publish_unpublish_api(
    client: Client, course: Course, pdf: PdfAssignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    resp = client.post(
        f"{_detail(course, pdf)}publish/",
        {"expected_revision": pdf.revision},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["state"] == "published"
    # No submission work yet — unpublish stays available to staff.
    assert resp.json()["can_unpublish"] is True
    resp = client.post(
        f"{_detail(course, pdf)}unpublish/",
        {"expected_revision": resp.json()["revision"]},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["state"] == "draft"


def test_learner_list_hides_draft_and_shows_published(
    db: None, client: Client, course: Course, pdf: PdfAssignment
) -> None:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="o8@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://learnerlist.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s6", name="S6")
    enrollment = Enrollment.objects.create(course=course, student=student)
    learner = User.objects.create_user(email="learner3@example.com", password="pw")
    approved_learner_link(user=learner, enrollment=enrollment)
    client.force_login(learner)
    base = f"/api/v1/learner/courses/{course.pk}/assignments"
    resp = client.get(f"{base}/")
    assert resp.status_code == 200
    assert resp.json() == []
    assert client.get(f"{base}/{pdf.pk}/").status_code == 404
    # Every learner surface 404s on a draft — no existence leak (ADR 0098).
    detail = f"{base}/{pdf.pk}"
    assert client.get(f"{detail}/submission/").status_code == 404
    assert client.post(f"{detail}/submission/").status_code == 404
    assert client.get(f"{detail}/group/").status_code == 404
    assert client.post(f"{detail}/group/members/").status_code == 404
    assert client.get(f"{detail}/selections/").status_code == 404
    assert (
        client.put(f"{detail}/selections/", {}, content_type="application/json").status_code == 404
    )

    services.publish_pdf_assignment(pdf=pdf)
    resp = client.get(f"{base}/")
    assert [row["id"] for row in resp.json()] == [pdf.pk]
    assert client.get(f"{base}/{pdf.pk}/").status_code == 200


def test_learner_exam_list_excludes_pdf_assignment(
    db: None, client: Client, course: Course, pdf: PdfAssignment, assignment: Assignment
) -> None:
    """A pdf assignment with an outline must not leak into learner exams,
    even when matched work and a release row satisfy the exam-list gates."""
    Question.objects.create(assignment=assignment, title="Q1", points=Decimal("5.00"))
    ExamGradeRelease.objects.create(
        assignment=assignment, released_at=timezone.now(), released_by=None
    )
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="o5@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://w.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s4", name="S4")
    enrollment = Enrollment.objects.create(course=course, student=student)
    learner = User.objects.create_user(email="learner2@example.com", password="pw")
    approved_learner_link(user=learner, enrollment=enrollment)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    SubmissionVersion.objects.create(submission=submission, attempt=1)
    client.force_login(learner)
    resp = client.get(f"/api/v1/learner/courses/{course.pk}/exams/")
    assert resp.status_code == 200
    assert all(int(row["id"]) != assignment.pk for row in resp.json())


def test_patch_unlinked_pdf_assignment_max_points(
    client: Client,
    course: Course,
    assignment: Assignment,
    pdf: PdfAssignment,
    instructor: User,
    members: None,
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    client.force_login(instructor)

    response = client.patch(
        _detail(course, pdf),
        data=json.dumps({"points_possible": "12.5", "expected_revision": pdf.revision}),
        content_type="application/json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["points_possible"] == "12.50"
    assert response.json()["lms_linked"] is False
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("12.50")


def test_patch_linked_pdf_assignment_max_points_rejected(
    client: Client,
    course: Course,
    assignment: Assignment,
    pdf: PdfAssignment,
    instructor: User,
    members: None,
) -> None:
    client.force_login(instructor)
    response = client.patch(
        _detail(course, pdf),
        data=json.dumps({"points_possible": "12.50", "expected_revision": pdf.revision}),
        content_type="application/json",
    )

    assert response.status_code == 400, response.content
    assert "points_possible" in response.json()["field_errors"]
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")


def test_ta_pdf_max_points_follows_grading_setup_policy(
    client: Client,
    course: Course,
    assignment: Assignment,
    pdf: PdfAssignment,
    ta: User,
    members: None,
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    client.force_login(ta)

    response = client.patch(
        _detail(course, pdf),
        data=json.dumps({"points_possible": "11.00", "expected_revision": pdf.revision}),
        content_type="application/json",
    )
    assert response.status_code == 403, response.content

    assignment.grading_setup_edit_policy = "all_staff"
    assignment.save(update_fields=["grading_setup_edit_policy"])
    pdf.refresh_from_db()
    response = client.patch(
        _detail(course, pdf),
        data=json.dumps({"points_possible": "11.00", "expected_revision": pdf.revision}),
        content_type="application/json",
    )
    assert response.status_code == 200, response.content
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("11.00")
