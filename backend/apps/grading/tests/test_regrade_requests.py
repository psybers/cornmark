"""Exam regrade-request tests (Phase 19, ADR 0071).

Covers the learner filing endpoint, the staff queue/detail/resolve
endpoints, the pending → upheld|adjusted|denied lifecycle with
append-only events, one-open-request enforcement, re-disputes
after any resolution, instructor/TA last-saver resolution authority, superseded
targets resolving against current state, and anonymous-grading label
safety.
"""

import json
from datetime import timedelta
from decimal import Decimal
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
from apps.grading import regrade as regrade_services
from apps.grading import services as grading_services
from apps.grading.models import (
    ExamRegradeRequest,
    ExamRegradeRequestEvent,
    GradingResult,
    GradingResultEntry,
)
from apps.grading.services import release_exam_grades
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)

FILE_URL = "/api/v1/learner/courses/{course}/exams/{assignment}/regrade-requests/"
QUEUE_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/regrade-requests/"
DETAIL_URL = QUEUE_URL + "{request}/"
RESOLVE_URL = DETAIL_URL + "resolve/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def other_ta(db: None) -> User:
    return User.objects.create_user(email="other-ta@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="outsider@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def members(course: Course, instructor: User, ta: User, other_ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    CourseMember.objects.create(course=course, user=other_ta, role=CourseMember.Role.TA)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-exam-1",
        name="Exam 1",
        points_possible=Decimal("20"),
    )


@pytest.fixture
def leaf(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Question 1", points=Decimal("10.00")
    )


@pytest.fixture
def second_leaf(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Question 2", points=Decimal("5.00"), position=1
    )


@pytest.fixture
def third_leaf(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Question 3", points=Decimal("5.00"), position=2
    )


@pytest.fixture
def published(
    assignment: Assignment,
    instructor: User,
    leaf: Question,
    second_leaf: Question,
    third_leaf: Question,
) -> None:
    """Publish an outline with one rubric item per leaf (all leaves must
    exist before publish — the outline locks afterwards)."""
    for question, points in (
        (leaf, Decimal("4.00")),
        (second_leaf, Decimal("2.00")),
        (third_leaf, Decimal("2.00")),
    ):
        outline_services.create_rubric_entry(
            question=question, kind="item", title="Part", points=points
        )
    outline_services.publish_outline(assignment=assignment, actor=instructor)


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")


@pytest.fixture
def enrollment(db: None, course: Course, connection: LmsConnection) -> Enrollment:
    student = Student.objects.create(
        connection=connection, provider_user_id="stu-1", name="Roster Student"
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def learner(db: None, enrollment: Enrollment) -> User:
    user = User.objects.create_user(email="learner@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Learner")
    return user


@pytest.fixture
def submission(enrollment: Enrollment, assignment: Assignment) -> Submission:
    return Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )


@pytest.fixture
def version(submission: Submission) -> SubmissionVersion:
    return SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        provider_submission_id="sub-1",
    )


@pytest.fixture
def result(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    published: None,
) -> GradingResult:
    entry = leaf.rubric_entries.get()
    return grading_services.create_result(
        version=version,
        question=leaf,
        actor=instructor,
        selected_item_ids=[entry.pk],
    )


@pytest.fixture
def released(assignment: Assignment, instructor: User) -> None:
    release_exam_grades(assignment=assignment, actor=instructor)


def _file_url(course: Course, assignment: Assignment) -> str:
    return FILE_URL.format(course=course.pk, assignment=assignment.pk)


def _queue_url(course: Course, assignment: Assignment) -> str:
    return QUEUE_URL.format(course=course.pk, assignment=assignment.pk)


def _detail_url(course: Course, assignment: Assignment, request_id: int) -> str:
    return DETAIL_URL.format(course=course.pk, assignment=assignment.pk, request=request_id)


def _resolve_url(course: Course, assignment: Assignment, request_id: int) -> str:
    return RESOLVE_URL.format(course=course.pk, assignment=assignment.pk, request=request_id)


def _file(
    client: Client,
    course: Course,
    assignment: Assignment,
    question_id: int,
    reason: str = "I think this was marked wrong",
) -> Any:
    return client.post(
        _file_url(course, assignment),
        data=json.dumps({"question_id": question_id, "reason": reason}),
        content_type="application/json",
    )


