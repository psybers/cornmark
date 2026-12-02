"""P23-01 tests: grading workspace integration for ``student_upload`` versions.

Covers workspace ``page_selections`` payload, the grading-scoped staff
selection override (shared ``selections.set_pages`` path + audit),
permission matrix, and save/conflict parity with exam versions on PDF
assignments (PLAN.md Phase 23 gate evidence).
"""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading import services as grading_services
from apps.grading.models import GradingResult
from apps.lms.fixtures import EXAM_PDF_3PAGE
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments import uploads
from apps.pdfassignments.models import (
    PageSelectionEntry,
    PdfAssignment,
)

WORKSPACE_URL = (
    "/api/v1/courses/{course}/assignments/{assignment}/grading/versions/{version}/workspace/"
)
SELECTIONS_URL = (
    "/api/v1/courses/{course}/assignments/{assignment}/grading/versions/{version}/selections/"
)


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="inst@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="out@example.com", password="pw")


@pytest.fixture
def learner_user(db: None) -> User:
    return User.objects.create_user(email="lee@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p23",
        name="Problem Set 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    # submit_pdf requires the published state (ADR 0098).
    return pdf_services.publish_pdf_assignment(
        pdf=pdf_services.create_pdf_assignment(course=course, assignment=assignment)
    )


@pytest.fixture
def leaf(pdf: PdfAssignment) -> Question:
    return outline_services.create_question(
        assignment=pdf.assignment, title="Problem 1", points=Decimal("10.00")
    )


@pytest.fixture
def published(leaf: Question, instructor: User, pdf: PdfAssignment) -> Question:
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Core", points=Decimal("10.00")
    )
    outline_services.publish_outline(assignment=pdf.assignment, actor=instructor)
    return leaf


@pytest.fixture
def enrollment(course: Course) -> Enrollment:
    conn = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://p23.fake.invalid",
    )
    student = Student.objects.create(connection=conn, provider_user_id="s-1", name="Lee Student")
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def learner_link(learner_user: User, enrollment: Enrollment) -> None:
    approved_learner_link(user=learner_user, enrollment=enrollment, name="Lee Student")


@pytest.fixture
def version(private_root: Path, pdf: PdfAssignment, enrollment: Enrollment) -> SubmissionVersion:
    v, _created = uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="ps.pdf"
    )
    return v


def _workspace_url(course: Course, version: SubmissionVersion) -> str:
    return WORKSPACE_URL.format(
        course=course.pk,
        assignment=version.submission.assignment_id,
        version=version.pk,
    )


def _selections_url(course: Course, version: SubmissionVersion) -> str:
    return SELECTIONS_URL.format(
        course=course.pk,
        assignment=version.submission.assignment_id,
        version=version.pk,
    )


# --- workspace payload -------------------------------------------------------


def test_workspace_embeds_page_selections_for_student_upload(
    client: Client,
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
) -> None:
    client.force_login(instructor)
    resp = client.get(_workspace_url(course, version))
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"]["source_type"] == "student_upload"
    assert body["files"][0]["page_count"] == 3
    # Every leaf question appears; no selection yet means whole document.
    assert body["page_selections"] == [
        {"question_id": leaf.pk, "title": "Problem 1", "points": "10.00", "pages": []}
    ]


def test_workspace_page_selections_reflect_saved_selection(
    client: Client,
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
) -> None:
    from apps.pdfassignments import selections as pdf_selections

    pdf_selections.set_pages(
        pdf=pdf,
        version=version,
        question_id=leaf.pk,
        pages=[2, 3],
        actor=instructor,
        source="staff",
    )
    client.force_login(instructor)
    resp = client.get(_workspace_url(course, version))
    assert resp.status_code == 200
    assert resp.json()["page_selections"][0]["pages"] == [2, 3]


# --- grading-scoped override -------------------------------------------------


