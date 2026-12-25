"""PDF-assignment grade release + regrade-request tests (ADR 0115).

Covers the learner grade document gating on the course-wide release,
learner filing rules (released scope, leaf-question targets, one open
request per item, re-dispute chaining), the staff queue/detail/resolve
endpoints with score-changing ``adjusted`` resolutions through the
transactional ``GradingResult`` path, group-submission sharing, and
the shared assignment-scoped release endpoint dispatch.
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
from apps.pdfassignments import grades as grade_services
from apps.pdfassignments import groups, uploads
from apps.pdfassignments import regrade as regrade_services
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentGradeRelease,
    PdfAssignmentRegradeRequest,
    PdfAssignmentRegradeRequestEvent,
)

STAFF_BASE = "/api/v1/courses/{course}/pdf-assignments/{pdf}"
QUEUE_URL = STAFF_BASE + "/regrade-requests/"
DETAIL_URL = QUEUE_URL + "{request}/"
RESOLVE_URL = DETAIL_URL + "resolve/"
LEARNER_BASE = "/api/v1/learner/courses/{course}/assignments/{pdf}"
GRADES_URL = LEARNER_BASE + "/grades/"
FILE_URL = LEARNER_BASE + "/regrade-requests/"
RELEASE_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/release/"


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
        external_assignment_id="ext-rr1",
        name="Problem Set 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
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
def connection(db: None) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://regrade.fake.invalid",
    )


@pytest.fixture
def enrollment(course: Course, connection: LmsConnection) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id="s-1", name="Lee Student"
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def learner(db: None, enrollment: Enrollment) -> User:
    user = User.objects.create_user(email="lee@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Lee Student")
    return user


@pytest.fixture
def version(private_root: Path, pdf: PdfAssignment, enrollment: Enrollment) -> SubmissionVersion:
    v, _created = uploads.submit_pdf(
        pdf=pdf, enrollment=enrollment, data=EXAM_PDF_3PAGE, filename="ps.pdf"
    )
    return v


@pytest.fixture
def result(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    published: None,
) -> GradingResult:
    entry = leaf.rubric_entries.get()
    return grading_services.create_result(
        version=version, question=leaf, actor=instructor, selected_item_ids=[entry.pk]
    )


@pytest.fixture
def released(pdf: PdfAssignment, instructor: User) -> None:
    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)


def _make_learner(
    course: Course, connection: LmsConnection, tag: str, name: str
) -> tuple[User, Enrollment]:
    student = Student.objects.create(connection=connection, provider_user_id=f"s-{tag}", name=name)
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name=name)
    return user, enrollment


def _two_question_pdf(
    course: Course, instructor: User, tag: str
) -> tuple[PdfAssignment, Question, Question]:
    """Published PDF assignment with two graded-capable leaves
    (points 10 + 5 = assignment total 15)."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-{tag}",
        name=f"PS {tag}",
        points_possible=Decimal("15"),
    )
    pdf = pdf_services.publish_pdf_assignment(
        pdf=pdf_services.create_pdf_assignment(course=course, assignment=assignment)
    )
    q1 = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    q2 = outline_services.create_question(
        assignment=assignment, title="Q2", points=Decimal("5.00"), position=1
    )
    outline_services.create_rubric_entry(
        question=q1, kind="item", title="Part", points=Decimal("4.00")
    )
    outline_services.create_rubric_entry(
        question=q2, kind="item", title="Part", points=Decimal("2.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    return pdf, q1, q2


def _grouped_pdf(course: Course, instructor: User, tag: str) -> tuple[PdfAssignment, Question]:
    """Published group-enabled PDF assignment with one leaf."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-{tag}",
        name=f"Group PS {tag}",
        points_possible=Decimal("10"),
    )
    pdf = pdf_services.publish_pdf_assignment(
        pdf=pdf_services.create_pdf_assignment(
            course=course, assignment=assignment, group_submissions=True, group_max_size=2
        )
    )
    leaf_q = outline_services.create_question(
        assignment=assignment, title="G1", points=Decimal("10.00")
    )
    outline_services.create_rubric_entry(
        question=leaf_q, kind="item", title="Core", points=Decimal("10.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    return pdf, leaf_q


def _queue_url(course: Course, pdf: PdfAssignment) -> str:
    return QUEUE_URL.format(course=course.pk, pdf=pdf.pk)


def _detail_url(course: Course, pdf: PdfAssignment, request_id: int) -> str:
    return DETAIL_URL.format(course=course.pk, pdf=pdf.pk, request=request_id)


def _resolve_url(course: Course, pdf: PdfAssignment, request_id: int) -> str:
    return RESOLVE_URL.format(course=course.pk, pdf=pdf.pk, request=request_id)


def _grades_url(course: Course, pdf: PdfAssignment) -> str:
    return GRADES_URL.format(course=course.pk, pdf=pdf.pk)


def _file_url(course: Course, pdf: PdfAssignment) -> str:
    return FILE_URL.format(course=course.pk, pdf=pdf.pk)


def _file(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    question_id: int,
    reason: str = "Marked wrong",
) -> Any:
    return client.post(
        _file_url(course, pdf),
        data=json.dumps({"question_id": question_id, "reason": reason}),
        content_type="application/json",
    )


def _resolve(
    client: Client,
    course: Course,
    pdf: PdfAssignment,
    request_id: int,
    **payload: Any,
) -> Any:
    return client.post(
        _resolve_url(course, pdf, request_id),
        data=json.dumps(payload),
        content_type="application/json",
    )


# --- Release endpoint dispatch -------------------------------------------------


@pytest.mark.django_db
def test_release_endpoint_dispatches_pdf_assignment(
    client: Client,
    course: Course,
    instructor: User,
    members: None,
    assignment: Assignment,
    pdf: PdfAssignment,
    result: GradingResult,
    released: None,
) -> None:
    url = RELEASE_URL.format(course=course.pk, assignment=assignment.pk)
    client.force_login(instructor)
    doc = client.get(url).json()
    assert doc["released"] is True
    assert doc["supported"] is True
    assert doc["pdf_id"] == pdf.pk
    # Idempotent: a second POST returns the same row.
    assert client.post(url).status_code == 200
    assert PdfAssignmentGradeRelease.objects.count() == 1


@pytest.mark.django_db
def test_release_endpoint_rejects_unsupported_assignment(
    client: Client, course: Course, instructor: User, members: None
) -> None:
    bare = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-bare",
        name="Ungraded",
        points_possible=Decimal("5"),
    )
    client.force_login(instructor)
    url = RELEASE_URL.format(course=course.pk, assignment=bare.pk)
    assert client.post(url).status_code == 400


# --- Learner grade document ----------------------------------------------------


@pytest.mark.django_db
def test_learner_grades_404_until_released_then_shows_result(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    instructor: User,
) -> None:
    client.force_login(learner)
    assert client.get(_grades_url(course, pdf)).status_code == 404
    # Staff never reach the learner surface.
    client.force_login(instructor)
    assert client.get(_grades_url(course, pdf)).status_code == 404

    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)
    client.force_login(learner)
    response = client.get(_grades_url(course, pdf))
    assert response.status_code == 200
    doc = response.json()
    assert doc["pdf_id"] == pdf.pk
    assert doc["assignment_id"] == pdf.assignment_id
    assert doc["version"]["attempt"] == 1
    question_doc = next(q for q in doc["questions"] if q["id"] == leaf.pk)
    assert question_doc["result"]["status"] == "graded"
    assert question_doc["result"]["score"] == "10.00"
    assert question_doc["result"]["items"][0]["title"] == "Core"
    assert doc["total"] == "10.00"
    assert doc["all_graded"] is True


@pytest.mark.django_db
def test_learner_grades_empty_without_submission(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    published: None,
    released: None,
) -> None:
    client.force_login(learner)
    doc = client.get(_grades_url(course, pdf)).json()
    assert doc["version"] is None
    assert doc["total"] is None
    assert doc["all_graded"] is False
    assert len(doc["questions"]) == 1


@pytest.mark.django_db
def test_group_member_sees_shared_attempt_grades(
    client: Client,
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    instructor: User,
    members: None,
) -> None:
    """Grouped learners share one submission subject: the second member's
    grade view resolves the group's attempt (ADR 0115)."""
    group_pdf, g_leaf = _grouped_pdf(course, instructor, "seen")
    user_a, enroll_a = _make_learner(course, connection, "sa", "Seen A")
    user_b, _enroll_b = _make_learner(course, connection, "sb", "Seen B")
    groups.learner_add_member(
        pdf=group_pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=_enroll_b.pk
    )
    uploads.submit_pdf(pdf=group_pdf, enrollment=enroll_a, data=EXAM_PDF_3PAGE, filename="g.pdf")
    submission = Submission.objects.get(assignment=group_pdf.assignment)
    assert submission.submission_group_id is not None
    entry = g_leaf.rubric_entries.get()
    grading_services.create_result(
        version=submission.versions.get(),
        question=g_leaf,
        actor=instructor,
        selected_item_ids=[entry.pk],
    )
    grade_services.release_pdf_grades(pdf=group_pdf, actor=instructor)

    client.force_login(user_b)
    doc = client.get(_grades_url(course, group_pdf)).json()
    assert doc["version"]["attempt"] == 1
    assert doc["total"] == "10.00"


# --- Learner filing ------------------------------------------------------------


@pytest.mark.django_db
def test_file_requires_release_and_learner_scope(
    client: Client,
    course: Course,
    learner: User,
    instructor: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    outsider: User,
) -> None:
    client.force_login(learner)
    assert _file(client, course, pdf, leaf.pk).status_code == 404
    client.force_login(instructor)
    assert _file(client, course, pdf, leaf.pk).status_code == 404
    client.force_login(outsider)
    assert _file(client, course, pdf, leaf.pk).status_code == 404

    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)
    client.force_login(learner)
    assert _file(client, course, pdf, leaf.pk).status_code == 201


@pytest.mark.django_db
def test_file_creates_pending_request_and_event(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    response = _file(client, course, pdf, leaf.pk, reason="  I applied rubric item 1.  ")
    assert response.status_code == 201
    doc = response.json()
    assert doc["status"] == "pending"
    assert doc["reason"] == "I applied rubric item 1."

    request = PdfAssignmentRegradeRequest.objects.get()
    assert request.version_id == version.pk
    assert request.question_id == leaf.pk
    assert request.submission_id == version.submission_id
    assert request.status == "pending"
    assert request.previous_id is None
    event = PdfAssignmentRegradeRequestEvent.objects.get(request=request)
    assert event.kind == "filed"
    assert event.payload["reason"] == "I applied rubric item 1."


@pytest.mark.django_db
def test_file_rejects_invalid_targets(
    client: Client,
    course: Course,
    learner: User,
    connection: LmsConnection,
    instructor: User,
    members: None,
    private_root: Path,
) -> None:
    """Ungraded leaf → 400; blank reason → 400; unknown question → 404."""
    pdf, q1, q2 = _two_question_pdf(course, instructor, "inv")
    _user, enroll = _make_learner(course, connection, "inv", "Inv Learner")
    client.force_login(_user)
    version = uploads.submit_pdf(
        pdf=pdf, enrollment=enroll, data=EXAM_PDF_3PAGE, filename="ps.pdf"
    )[0]
    # Grade only q1 — q2 has a rubric but no result yet.
    entry = q1.rubric_entries.get()
    grading_services.create_result(
        version=version, question=q1, actor=instructor, selected_item_ids=[entry.pk]
    )
    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)
    assert _file(client, course, pdf, q2.pk).status_code == 400
    assert _file(client, course, pdf, q1.pk, reason="   ").status_code == 400
    assert _file(client, course, pdf, 999999).status_code == 404


@pytest.mark.django_db
def test_file_without_submission_fails(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    published: None,
    released: None,
) -> None:
    client.force_login(learner)
    assert _file(client, course, pdf, leaf.pk).status_code == 400


@pytest.mark.django_db
def test_file_enforces_regrade_window(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    release = grade_services.pdf_grade_release(pdf=pdf)
    assert release is not None
    release.released_at = timezone.now() - timedelta(days=3)
    release.save(update_fields=["released_at"])
    course.regrade_request_window_days = 2
    course.save(update_fields=["regrade_request_window_days"])

    client.force_login(learner)
    response = _file(client, course, pdf, leaf.pk)
    assert response.status_code == 400
    assert "window" in response.json()["detail"].lower()


@pytest.mark.django_db
def test_service_rejects_foreign_question(
    instructor: User,
    learner: User,
    enrollment: Enrollment,
    pdf: PdfAssignment,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """A question from another assignment is not disputable here."""
    other_assignment = Assignment.objects.create(
        course=pdf.course,
        external_assignment_id="ext-other",
        name="Other",
        points_possible=Decimal("5"),
    )
    foreign = outline_services.create_question(
        assignment=other_assignment, title="Foreign", points=Decimal("5.00")
    )
    with pytest.raises(exceptions.ValidationError):
        regrade_services.file_pdf_regrade_request(
            pdf=pdf,
            enrollment=enrollment,
            user=learner,
            question=foreign,
            reason="dispute",
        )


@pytest.mark.django_db
def test_one_open_request_per_item_and_redispute_chain(
    client: Client,
    course: Course,
    instructor: User,
    members: None,
    connection: LmsConnection,
    private_root: Path,
) -> None:
    pdf, q1, q2 = _two_question_pdf(course, instructor, "chain")
    user, enroll = _make_learner(course, connection, "chain", "Chain Learner")
    client.force_login(user)
    version = uploads.submit_pdf(
        pdf=pdf, enrollment=enroll, data=EXAM_PDF_3PAGE, filename="ps.pdf"
    )[0]
    for q in (q1, q2):
        entry = q.rubric_entries.get()
        grading_services.create_result(
            version=version, question=q, actor=instructor, selected_item_ids=[entry.pk]
        )
    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)

    assert _file(client, course, pdf, q1.pk).status_code == 201
    assert _file(client, course, pdf, q1.pk).status_code == 409
    assert _file(client, course, pdf, q2.pk).status_code == 201
    assert PdfAssignmentRegradeRequest.objects.filter(status="pending").count() == 2

    request = PdfAssignmentRegradeRequest.objects.get(question=q1)
    client.force_login(instructor)
    denied = _resolve(client, course, pdf, request.pk, outcome="denied", note="Grade stands.")
    assert denied.status_code == 200
    client.force_login(user)
    second = _file(client, course, pdf, q1.pk, reason="Still disagree.")
    assert second.status_code == 201
    redispute = PdfAssignmentRegradeRequest.objects.get(pk=second.json()["id"])
    assert redispute.previous_id == request.pk
    assert redispute.status == "pending"

    # The learner grade view exposes the full chain, oldest first.
    doc = client.get(_grades_url(course, pdf)).json()
    question_doc = next(q for q in doc["questions"] if q["id"] == q1.pk)
    history = question_doc["regrade_requests"]
    assert [r["status"] for r in history] == ["denied", "pending"]
    assert [r["reason"] for r in history] == ["Marked wrong", "Still disagree."]
    assert history[0]["resolution_note"] == "Grade stands."
    # UX-13: denied and pending requests carry no score delta.
    for summary in history:
        assert summary["score_before"] is None
        assert summary["score_after"] is None


# --- Staff queue + resolve ------------------------------------------------------


@pytest.mark.django_db
def test_queue_requires_membership_and_lists_requests(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    outsider: User,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    assert _file(client, course, pdf, leaf.pk).status_code == 201

    client.force_login(outsider)
    assert client.get(_queue_url(course, pdf)).status_code == 404

    client.force_login(instructor)
    rows = client.get(_queue_url(course, pdf)).json()
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "pending"
    assert row["student_label"] == "Lee Student"
    assert row["question"]["id"] == leaf.pk
    assert row["version"]["attempt"] == 1
    assert "lee@example.com" not in json.dumps(rows)
    assert client.get(_queue_url(course, pdf) + "?status=denied").json() == []
    assert client.get(_queue_url(course, pdf) + "?status=bogus").status_code == 400


@pytest.mark.django_db
def test_detail_and_upheld_resolution(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]

    client.force_login(instructor)
    detail = client.get(_detail_url(course, pdf, request_id)).json()
    assert detail["status"] == "pending"
    assert detail["superseded"] is False
    assert detail["target"]["result_id"] == result.pk
    assert detail["target"]["score"] == "10.00"
    assert [i["title"] for i in detail["target"]["rubric_items"]] == ["Core"]
    assert detail["events"][0]["kind"] == "filed"

    resolved = _resolve(client, course, pdf, request_id, outcome="upheld", note="Score stands.")
    assert resolved.status_code == 200
    doc = resolved.json()
    assert doc["status"] == "upheld"
    assert doc["resolution_note"] == "Score stands."
    assert doc["events"][-1]["kind"] == "resolved"
    assert doc["events"][-1]["payload"]["outcome"] == "upheld"
    # Score untouched.
    result.refresh_from_db()
    assert str(result.score) == "10.00"
    # Re-resolving is a 409.
    assert (
        _resolve(client, course, pdf, request_id, outcome="denied", note="again").status_code == 409
    )


@pytest.mark.django_db
def test_adjusted_resolution_updates_score_through_result_path(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]
    result.refresh_from_db()

    client.force_login(instructor)
    response = _resolve(
        client,
        course,
        pdf,
        request_id,
        outcome="adjusted",
        note="Applied the correct rubric item.",
        expected_revision=result.revision,
        adjustment="-4.00",
    )
    assert response.status_code == 200, response.content
    result.refresh_from_db()
    assert str(result.score) == "6.00"
    assert str(result.adjustment) == "-4.00"
    assert result.revision == 2

    # Learner sees the new score on next load.
    client.force_login(learner)
    doc = client.get(_grades_url(course, pdf)).json()
    question_doc = next(q for q in doc["questions"] if q["id"] == leaf.pk)
    assert question_doc["result"]["score"] == "6.00"
    assert question_doc["result"]["adjustment"] == "-4.00"
    assert question_doc["regrade_requests"][-1]["status"] == "adjusted"
    # UX-13: the learner summary exposes the before/after delta recorded
    # on the resolving event.
    assert question_doc["regrade_requests"][-1]["score_before"] == "10.00"
    assert question_doc["regrade_requests"][-1]["score_after"] == "6.00"


@pytest.mark.django_db
def test_adjusted_requires_expected_revision_and_grading_input(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]
    client.force_login(instructor)
    # adjusted without expected_revision → 400.
    assert (
        _resolve(
            client, course, pdf, request_id, outcome="adjusted", note="n", adjustment="1.00"
        ).status_code
        == 400
    )
    # adjusted with revision but no grading input → 400.
    result.refresh_from_db()
    assert (
        _resolve(
            client,
            course,
            pdf,
            request_id,
            outcome="adjusted",
            note="n",
            expected_revision=result.revision,
        ).status_code
        == 400
    )
    # grading inputs on a non-adjusted outcome → 400.
    assert (
        _resolve(
            client,
            course,
            pdf,
            request_id,
            outcome="upheld",
            note="n",
            expected_revision=result.revision,
            adjustment="1.00",
        ).status_code
        == 400
    )


@pytest.mark.django_db
def test_ta_may_resolve_only_items_they_last_saved(
    client: Client,
    course: Course,
    instructor: User,
    members: None,
    ta: User,
    connection: LmsConnection,
    private_root: Path,
) -> None:
    pdf, q1, q2 = _two_question_pdf(course, instructor, "tar")
    user, enroll = _make_learner(course, connection, "tar", "TA Learner")
    client.force_login(user)
    version = uploads.submit_pdf(
        pdf=pdf, enrollment=enroll, data=EXAM_PDF_3PAGE, filename="ps.pdf"
    )[0]
    # Instructor saves q1; TA saves q2.
    grading_services.create_result(version=version, question=q1, actor=instructor)
    grading_services.create_result(version=version, question=q2, actor=ta)
    grade_services.release_pdf_grades(pdf=pdf, actor=instructor)

    first_id = _file(client, course, pdf, q1.pk).json()["id"]
    second_id = _file(client, course, pdf, q2.pk).json()["id"]

    # TA cannot resolve the instructor-saved item.
    client.force_login(ta)
    assert _resolve(client, course, pdf, first_id, outcome="denied", note="no").status_code == 403
    # TA can resolve the item they last saved.
    assert _resolve(client, course, pdf, second_id, outcome="denied", note="ok").status_code == 200
    # Instructor resolves anything.
    client.force_login(instructor)
    assert _resolve(client, course, pdf, first_id, outcome="denied", note="ok").status_code == 200


@pytest.mark.django_db
def test_ta_denied_when_result_has_no_entries(
    client: Client,
    course: Course,
    ta: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    published: None,
    released: None,
) -> None:
    """A result written outside the save path has no audit actor —
    only instructors may resolve it (ADR 0071 null-actor rule)."""
    GradingResult.objects.create(
        version=version, question=leaf, score=Decimal("4.00"), status="graded"
    )
    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]
    client.force_login(ta)
    assert _resolve(client, course, pdf, request_id, outcome="upheld", note="no").status_code == 403


@pytest.mark.django_db
def test_ta_denied_when_current_version_has_no_result(
    client: Client,
    course: Course,
    instructor: User,
    ta: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """TA eligibility is judged on the current active version: after a
    newer attempt appears with no result yet, the item is
    instructor-only even though a TA last saved the pinned version."""
    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]
    SubmissionVersion.objects.create(
        submission=version.submission,
        attempt=2,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
        provider_submission_id="cm-upload-v2",
        submitted_at=timezone.now(),
    )

    client.force_login(ta)
    assert _resolve(client, course, pdf, request_id, outcome="upheld", note="no").status_code == 403
    client.force_login(instructor)
    assert (
        _resolve(client, course, pdf, request_id, outcome="denied", note="moot").status_code == 200
    )


@pytest.mark.django_db
def test_superseded_target_resolves_against_current_version(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """A newer attempt supersedes the pinned version; staff resolve
    against current state and ``adjusted`` creates the result there."""
    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]

    version2 = SubmissionVersion.objects.create(
        submission=version.submission,
        attempt=2,
        source_type=SubmissionVersion.SourceType.STUDENT_UPLOAD,
        provider_submission_id="cm-upload-v2",
        submitted_at=timezone.now(),
    )
    client.force_login(instructor)
    detail = client.get(_detail_url(course, pdf, request_id)).json()
    assert detail["superseded"] is True
    assert detail["target"]["version_id"] == version2.pk
    assert detail["target"]["result_id"] is None

    response = _resolve(
        client,
        course,
        pdf,
        request_id,
        outcome="adjusted",
        note="Applied to current attempt.",
        expected_revision=0,
        adjustment="3.00",
    )
    assert response.status_code == 200, response.content
    new_result = GradingResult.objects.get(version=version2, question=leaf)
    assert new_result.score == Decimal("3.00")
    # The pinned version's result is untouched.
    result.refresh_from_db()
    assert str(result.score) == "10.00"


@pytest.mark.django_db
def test_pending_request_does_not_block_review_approval(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """Filing never mutates grading state: no results-revision bump, so
    review approval eligibility is untouched (ADR 0071/0115)."""
    pdf.assignment.refresh_from_db()
    before = pdf.assignment.grading_revision
    client.force_login(learner)
    assert _file(client, course, pdf, leaf.pk).status_code == 201
    pdf.assignment.refresh_from_db()
    assert pdf.assignment.grading_revision == before


@pytest.mark.django_db
def test_adjusted_resolution_conflicts_when_submission_excluded(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """Excluding the submission after filing leaves nothing to adjust —
    ``adjusted`` conflicts and staff must deny as moot."""
    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]

    submission = version.submission
    submission.state = Submission.State.EXCLUDED
    submission.save(update_fields=["state"])
    client.force_login(instructor)
    response = _resolve(
        client,
        course,
        pdf,
        request_id,
        outcome="adjusted",
        note="trying anyway",
        expected_revision=result.revision,
        adjustment="1.00",
    )
    assert response.status_code == 409
    assert PdfAssignmentRegradeRequest.objects.get(pk=request_id).status == "pending"


@pytest.mark.django_db
def test_file_rejects_excused_version(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """Excused work is not graded, so there is nothing to dispute."""
    version.excused = True
    version.save(update_fields=["excused"])
    client.force_login(learner)
    assert _file(client, course, pdf, leaf.pk).status_code == 400


@pytest.mark.django_db
def test_double_resolve_reports_conflict_before_input_validation(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """A retried resolve on an already-resolved request returns 409 even
    when the new payload would otherwise fail validation."""
    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]

    client.force_login(instructor)
    assert _resolve(client, course, pdf, request_id, outcome="upheld", note="ok").status_code == 200
    # Malformed retry (adjusted without expected_revision) still 409s.
    assert (
        _resolve(client, course, pdf, request_id, outcome="adjusted", note="x").status_code == 409
    )


@pytest.mark.django_db
def test_queue_uses_anon_label_under_anonymous_grading(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    enrollment: Enrollment,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """Anonymous grading (ADR 0065/0066) keeps the queue label opaque."""
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    client.force_login(learner)
    assert _file(client, course, pdf, leaf.pk).status_code == 201

    client.force_login(instructor)
    rows = client.get(_queue_url(course, pdf)).json()
    assert rows[0]["student_label"] == enrollment.anon_id
    assert "Lee Student" not in json.dumps(rows)


@pytest.mark.django_db
def test_adjusted_resolution_without_comment_preserves_stored_comment(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    pdf: PdfAssignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """An adjusted resolve that omits ``comment`` must not wipe the
    student-visible comment on the result."""
    result = grading_services.update_result(
        result=result,
        actor=instructor,
        expected_revision=result.revision,
        comment="See the rubric note.",
    )

    client.force_login(learner)
    request_id = _file(client, course, pdf, leaf.pk).json()["id"]

    client.force_login(instructor)
    response = _resolve(
        client,
        course,
        pdf,
        request_id,
        outcome="adjusted",
        note="Adjustment applied.",
        expected_revision=result.revision,
        adjustment="1.00",
    )
    assert response.status_code == 200, response.content

    result.refresh_from_db()
    assert result.comment == "See the rubric note."


# --- Group submissions -----------------------------------------------------------


@pytest.mark.django_db
def test_group_member_files_on_shared_attempt(
    client: Client,
    private_root: Path,
    course: Course,
    connection: LmsConnection,
    instructor: User,
    members: None,
) -> None:
    """Any current group member may dispute the shared attempt's grade."""
    group_pdf, g_leaf = _grouped_pdf(course, instructor, "file")
    user_a, enroll_a = _make_learner(course, connection, "fa", "File A")
    user_b, enroll_b = _make_learner(course, connection, "fb", "File B")
    groups.learner_add_member(
        pdf=group_pdf, enrollment=enroll_a, actor=user_a, target_enrollment_id=enroll_b.pk
    )
    uploads.submit_pdf(pdf=group_pdf, enrollment=enroll_a, data=EXAM_PDF_3PAGE, filename="g.pdf")
    submission = Submission.objects.get(assignment=group_pdf.assignment)
    entry = g_leaf.rubric_entries.get()
    grading_services.create_result(
        version=submission.versions.get(),
        question=g_leaf,
        actor=instructor,
        selected_item_ids=[entry.pk],
    )
    grade_services.release_pdf_grades(pdf=group_pdf, actor=instructor)

    # Member B files; the request pins the shared group submission.
    client.force_login(user_b)
    response = _file(client, course, group_pdf, g_leaf.pk, reason="Group disagrees.")
    assert response.status_code == 201
    request = PdfAssignmentRegradeRequest.objects.get()
    assert request.submission_id == submission.pk
    assert request.enrollment_id == enroll_b.pk

    # The staff queue labels the subject as the group, not a person.
    client.force_login(instructor)
    rows = client.get(_queue_url(course, group_pdf)).json()
    assert rows[0]["student_label"] == f"Group {submission.submission_group_id}"
    assert rows[0]["filed_by_label"] == "File B"
