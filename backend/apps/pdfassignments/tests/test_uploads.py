"""P20-04 learner PDF upload/submission-history tests (ADR 0073).

Covers intake validation, effective-window enforcement, resubmission
chains with last-submission-wins, idempotent replay, group-vs-
individual subject routing, and the learner/staff API authorization
matrix.
"""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.grading.services import active_version
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.notifications.models import NotificationOutbox
from apps.pdfassignments import grades, groups, services, uploads
from apps.pdfassignments.models import PdfAssignment
from apps.storage import default_store
from config.exceptions import ConflictError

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
        base_url="https://uploads.fake.invalid",
    )


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-up1",
        name="Problem Set 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    # Learner intake requires the published state (ADR 0098).
    return services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(course=course, assignment=assignment)
    )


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


def _learner_list_url(course: Course) -> str:
    return f"{LEARNER_BASE.format(course=course.pk)}/"


def _learner_detail_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{LEARNER_BASE.format(course=course.pk)}/{pdf.pk}/"


def _learner_submission_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{_learner_detail_url(course, pdf)}submission/"


def _staff_submissions_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{BASE.format(course=course.pk)}/{pdf.pk}/submissions/"


# --- service: intake ---


def test_submit_creates_submission_version_and_file(
    private_root: Path, course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    user, enrollment = _learner(course, connection, "a", "Alice")
    version, created = uploads.submit_pdf(
        pdf=pdf,
        enrollment=enrollment,
        data=EXAM_PDF_3PAGE,
        filename="ps1.pdf",
        actor=user,
    )
    assert created is True
    submission = Submission.objects.get(assignment=pdf.assignment, enrollment=enrollment)
    assert submission.state == Submission.State.SUBMITTED
    assert version.submission_id == submission.pk
    assert version.source_type == SubmissionVersion.SourceType.STUDENT_UPLOAD
    assert version.attempt == 1
    assert version.provider_submission_id is not None
    assert submission.pending_replacement is False
    f = SubmissionFile.objects.get(version=version)
    assert f.status == SubmissionFile.Status.IMPORTED
    assert f.page_count == 3
    assert f.sha256 is not None
    assert f.object_key is not None
    assert default_store.open(f.object_key).read() == EXAM_PDF_3PAGE
    assert active_version(submission) == version
    pdf.assignment.refresh_from_db()
    assert pdf.assignment.grading_revision == 1
    receipt = NotificationOutbox.objects.get(kind="learner_submission_receipt")
    assert receipt.recipient_user_id == user.pk
    assert receipt.dedupe_key == f"submission-receipt:pdf-version:{version.pk}:{user.pk}"


def test_resubmit_chains_attempts_and_newest_is_active(
    private_root: Path, course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _user, enrollment = _learner(course, connection, "b", "Bob")
    v1, _ = uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="a.pdf"
    )
    v2, created = uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE + b"%extra", filename="b.pdf"
    )
    assert created is True
    assert v2.attempt == 2
    pdf.assignment.refresh_from_db()
    assert pdf.assignment.grading_revision == 2
    submission = Submission.objects.get(assignment=pdf.assignment, enrollment=enrollment)
    assert submission.versions.count() == 2
    assert active_version(submission) == v2
    assert v1.pk != v2.pk


def test_identical_reupload_is_idempotent_replay(
    private_root: Path, course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _user, enrollment = _learner(course, connection, "c", "Cara")
    v1, _ = uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="a.pdf"
    )
    v2, created = uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="a.pdf"
    )
    assert created is False
    assert v2.pk == v1.pk
    pdf.assignment.refresh_from_db()
    assert pdf.assignment.grading_revision == 1
    submission = Submission.objects.get(assignment=pdf.assignment, enrollment=enrollment)
    assert submission.versions.count() == 1


def test_upload_window_enforced(
    private_root: Path, course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    _user, enrollment = _learner(course, connection, "d", "Dan")
    future_pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course,
            assignment=assignment,
            open_at=timezone.now() + timedelta(days=1),
        )
    )
    # Same assignment cannot host two profiles; use a second assignment.
    other = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-up2",
        name="PS 2",
        points_possible=Decimal("10"),
    )
    past_pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course,
            assignment=other,
            due_at=timezone.now() - timedelta(hours=1),
        )
    )
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(
            pdf=future_pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="x.pdf"
        )
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(
            pdf=past_pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="x.pdf"
        )
    assert not Submission.objects.filter(assignment__in=[assignment, other]).exists()