def test_staff_override_via_grading_endpoint_audits(
    client: Client,
    members: None,
    instructor: User,
    ta: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
) -> None:
    client.force_login(instructor)
    resp = client.put(
        _selections_url(course, version),
        {"question_id": leaf.pk, "pages": [1, 3]},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["selections"][0]["pages"] == [1, 3]
    entry = PageSelectionEntry.objects.get()
    assert entry.source == "staff"
    assert entry.actor_id == instructor.pk
    assert entry.before is None
    assert entry.after == [1, 3]

    # TA override on the same attempt updates before/after.
    client.force_login(ta)
    resp = client.put(
        _selections_url(course, version),
        {"question_id": leaf.pk, "pages": []},
        content_type="application/json",
    )
    assert resp.status_code == 200
    ta_entry = PageSelectionEntry.objects.order_by("id").last()
    assert ta_entry is not None
    assert ta_entry.actor_id == ta.pk
    assert ta_entry.before == [1, 3]
    assert ta_entry.after == []


def test_grading_selection_rejects_invalid_input(
    client: Client,
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
) -> None:
    client.force_login(instructor)
    url = _selections_url(course, version)
    # Page beyond the 3-page document.
    resp = client.put(url, {"question_id": leaf.pk, "pages": [4]}, content_type="application/json")
    assert resp.status_code == 400
    # Non-leaf question id.
    parent = Question.objects.create(assignment=pdf.assignment, title="Section", position=9)
    child = Question.objects.create(
        assignment=pdf.assignment, title="Nested", parent=parent, position=10
    )
    # `child` is a leaf; `parent` is not.
    resp = client.put(
        url, {"question_id": parent.pk, "pages": [1]}, content_type="application/json"
    )
    assert resp.status_code == 400
    resp = client.put(url, {"question_id": child.pk, "pages": [1]}, content_type="application/json")
    assert resp.status_code == 200
    # Unknown question.
    resp = client.put(url, {"question_id": 999999, "pages": [1]}, content_type="application/json")
    assert resp.status_code == 400
    # Unknown extra key rejected by the strict serializer.
    resp = client.put(
        url,
        {"question_id": leaf.pk, "pages": [1], "bogus": 1},
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_grading_selection_permissions(
    client: Client,
    members: None,
    instructor: User,
    outsider: User,
    learner_user: User,
    learner_link: None,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
) -> None:
    url = _selections_url(course, version)
    body = {"question_id": leaf.pk, "pages": [1]}
    # Non-member staff user: 404 (no course data leaked).
    client.force_login(outsider)
    assert client.put(url, body, content_type="application/json").status_code == 404
    # Learner (approved roster link, no CourseMember): 404.
    client.force_login(learner_user)
    assert client.put(url, body, content_type="application/json").status_code == 404
    # Instructor succeeds.
    client.force_login(instructor)
    assert client.put(url, body, content_type="application/json").status_code == 200


def test_grading_selection_404_on_non_pdf_assignment(
    client: Client,
    members: None,
    instructor: User,
    course: Course,
    assignment: Assignment,
) -> None:
    """A plain (non-PDF) assignment has no selections endpoint."""
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms/x")
    student = Student.objects.create(connection=conn, provider_user_id="s-x", name="X")
    enrollment = Enrollment.objects.create(course=course, student=student)
    sub = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=sub, attempt=1, provider_submission_id="p-x"
    )
    client.force_login(instructor)
    url = SELECTIONS_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk)
    assert (
        client.put(
            url,
            {"question_id": 1, "pages": [1]},
            content_type="application/json",
        ).status_code
        == 404
    )
    # Workspace still answers, with an empty selections list.
    ws = client.get(
        WORKSPACE_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk)
    )
    assert ws.status_code == 200
    assert ws.json()["page_selections"] == []


def test_grading_selection_404_for_foreign_version(
    client: Client,
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
) -> None:
    """A version_id from a different assignment must not resolve."""
    other_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-other",
        name="Other",
        points_possible=Decimal("5"),
    )
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms/y")
    student = Student.objects.create(connection=conn, provider_user_id="s-y", name="Y")
    enrollment = Enrollment.objects.create(course=course, student=student)
    sub = Submission.objects.create(
        assignment=other_assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    foreign = SubmissionVersion.objects.create(
        submission=sub, attempt=1, provider_submission_id="p-y"
    )
    client.force_login(instructor)
    url = SELECTIONS_URL.format(
        course=course.pk,
        assignment=pdf.assignment_id,
        version=foreign.pk,
    )
    assert (
        client.put(
            url,
            {"question_id": leaf.pk, "pages": [1]},
            content_type="application/json",
        ).status_code
        == 404
    )
    # Sanity: the real version still resolves.
    assert (
        client.put(
            _selections_url(course, version),
            {"question_id": leaf.pk, "pages": [1]},
            content_type="application/json",
        ).status_code
        == 200
    )


def test_grading_selection_400_when_page_count_unknown(
    client: Client,
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    enrollment: Enrollment,
) -> None:
    """A student_upload version with no imported file has no page bound."""
    sub = Submission.objects.create(
        assignment=pdf.assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
    )
    bare = SubmissionVersion.objects.create(
        submission=sub,
        attempt=1,
        provider_submission_id="p-bare",
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
    )
    client.force_login(instructor)
    url = _selections_url(course, bare)
    assert (
        client.put(
            url,
            {"question_id": leaf.pk, "pages": [1]},
            content_type="application/json",
        ).status_code
        == 400
    )


# --- grading save parity -----------------------------------------------------


def test_grading_save_conflict_and_audit_parity_on_student_upload(
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    published: Question,
    version: SubmissionVersion,
) -> None:
    """student_upload versions grade exactly like exam versions: graded
    on save, expected-revision CAS, and append-only audit entries."""
    result = grading_services.create_result(
        version=version, question=leaf, actor=instructor, selected_item_ids=[]
    )
    assert result.status == GradingResult.Status.GRADED
    assert result.revision == 1
    assert GradingResult.objects.filter(version=version, question=leaf).count() == 1

    # Duplicate create conflicts with the current result payload.
    from config.exceptions import ConflictError

    with pytest.raises(ConflictError):
        grading_services.create_result(version=version, question=leaf, actor=instructor)
    # Stale-revision update conflicts.
    with pytest.raises(ConflictError):
        grading_services.update_result(result=result, actor=instructor, expected_revision=99)
    # Correct CAS update succeeds and bumps revision.
    updated = grading_services.update_result(
        result=result, actor=instructor, expected_revision=1, comment="checked"
    )
    assert updated.revision == 2
    assert updated.comment == "checked"
    # Audit trail has entries for both writes.
    assert result.entries.count() == 2


def test_newest_attempt_is_active_without_acknowledgment(
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    published: Question,
    enrollment: Enrollment,
    private_root: Path,
) -> None:
    """Resubmission auto-activates: no pending_replacement, newest
    version is gradable immediately (PLAN.md Phase 23 eligibility)."""
    v1, _ = uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="a.pdf"
    )
    v2, _ = uploads.submit_pdf(
        pdf=pdf,
        enrollment=enrollment,
        data=EXAM_PDF_3PAGE + b"%two",
        filename="b.pdf",
    )
    submission = v1.submission
    assert submission.pending_replacement is False
    active = grading_services.active_version(submission)
    assert active is not None and active.pk == v2.pk
    # Old attempt is frozen for grading; new one accepts results.
    from config.exceptions import ConflictError

    with pytest.raises(ConflictError, match="active acknowledged"):
        grading_services.create_result(version=v1, question=leaf, actor=instructor)
    result = grading_services.create_result(version=v2, question=leaf, actor=instructor)
    assert result.version_id == v2.pk