def _resolve(
    client: Client,
    course: Course,
    assignment: Assignment,
    request_id: int,
    **payload: Any,
) -> Any:
    return client.post(
        _resolve_url(course, assignment, request_id),
        data=json.dumps(payload),
        content_type="application/json",
    )


# --- Learner filing ---------------------------------------------------------


@pytest.mark.django_db
def test_file_requires_release_and_learner_scope(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    result: GradingResult,
) -> None:
    # Unreleased: 404 even for the approved learner.
    client.force_login(learner)
    assert _file(client, course, assignment, leaf.pk).status_code == 404
    # Staff are not learners.
    client.force_login(instructor)
    assert _file(client, course, assignment, leaf.pk).status_code == 404
    # Unrelated user: 404.
    outsider = User.objects.create_user(email="nobody@example.com", password="pw")
    client.force_login(outsider)
    assert _file(client, course, assignment, leaf.pk).status_code == 404

    release_exam_grades(assignment=assignment, actor=instructor)
    client.force_login(learner)
    assert _file(client, course, assignment, leaf.pk).status_code == 201


@pytest.mark.django_db
def test_file_creates_pending_request_pinned_to_active_version(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    response = _file(client, course, assignment, leaf.pk, reason="  Rubric item 1 should apply.  ")
    assert response.status_code == 201
    doc = response.json()
    assert doc["status"] == "pending"
    assert doc["reason"] == "Rubric item 1 should apply."
    assert doc["resolution_note"] == ""

    request = ExamRegradeRequest.objects.get()
    assert request.version_id == version.pk
    assert request.question_id == leaf.pk
    assert request.status == "pending"
    assert request.previous_id is None
    event = ExamRegradeRequestEvent.objects.get(request=request)
    assert event.kind == "filed"
    assert event.actor_id is not None
    assert event.payload["reason"] == "Rubric item 1 should apply."
    assert event.payload["version_id"] == version.pk


@pytest.mark.django_db
def test_file_rejects_invalid_targets(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    second_leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    # A question with no grading result has no grade to dispute.
    assert _file(client, course, assignment, second_leaf.pk).status_code == 400
    # Blank reason.
    assert _file(client, course, assignment, leaf.pk, reason="   ").status_code == 400
    # Unknown question id.
    assert _file(client, course, assignment, 999999).status_code == 404


@pytest.mark.django_db
def test_file_unmatched_or_unacknowledged_work_fails(
    client: Client,
    course: Course,
    learner: User,
    enrollment: Enrollment,
    members: None,
    assignment: Assignment,
    leaf: Question,
    released: None,
) -> None:
    client.force_login(learner)
    # The learner is enrolled but has no matched work on this exam, so
    # the endpoint hides the exam's existence entirely (ADR 0125).
    assert _file(client, course, assignment, leaf.pk).status_code == 404

    # A sole replacement attempt still counts as matched work, but it is
    # not an acknowledged attempt with a grade that can be disputed.
    submission = Submission.objects.create(
        assignment=assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
        pending_replacement=True,
    )
    SubmissionVersion.objects.create(
        submission=submission, attempt=1, provider_submission_id="sub-pending"
    )
    response = _file(client, course, assignment, leaf.pk)
    assert response.status_code == 400
    assert "acknowledged attempt" in response.json()["detail"]


@pytest.mark.django_db
def test_file_enforces_regrade_window_and_unlimited_override(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    result: GradingResult,
    released: None,
) -> None:
    release = grading_services.exam_grade_release(assignment=assignment)
    assert release is not None
    release.released_at = timezone.now() - timedelta(days=2)
    release.save(update_fields=["released_at"])
    course.regrade_request_window_days = 1
    course.save(update_fields=["regrade_request_window_days"])

    client.force_login(learner)
    expired = _file(client, course, assignment, leaf.pk)
    assert expired.status_code == 400
    assert "window" in expired.json()["detail"].lower()

    assignment.regrade_request_window_unlimited = True
    assignment.save(update_fields=["regrade_request_window_unlimited"])
    assert _file(client, course, assignment, leaf.pk).status_code == 201


@pytest.mark.django_db
def test_service_rejects_non_leaf_question(
    instructor: User,
    learner: User,
    enrollment: Enrollment,
    assignment: Assignment,
) -> None:
    """Only leaf questions are disputable — parents group leaves."""
    parent = outline_services.create_question(assignment=assignment, title="Section")
    child = outline_services.create_question(
        assignment=assignment, title="Child", points=Decimal("20.00"), parent_id=parent.pk
    )
    outline_services.create_rubric_entry(
        question=child, kind="item", title="Part", points=Decimal("2.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission, attempt=1, provider_submission_id="sub-x"
    )
    grading_services.create_result(version=version, question=child, actor=instructor)

    with pytest.raises(exceptions.ValidationError):
        regrade_services.file_exam_regrade_request(
            assignment=assignment,
            enrollment=enrollment,
            user=learner,
            question=parent,
            reason="dispute",
        )


@pytest.mark.django_db
def test_one_open_request_per_item(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    second_leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    # Give the second leaf its own graded result.
    grading_services.create_result(version=version, question=second_leaf, actor=instructor)
    client.force_login(learner)
    assert _file(client, course, assignment, leaf.pk).status_code == 201
    # Same item → 409.
    assert _file(client, course, assignment, leaf.pk).status_code == 409
    # A different question on the same exam is a different item.
    assert _file(client, course, assignment, second_leaf.pk).status_code == 201
    assert ExamRegradeRequest.objects.filter(status="pending").count() == 2


@pytest.mark.django_db
def test_denied_redispute_links_prior_request(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    first = _file(client, course, assignment, leaf.pk)
    assert first.status_code == 201
    first_id = first.json()["id"]

    client.force_login(instructor)
    denied = _resolve(client, course, assignment, first_id, outcome="denied", note="Grade stands.")
    assert denied.status_code == 200
    assert denied.json()["status"] == "denied"

    client.force_login(learner)
    second = _file(client, course, assignment, leaf.pk, reason="Still disagree — see rubric.")
    assert second.status_code == 201
    second_id = second.json()["id"]
    assert second_id != first_id
    second_request = ExamRegradeRequest.objects.get(pk=second_id)
    assert second_request.previous_id == first_id
    assert second_request.status == "pending"

    # The learner's grade view exposes the full chain, oldest first.
    doc = client.get(f"/api/v1/learner/courses/{course.pk}/exams/{assignment.pk}/").json()
    question_doc = next(q for q in doc["questions"] if q["id"] == leaf.pk)
    history = question_doc["regrade_requests"]
    assert [r["id"] for r in history] == [first_id, second_id]
    assert [r["status"] for r in history] == ["denied", "pending"]
    assert [r["reason"] for r in history] == [
        "I think this was marked wrong",
        "Still disagree — see rubric.",
    ]
    assert history[0]["resolution_note"] == "Grade stands."


@pytest.mark.django_db
def test_upheld_item_can_be_redisputed(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    filed = _file(client, course, assignment, leaf.pk, reason="Dispute")
    assert filed.status_code == 201
    first_id = filed.json()["id"]
    client.force_login(instructor)
    resolved = _resolve(
        client, course, assignment, first_id, outcome="upheld", note="Grade stands."
    )
    assert resolved.status_code == 200
    client.force_login(learner)
    second = _file(client, course, assignment, leaf.pk, reason="Still disagree.")
    assert second.status_code == 201
    assert ExamRegradeRequest.objects.get(pk=second.json()["id"]).previous_id == first_id


@pytest.mark.django_db
def test_adjusted_item_can_be_redisputed(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    second_leaf: Question,
    version: SubmissionVersion,
    published: None,
    released: None,
) -> None:
    grading_services.create_result(version=version, question=second_leaf, actor=instructor)
    client.force_login(learner)
    filed = _file(client, course, assignment, second_leaf.pk, reason="Dispute")
    assert filed.status_code == 201
    request_id = filed.json()["id"]
    result = GradingResult.objects.get(version=version, question=second_leaf)
    client.force_login(instructor)
    resolved = _resolve(
        client,
        course,
        assignment,
        request_id,
        outcome="adjusted",
        note="Adjusted.",
        expected_revision=result.revision,
        adjustment="1.00",
    )
    assert resolved.status_code == 200, resolved.content
    client.force_login(learner)
    second = _file(client, course, assignment, second_leaf.pk, reason="Still disagree.")
    assert second.status_code == 201
    assert ExamRegradeRequest.objects.get(pk=second.json()["id"]).previous_id == request_id


# --- Learner grade-view embedding -------------------------------------------


@pytest.mark.django_db
def test_learner_exam_detail_shows_request_status_and_note(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    detail_url = f"/api/v1/learner/courses/{course.pk}/exams/{assignment.pk}/"
    client.force_login(learner)
    assert _file(client, course, assignment, leaf.pk).status_code == 201

    doc = client.get(detail_url).json()
    question_doc = next(q for q in doc["questions"] if q["id"] == leaf.pk)
    assert [r["status"] for r in question_doc["regrade_requests"]] == ["pending"]
    assert question_doc["regrade_requests"][0]["resolution_note"] == ""
    assert question_doc["regrade_requests"][0]["score_before"] is None
    assert question_doc["regrade_requests"][0]["score_after"] is None

    request = ExamRegradeRequest.objects.get()
    client.force_login(instructor)
    _resolve(
        client,
        course,
        assignment,
        request.pk,
        outcome="denied",
        note="The applied rubric is correct.",
    )
    client.force_login(learner)
    doc = client.get(detail_url).json()
    question_doc = next(q for q in doc["questions"] if q["id"] == leaf.pk)
    summary = question_doc["regrade_requests"][-1]
    assert summary["status"] == "denied"
    assert summary["resolution_note"] == "The applied rubric is correct."
    assert summary["resolved_at"] is not None
    # UX-13: non-adjusted outcomes record no score delta.
    assert summary["score_before"] is None
    assert summary["score_after"] is None


# --- Staff queue -------------------------------------------------------------


@pytest.mark.django_db
def test_queue_requires_membership(
    client: Client,
    course: Course,
    outsider: User,
    members: None,
    assignment: Assignment,
) -> None:
    client.force_login(outsider)
    assert client.get(_queue_url(course, assignment)).status_code == 404


@pytest.mark.django_db
def test_queue_lists_requests_with_student_label(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    assert _file(client, course, assignment, leaf.pk).status_code == 201

    client.force_login(instructor)
    response = client.get(_queue_url(course, assignment))
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "pending"
    assert row["student_label"] == "Roster Student"
    assert row["question"]["id"] == leaf.pk
    assert row["question"]["title"] == "Question 1"
    assert row["version"]["attempt"] == 1
    assert "learner@example.com" not in json.dumps(rows)

    # Status filter.
    assert client.get(_queue_url(course, assignment) + "?status=denied").json() == []
    assert len(client.get(_queue_url(course, assignment) + "?status=pending").json()) == 1
    assert client.get(_queue_url(course, assignment) + "?status=bogus").status_code == 400


@pytest.mark.django_db
def test_queue_uses_anon_label_under_anonymous_grading(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    enrollment: Enrollment,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    client.force_login(learner)
    assert _file(client, course, assignment, leaf.pk).status_code == 201

    client.force_login(instructor)
    rows = client.get(_queue_url(course, assignment)).json()
    assert rows[0]["student_label"] == enrollment.anon_id
    assert "Roster Student" not in json.dumps(rows)


@pytest.mark.django_db
def test_detail_shows_events_and_current_target(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    client.force_login(instructor)
    detail = client.get(_detail_url(course, assignment, request_id))
    assert detail.status_code == 200
    doc = detail.json()
    assert doc["superseded"] is False
    assert doc["target"]["result_id"] == result.pk
    assert doc["target"]["score"] == "4.00"
    assert doc["target"]["revision"] == result.revision
    # Rubric items feed the staff resolution form's item picker.
    item = leaf.rubric_entries.get()
    assert doc["target"]["rubric_items"] == [
        {
            "id": item.pk,
            "title": item.title,
            "points": "4.00",
            "group": None,
            "selected": True,
        }
    ]
    assert [e["kind"] for e in doc["events"]] == ["filed"]

    _resolve(client, course, assignment, request_id, outcome="denied", note="No change.")
    doc = client.get(_detail_url(course, assignment, request_id)).json()
    assert doc["status"] == "denied"
    assert doc["resolved_by_email"] == "instructor@example.com"
    assert [e["kind"] for e in doc["events"]] == ["filed", "resolved"]
    assert doc["events"][1]["payload"]["outcome"] == "denied"
    # Requests are scoped to their assignment.
    other = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-other",
        name="Other",
        points_possible=Decimal("1"),
    )
    assert client.get(_detail_url(course, other, request_id)).status_code == 404


# --- Resolution --------------------------------------------------------------


@pytest.mark.django_db
def test_instructor_adjusted_resolution_flows_through_save_path(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    client.force_login(instructor)
    assignment.refresh_from_db()
    revision_before = assignment.grading_revision
    response = _resolve(
        client,
        course,
        assignment,
        request_id,
        outcome="adjusted",
        note="You were right — full credit.",
        expected_revision=result.revision,
        adjustment="6.00",
    )
    assert response.status_code == 200, response.content
    doc = response.json()
    assert doc["status"] == "adjusted"
    assert doc["resolution_note"] == "You were right — full credit."

    result.refresh_from_db()
    assert result.score == Decimal("10.00")
    assert result.revision == 2
    # The transactional save path recorded its own audit entry.
    assert GradingResultEntry.objects.filter(result=result).count() == 2
    # Resolution bumped the results revision exactly like any save.
    assignment.refresh_from_db()
    assert assignment.grading_revision == revision_before + 1
    resolved_event = ExamRegradeRequestEvent.objects.get(request_id=request_id, kind="resolved")
    assert resolved_event.payload["score_before"] == "4.00"
    assert resolved_event.payload["score_after"] == "10.00"

    # The learner sees the new score and the resolution note.
    client.force_login(learner)
    exam_doc = client.get(f"/api/v1/learner/courses/{course.pk}/exams/{assignment.pk}/").json()
    question_doc = next(q for q in exam_doc["questions"] if q["id"] == leaf.pk)
    assert question_doc["result"]["score"] == "10.00"
    assert question_doc["regrade_requests"][-1]["status"] == "adjusted"
    assert (
        question_doc["regrade_requests"][-1]["resolution_note"] == "You were right — full credit."
    )
    # UX-13: the learner summary exposes the before/after delta recorded
    # on the resolving event.
    assert question_doc["regrade_requests"][-1]["score_before"] == "4.00"
    assert question_doc["regrade_requests"][-1]["score_after"] == "10.00"


@pytest.mark.django_db
def test_adjusted_resolution_without_comment_preserves_stored_comment(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """ADR 0071 parity with ADR 0085: an adjusted resolve that omits
    ``comment`` must not wipe the student-visible comment on the result."""
    result = grading_services.update_result(
        result=result,
        actor=instructor,
        expected_revision=result.revision,
        comment="See the rubric note.",
    )

    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    client.force_login(instructor)
    response = _resolve(
        client,
        course,
        assignment,
        request_id,
        outcome="adjusted",
        note="Adjustment applied.",
        expected_revision=result.revision,
        adjustment="1.00",
    )
    assert response.status_code == 200, response.content

    result.refresh_from_db()
    assert result.comment == "See the rubric note."


@pytest.mark.django_db
def test_adjusted_requires_expected_revision_and_rejects_stale(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    client.force_login(instructor)
    # Missing CAS token.
    assert (
        _resolve(client, course, assignment, request_id, outcome="adjusted", note="x").status_code
        == 400
    )
    # Stale revision → 409, request stays pending.
    stale = _resolve(
        client,
        course,
        assignment,
        request_id,
        outcome="adjusted",
        note="x",
        expected_revision=result.revision + 5,
        adjustment="1.00",
    )
    assert stale.status_code == 409
    assert ExamRegradeRequest.objects.get(pk=request_id).status == "pending"


@pytest.mark.django_db
def test_adjusted_requires_a_grading_input(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """``adjusted`` with only the CAS token would re-save identical state
    and bump the revision for nothing — at least one grading field is
    required."""
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    client.force_login(instructor)
    response = _resolve(
        client,
        course,
        assignment,
        request_id,
        outcome="adjusted",
        note="x",
        expected_revision=result.revision,
    )
    assert response.status_code == 400
    assert ExamRegradeRequest.objects.get(pk=request_id).status == "pending"


@pytest.mark.django_db
def test_resolve_requires_note_and_rejects_double_resolution(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    client.force_login(instructor)
    assert (
        _resolve(client, course, assignment, request_id, outcome="upheld", note=" ").status_code
        == 400
    )
    assert _resolve(client, course, assignment, request_id, outcome="upheld").status_code == 400
    # Grading inputs on a non-adjusted outcome are rejected.
    assert (
        _resolve(
            client,
            course,
            assignment,
            request_id,
            outcome="upheld",
            note="ok",
            adjustment="1.00",
        ).status_code
        == 400
    )
    assert (
        _resolve(client, course, assignment, request_id, outcome="upheld", note="ok").status_code
        == 200
    )
    # Second resolution → 409.
    assert (
        _resolve(client, course, assignment, request_id, outcome="denied", note="again").status_code
        == 409
    )


@pytest.mark.django_db
def test_ta_may_resolve_only_last_saved_item(
    client: Client,
    course: Course,
    instructor: User,
    ta: User,
    other_ta: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    second_leaf: Question,
    third_leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    # ``result`` (leaf) was last saved by the instructor; give the other
    # leaves results last saved by different staff.
    grading_services.create_result(version=version, question=second_leaf, actor=ta)
    grading_services.create_result(version=version, question=third_leaf, actor=instructor)

    # Item last saved by the instructor → TA denied.
    client.force_login(learner)
    first_id = _file(client, course, assignment, leaf.pk).json()["id"]
    client.force_login(ta)
    assert (
        _resolve(client, course, assignment, first_id, outcome="upheld", note="nope").status_code
        == 403
    )
    client.force_login(instructor)
    assert (
        _resolve(client, course, assignment, first_id, outcome="upheld", note="ok").status_code
        == 200
    )

    # Item last saved by this TA → allowed.
    client.force_login(learner)
    second_id = _file(client, course, assignment, second_leaf.pk).json()["id"]
    client.force_login(ta)
    assert (
        _resolve(
            client, course, assignment, second_id, outcome="upheld", note="checked"
        ).status_code
        == 200
    )

    # Item last saved by the instructor → the *other* TA is denied even
    # though a TA (not this one) could have resolved had they saved it.
    client.force_login(learner)
    third_id = _file(client, course, assignment, third_leaf.pk).json()["id"]
    client.force_login(other_ta)
    assert (
        _resolve(client, course, assignment, third_id, outcome="upheld", note="no").status_code
        == 403
    )
    client.force_login(instructor)
    assert (
        _resolve(client, course, assignment, third_id, outcome="upheld", note="fine").status_code
        == 200
    )


@pytest.mark.django_db
def test_ta_denied_when_result_has_no_entries(
    client: Client,
    course: Course,
    ta: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    enrollment: Enrollment,
    released: None,
) -> None:
    """A result written outside the save path has no audit actor —
    only instructors may resolve it (ADR 0071 null-actor rule)."""
    GradingResult.objects.create(
        version=version, question=leaf, score=Decimal("4.00"), status="graded"
    )
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]
    client.force_login(ta)
    assert (
        _resolve(client, course, assignment, request_id, outcome="upheld", note="no").status_code
        == 403
    )


@pytest.mark.django_db
def test_superseded_target_resolves_against_current_version(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    submission: Submission,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    # A newer acknowledged attempt supersedes the pinned version.
    version2 = SubmissionVersion.objects.create(
        submission=submission, attempt=2, provider_submission_id="sub-2"
    )
    client.force_login(instructor)
    detail = client.get(_detail_url(course, assignment, request_id)).json()
    assert detail["superseded"] is True
    assert detail["target"]["version_id"] == version2.pk
    assert detail["target"]["result_id"] is None

    # Adjusted resolution creates the result on the current version.
    response = _resolve(
        client,
        course,
        assignment,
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
    assert result.score == Decimal("4.00")


@pytest.mark.django_db
def test_pending_request_does_not_block_review_approval(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """Filing never mutates grading state: no results-revision bump, so
    review approval eligibility is untouched (ADR 0071)."""
    assignment.refresh_from_db()
    before = assignment.grading_revision
    client.force_login(learner)
    assert _file(client, course, assignment, leaf.pk).status_code == 201
    assignment.refresh_from_db()
    assert assignment.grading_revision == before


@pytest.mark.django_db
def test_ta_adjusted_resolution_regrades_last_saved_item(
    client: Client,
    course: Course,
    ta: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    published: None,
    released: None,
) -> None:
    """A TA who last saved the disputed item may resolve ``adjusted`` —
    the re-save goes through the same CAS path as any grading edit."""
    entry = leaf.rubric_entries.get()
    ta_result = grading_services.create_result(
        version=version, question=leaf, actor=ta, selected_item_ids=[entry.pk]
    )
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    client.force_login(ta)
    response = _resolve(
        client,
        course,
        assignment,
        request_id,
        outcome="adjusted",
        note="Partial credit restored.",
        expected_revision=ta_result.revision,
        adjustment="2.00",
    )
    assert response.status_code == 200, response.content
    ta_result.refresh_from_db()
    assert ta_result.score == Decimal("6.00")
    assert ta_result.last_grader_id == ta.pk
    assert ExamRegradeRequest.objects.get(pk=request_id).status == "adjusted"


@pytest.mark.django_db
def test_ta_denied_when_current_version_has_no_result(
    client: Client,
    course: Course,
    instructor: User,
    ta: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    submission: Submission,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """TA eligibility is judged on the current active version: after a
    superseding attempt appears with no result yet, the item is
    instructor-only even though a TA last saved the pinned version."""
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]
    SubmissionVersion.objects.create(
        submission=submission, attempt=2, provider_submission_id="sub-2"
    )

    client.force_login(ta)
    assert (
        _resolve(client, course, assignment, request_id, outcome="upheld", note="no").status_code
        == 403
    )
    client.force_login(instructor)
    assert (
        _resolve(client, course, assignment, request_id, outcome="denied", note="moot").status_code
        == 200
    )


@pytest.mark.django_db
def test_adjusted_resolution_conflicts_when_submission_excluded(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    submission: Submission,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """Excluding the submission after filing leaves nothing to adjust —
    ``adjusted`` conflicts and staff must deny as moot."""
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    submission.state = Submission.State.EXCLUDED
    submission.save(update_fields=["state"])
    client.force_login(instructor)
    response = _resolve(
        client,
        course,
        assignment,
        request_id,
        outcome="adjusted",
        note="trying anyway",
        expected_revision=result.revision,
        adjustment="1.00",
    )
    assert response.status_code == 409
    assert ExamRegradeRequest.objects.get(pk=request_id).status == "pending"


@pytest.mark.django_db
def test_file_rejects_excused_version(
    client: Client,
    course: Course,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """Excused work is not graded, so there is nothing to dispute."""
    version.excused = True
    version.save(update_fields=["excused"])
    client.force_login(learner)
    assert _file(client, course, assignment, leaf.pk).status_code == 400


@pytest.mark.django_db
def test_double_resolve_reports_conflict_before_input_validation(
    client: Client,
    course: Course,
    instructor: User,
    learner: User,
    members: None,
    assignment: Assignment,
    leaf: Question,
    version: SubmissionVersion,
    result: GradingResult,
    released: None,
) -> None:
    """A retried resolve on an already-resolved request returns 409 even
    when the new payload would otherwise fail validation."""
    client.force_login(learner)
    request_id = _file(client, course, assignment, leaf.pk).json()["id"]

    client.force_login(instructor)
    assert (
        _resolve(client, course, assignment, request_id, outcome="upheld", note="ok").status_code
        == 200
    )
    # Malformed retry (adjusted without expected_revision) still 409s.
    assert (
        _resolve(client, course, assignment, request_id, outcome="adjusted", note="x").status_code
        == 409
    )