def test_submit_rejected_for_draft_assignment(
    private_root: Path, course: Course, assignment: Assignment, connection: LmsConnection
) -> None:
    """Defense-in-depth: service intake refuses unpublished profiles (ADR 0098)."""
    draft = services.create_pdf_assignment(course=course, assignment=assignment)
    _user, enrollment = _learner(course, connection, "gd", "Gail")
    with pytest.raises(ConflictError):
        uploads.submit_pdf(pdf=draft, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="d.pdf")
    assert not Submission.objects.filter(assignment=assignment).exists()


def test_invalid_pdf_rejected(
    private_root: Path, course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _user, enrollment = _learner(course, connection, "e", "Eve")
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(
            pdf=pdf, enrollment=enrollment, data=b"not a pdf at all", filename="x.pdf"
        )
    assert not Submission.objects.filter(assignment=pdf.assignment).exists()


def test_excluded_submission_rejects_upload(
    private_root: Path, course: Course, pdf: PdfAssignment, connection: LmsConnection
) -> None:
    _user, enrollment = _learner(course, connection, "f", "Finn")
    uploads.submit_pdf(pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="a.pdf")
    submission = Submission.objects.get(assignment=pdf.assignment, enrollment=enrollment)
    submission.state = Submission.State.EXCLUDED
    submission.excluded_reason = "integrity hold"
    submission.save(update_fields=["state", "excluded_reason"])
    with pytest.raises(exceptions.ValidationError):
        uploads.submit_pdf(
            pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE + b"2", filename="b.pdf"
        )


def test_grade_release_closes_learner_uploads(
    client: Client,
    private_root: Path,
    owner: User,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    """Once grades are released, learner resubmission is a 409 and the
    learner document honestly reports the closed intake."""
    user, enrollment = _learner(course, connection, "rel", "Rae")
    uploads.submit_pdf(pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="a.pdf")
    grades.release_pdf_grades(pdf=pdf, actor=owner)

    with pytest.raises(ConflictError, match="Grades have been released"):
        uploads.submit_pdf(
            pdf=pdf,
            enrollment=enrollment,
            data=EXAM_PDF_3PAGE + b"%rev",
            filename="b.pdf",
        )
    submission = Submission.objects.get(assignment=pdf.assignment, enrollment=enrollment)
    assert submission.versions.count() == 1

    client.force_login(user)
    detail = client.get(_learner_detail_url(course, pdf))
    assert detail.status_code == 200
    assert detail.json()["grade_released"] is True
    assert detail.json()["can_upload"] is False
    row = client.get(_learner_list_url(course)).json()[0]
    assert row["grade_released"] is True
    assert row["can_upload"] is False


def test_group_members_share_one_submission(
    private_root: Path, course: Course, connection: LmsConnection
) -> None:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-upg",
        name="Group PS",
        points_possible=Decimal("10"),
    )
    pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course, assignment=assignment, group_submissions=True, group_max_size=3
        )
    )
    _user_a, enroll_a = _learner(course, connection, "g", "Gus")
    _ub, enroll_b = _learner(course, connection, "h", "Hal")
    groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_a.pk, enroll_b.pk])

    v1, _ = uploads.submit_pdf(pdf=pdf, enrollment=enroll_a, data=EXAM_PDF_3PAGE, filename="g1.pdf")
    v2, _ = uploads.submit_pdf(
        pdf=pdf, enrollment=enroll_b, data=EXAM_PDF_3PAGE + b"%rev", filename="g2.pdf"
    )
    submission = Submission.objects.get(assignment=pdf.assignment)
    assert submission.enrollment_id is None
    assert submission.submission_group_id is not None
    assert v1.submission_id == submission.pk and v2.submission_id == submission.pk
    assert v2.attempt == 2
    # The ungrouped roster learner still gets an individual subject.
    _uc, enroll_c = _learner(course, connection, "i", "Ivy")
    v3, _ = uploads.submit_pdf(pdf=pdf, enrollment=enroll_c, data=EXAM_PDF_3PAGE, filename="i.pdf")
    assert v3.submission.enrollment_id == enroll_c.pk
    assert Submission.objects.filter(assignment=pdf.assignment).count() == 2