# --- queue/progress/matrix + eligibility parity -----------------------------


def test_queue_progress_and_matrix_include_student_upload(
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    published: Question,
    version: SubmissionVersion,
) -> None:
    """Queue, progress, and matrix treat ``student_upload`` versions
    like exam versions (Phase 23 gate: workspace navigation parity)."""
    queue = grading_services.grading_queue(assignment=pdf.assignment)
    assert [e["version_id"] for e in queue["versions"]] == [version.pk]
    assert queue["versions"][0]["graded_question_ids"] == []
    # Not an exam version → no applicability restriction (ADR 0058).
    assert queue["versions"][0]["applicable_question_ids"] is None

    progress = grading_services.grading_progress(assignment=pdf.assignment)
    assert progress["eligible_version_count"] == 1
    assert progress["leaf_question_count"] == 1
    assert progress["total_cells"] == 1
    assert progress["ungraded_count"] == 1

    matrix = grading_services.grading_matrix(assignment=pdf.assignment)
    assert matrix["count"] == 1
    row = matrix["results"][0]
    assert row["gradable"] is True
    assert row["cells"] == {str(leaf.pk): "ungraded"}


def test_excluded_submission_rejected_and_counted_for_pdf_assignment(
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    published: Question,
    version: SubmissionVersion,
) -> None:
    """Submission-level exclusion is assignment-generic: excluding a
    PDF-assignment submission rejects grading saves, preserves existing
    results, counts separately in progress, and reinstates cleanly
    (Phase 23 gate parity with exam behavior)."""
    submission = version.submission
    grading_services.set_submission_exclusion(
        submission=submission, actor=instructor, excluded=True, reason="duplicate enrollment"
    )
    from config.exceptions import ConflictError

    with pytest.raises(ConflictError, match="excluded"):
        grading_services.create_result(version=version, question=leaf, actor=instructor)

    progress = grading_services.grading_progress(assignment=pdf.assignment)
    assert progress["eligible_version_count"] == 0
    assert progress["submissions"]["excluded"] == 1
    assert progress["submissions"]["eligible"] == 0

    # Reinstating restores gradability — results path identical to exams.
    grading_services.set_submission_exclusion(
        submission=submission, actor=instructor, excluded=False
    )
    result = grading_services.create_result(version=version, question=leaf, actor=instructor)
    assert result.status == GradingResult.Status.GRADED
    progress = grading_services.grading_progress(assignment=pdf.assignment)
    assert progress["eligible_version_count"] == 1
    assert progress["submissions"]["excluded"] == 0


def test_grading_allowed_after_due_date(
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    leaf: Question,
    published: Question,
    version: SubmissionVersion,
) -> None:
    """Staff grading is not window-gated: results save after the
    effective due time, same as exams (Phase 23 eligibility)."""
    pdf.due_at = timezone.now() - timedelta(days=1)
    pdf.save(update_fields=["due_at"])
    _open, due = pdf.effective_window()
    assert due is not None and due < timezone.now()
    result = grading_services.create_result(version=version, question=leaf, actor=instructor)
    assert result.status == GradingResult.Status.GRADED