# --- API: learner + staff ---


def test_learner_list_detail_and_upload_flow(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    user, _enrollment = _learner(course, connection, "j", "June")
    client.force_login(user)
    resp = client.get(_learner_list_url(course))
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["id"] == pdf.pk
    assert rows[0]["submission"] is None
    assert rows[0]["can_upload"] is True
    # Course timezone rides along so the UI renders windows consistently
    # with learner projects/exams (P21-02 review).
    assert rows[0]["time_zone"] == course.lms_time_zone

    resp = client.get(_learner_detail_url(course, pdf))
    assert resp.status_code == 200
    assert resp.json()["name"] == "Problem Set 1"
    assert resp.json()["time_zone"] == course.lms_time_zone

    upload = SimpleUploadedFile("ps1.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")
    resp = client.post(_learner_submission_url(course, pdf), {"file": upload})
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["attempt_count"] == 1
    assert body["versions"][0]["attempt"] == 1

    # Idempotent replay through the API.
    upload2 = SimpleUploadedFile("ps1.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")
    resp = client.post(_learner_submission_url(course, pdf), {"file": upload2})
    assert resp.status_code == 200
    assert resp.json()["attempt_count"] == 1

    resp = client.get(_learner_submission_url(course, pdf))
    assert resp.status_code == 200
    assert resp.json()["attempt_count"] == 1


def test_learner_upload_rejects_non_pdf_and_missing_file(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    user, _enrollment = _learner(course, connection, "k", "Kyle")
    client.force_login(user)
    resp = client.post(_learner_submission_url(course, pdf), {})
    assert resp.status_code == 400
    bad = SimpleUploadedFile("x.pdf", b"definitely not pdf", content_type="application/pdf")
    resp = client.post(_learner_submission_url(course, pdf), {"file": bad})
    assert resp.status_code == 400
    assert not Submission.objects.filter(assignment=pdf.assignment).exists()


def test_staff_submissions_list_detail_and_file_download(
    client: Client,
    private_root: Path,
    owner: User,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    _staff(course, owner)
    _user, enrollment = _learner(course, connection, "l", "Lena")
    uploads.submit_pdf(pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="ps.pdf")
    client.force_login(owner)
    resp = client.get(_staff_submissions_url(course, pdf))
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["display_name"] == enrollment.student.name
    assert rows[0]["attempt_count"] == 1

    submission_id = rows[0]["id"]
    resp = client.get(f"{_staff_submissions_url(course, pdf)}{submission_id}/")
    assert resp.status_code == 200
    detail = resp.json()
    assert detail["display_name"] == enrollment.student.name
    file_id = detail["versions"][0]["files"][0]["id"]
    resp = client.get(f"/api/v1/courses/{course.pk}/submission-files/{file_id}/")
    assert resp.status_code == 200
    assert b"".join(cast(Any, resp).streaming_content) == EXAM_PDF_3PAGE


def test_api_authorization_matrix(
    client: Client,
    private_root: Path,
    owner: User,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    user, _enrollment = _learner(course, connection, "m", "Moe")
    outsider = User.objects.create_user(email="out@example.com", password="pw")
    staff_only = User.objects.create_user(email="staff@example.com", password="pw")
    _staff(course, staff_only, role=CourseMember.Role.TA)
    upload = SimpleUploadedFile("ps.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")

    # Unauthenticated → login redirect/403.
    resp = client.post(_learner_submission_url(course, pdf), {"file": upload})
    assert resp.status_code in (401, 403)
    # Outsider (no learner link, no membership) → 404.
    client.force_login(outsider)
    assert client.get(_learner_list_url(course)).status_code == 404
    assert client.post(_learner_submission_url(course, pdf), {"file": upload}).status_code == 404
    # Staff without learner link → 404 on learner routes.
    client.force_login(staff_only)
    assert client.get(_learner_list_url(course)).status_code == 404
    # Staff (TA) can read staff submissions but not upload as learner.
    assert client.get(_staff_submissions_url(course, pdf)).status_code == 200
    assert client.post(_learner_submission_url(course, pdf), {"file": upload}).status_code == 404
    # Learner gets 404 on staff routes.
    client.force_login(user)
    assert client.get(_staff_submissions_url(course, pdf)).status_code == 404


def test_learner_downloads_own_file_but_not_others(
    client: Client,
    private_root: Path,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    user_a, _enroll_a = _learner(course, connection, "n", "Nia")
    _user_b, enroll_b = _learner(course, connection, "o", "Omar")
    client.force_login(user_a)
    upload = SimpleUploadedFile("ps.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")
    resp = client.post(_learner_submission_url(course, pdf), {"file": upload})
    assert resp.status_code == 201
    file_id = resp.json()["versions"][0]["files"][0]["id"]
    url = f"{_learner_submission_url(course, pdf)}files/{file_id}/"
    resp = client.get(url)
    assert resp.status_code == 200
    assert b"".join(cast(Any, resp).streaming_content) == EXAM_PDF_3PAGE

    # Another learner's individual submission file is unreachable.
    uploads.submit_pdf(pdf=pdf, enrollment=enroll_b, data=EXAM_PDF_3PAGE + b"%b", filename="b.pdf")
    other_file = SubmissionFile.objects.get(version__submission__enrollment=enroll_b)
    resp = client.get(f"{_learner_submission_url(course, pdf)}files/{other_file.pk}/")
    assert resp.status_code == 404


# --- PostgreSQL concurrency -------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_uploads_serialize_on_pdf_lock(
    private_root: Path, pdf: PdfAssignment, course: Course, connection: LmsConnection
) -> None:
    """Two simultaneous uploads for one learner serialize on the pdf row
    lock: distinct bytes become sequential attempts, never a torn state."""
    import threading

    from django.db import connection as db_connection

    from apps.lms.fixtures import WORK_PDF_A, WORK_PDF_B

    _user, enrollment = _learner(course, connection, "pp", "Pam")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker(data: bytes, name: str) -> None:
        try:
            barrier.wait(timeout=10)
            version, _created = uploads.submit_pdf(
                pdf=pdf, enrollment=enrollment, data=data, filename=name
            )
            outcomes.append(f"v{version.attempt}")
        except Exception as exc:
            outcomes.append(f"err:{type(exc).__name__}")
        finally:
            db_connection.close()

    threads = [
        threading.Thread(target=worker, args=(WORK_PDF_A, "a.pdf")),
        threading.Thread(target=worker, args=(WORK_PDF_B, "b.pdf")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    versions = SubmissionVersion.objects.filter(submission__assignment=pdf.assignment).order_by(
        "attempt"
    )
    assert sorted(outcomes) == ["v1", "v2"]
    assert [v.attempt for v in versions] == [1, 2]
    assert versions[1].submission.versions.count() == 2


# --- ADR 0118: staff on-behalf submissions ---


def _on_behalf_url(course: Course, pdf: PdfAssignment) -> str:
    return f"{BASE.format(course=course.pk)}/{pdf.pk}/submissions/on-behalf/"


def test_staff_on_behalf_upload_records_provenance(
    client: Client,
    private_root: Path,
    owner: User,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    _staff(course, owner)
    user, enrollment = _learner(course, connection, "m", "Mia")
    client.force_login(owner)
    resp = client.post(
        _on_behalf_url(course, pdf),
        {
            "file": SimpleUploadedFile("ps1.pdf", EXAM_PDF_3PAGE, content_type="application/pdf"),
            "enrollment_id": str(enrollment.pk),
            "apply_late_penalty": "false",
        },
    )
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["attempt_count"] == 1
    version = body["versions"][0]
    assert version["submitted_on_behalf"] is True
    assert version["late_penalty_exempt"] is True
    assert version["submitted_by_email"] == owner.email

    row = SubmissionVersion.objects.get(pk=version["id"])
    assert row.submitted_by_id == owner.pk
    assert row.submitted_on_behalf is True
    assert row.late_penalty_exempt is True

    # The learner sees their own submission with the staff note but
    # never the acting staff account.
    client.force_login(user)
    resp = client.get(_learner_submission_url(course, pdf))
    assert resp.status_code == 200
    learner_version = resp.json()["versions"][0]
    assert learner_version["submitted_on_behalf"] is True
    assert "submitted_by_email" not in learner_version


def test_staff_on_behalf_upload_remains_available_after_grade_release(
    private_root: Path,
    owner: User,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    """The closure is learner-facing. The audited staff correction path
    remains available for work that could not be uploaded before release."""
    _user, enrollment = _learner(course, connection, "staffrel", "Reese")
    grades.release_pdf_grades(pdf=pdf, actor=owner)
    version, created = uploads.submit_pdf(
        pdf=pdf,
        enrollment=enrollment,
        data=EXAM_PDF_3PAGE,
        filename="staff.pdf",
        actor=owner,
        staff_override=True,
        late_penalty_exempt=True,
    )
    assert created is True
    assert version.submitted_on_behalf is True


def test_staff_on_behalf_defaults_to_applying_penalty(
    client: Client,
    private_root: Path,
    owner: User,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    _staff(course, owner)
    _user, enrollment = _learner(course, connection, "n", "Nia")
    client.force_login(owner)
    resp = client.post(
        _on_behalf_url(course, pdf),
        {
            "file": SimpleUploadedFile("ps1.pdf", EXAM_PDF_3PAGE, content_type="application/pdf"),
            "enrollment_id": str(enrollment.pk),
        },
    )
    assert resp.status_code == 201, resp.content
    version = SubmissionVersion.objects.get(pk=resp.json()["versions"][0]["id"])
    assert version.submitted_on_behalf is True
    assert version.late_penalty_exempt is False


def test_staff_on_behalf_bypasses_acceptance_deadline(
    client: Client,
    private_root: Path,
    owner: User,
    course: Course,
    connection: LmsConnection,
) -> None:
    """Late submissions disabled + past due: learner upload 400s, the
    staff on-behalf path still accepts (ADR 0118)."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    _staff(course, owner)
    user, enrollment = _learner(course, connection, "o", "Omar")
    other = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-up-behalf",
        name="Late PS",
        points_possible=Decimal("10"),
    )
    late_pdf = services.publish_pdf_assignment(
        pdf=services.create_pdf_assignment(
            course=course,
            assignment=other,
            due_at=timezone.now() - timedelta(hours=1),
        )
    )
    client.force_login(user)
    resp = client.post(
        _learner_submission_url(course, late_pdf),
        {"file": SimpleUploadedFile("x.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")},
    )
    assert resp.status_code == 400

    client.force_login(owner)
    resp = client.post(
        _on_behalf_url(course, late_pdf),
        {
            "file": SimpleUploadedFile("x.pdf", EXAM_PDF_3PAGE, content_type="application/pdf"),
            "enrollment_id": str(enrollment.pk),
            "apply_late_penalty": "false",
        },
    )
    assert resp.status_code == 201, resp.content


def test_staff_on_behalf_rejects_invalid_scope(
    client: Client,
    private_root: Path,
    owner: User,
    course: Course,
    pdf: PdfAssignment,
    connection: LmsConnection,
) -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    _staff(course, owner)
    _user, _enrollment = _learner(course, connection, "p", "Pam")
    client.force_login(owner)
    upload = {"file": SimpleUploadedFile("x.pdf", EXAM_PDF_3PAGE, content_type="application/pdf")}
    # Missing/invalid enrollment id.
    resp = client.post(_on_behalf_url(course, pdf), upload)
    assert resp.status_code == 400
    resp = client.post(_on_behalf_url(course, pdf), {**upload, "enrollment_id": "999999"})
    assert resp.status_code == 404
    # An enrollment from another course 404s too.
    other_course = Course.objects.create(name="Other")
    other_student = Student.objects.create(
        connection=connection, provider_user_id="s-other", name="Other"
    )
    foreign = Enrollment.objects.create(course=other_course, student=other_student)
    resp = client.post(_on_behalf_url(course, pdf), {**upload, "enrollment_id": str(foreign.pk)})
    assert resp.status_code == 404
    assert not Submission.objects.filter(assignment=pdf.assignment).exists()
