"""P25-01 quiz tests: profile invariants, effective window, API authz."""

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student, Submission
from apps.pdfassignments.models import PdfAssignment
from apps.projects.models import CodeProject
from apps.quizzes import services
from apps.quizzes.models import Quiz, QuizAttempt
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/quizzes"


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
        external_assignment_id="ext-q1",
        name="Quiz 1",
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
def quiz(course: Course, assignment: Assignment) -> Quiz:
    return services.create_quiz(course=course, assignment=assignment)


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/"


def _detail(course: Course, quiz: Quiz) -> str:
    return f"{_url(course)}{quiz.pk}/"


# --- service: creation and field validation ---


def test_create_links_assignment(course: Course, assignment: Assignment) -> None:
    quiz = services.create_quiz(course=course, assignment=assignment)
    assert quiz.assignment_id == assignment.pk
    assert quiz.course_id == course.pk
    assert quiz.state == Quiz.State.DRAFT


def test_create_rejects_foreign_assignment(course: Course, assignment: Assignment) -> None:
    other_course = Course.objects.create(name="Other")
    with pytest.raises(exceptions.ValidationError):
        services.create_quiz(course=other_course, assignment=assignment)


def test_create_rejects_in_use_assignment(course: Course, assignment: Assignment) -> None:
    Question.objects.create(assignment=assignment, title="Q1", points=Decimal("5.00"))
    with pytest.raises(ConflictError):
        services.create_quiz(course=course, assignment=assignment)


def test_create_rejects_exam_template_assignment(course: Course, assignment: Assignment) -> None:
    from apps.exams.models import ExamTemplate

    ExamTemplate.objects.create(assignment=assignment)
    with pytest.raises(ConflictError):
        services.create_quiz(course=course, assignment=assignment)


def test_create_rejects_code_project_assignment(course: Course, assignment: Assignment) -> None:
    CodeProject.objects.create(course=course, assignment=assignment)
    with pytest.raises(ConflictError):
        services.create_quiz(course=course, assignment=assignment)


def test_create_rejects_pdf_assignment(course: Course, assignment: Assignment) -> None:
    PdfAssignment.objects.create(course=course, assignment=assignment)
    with pytest.raises(ConflictError):
        services.create_quiz(course=course, assignment=assignment)


def test_create_rejects_second_quiz(course: Course, assignment: Assignment) -> None:
    services.create_quiz(course=course, assignment=assignment)
    with pytest.raises(ConflictError):
        services.create_quiz(course=course, assignment=assignment)


def _lms_enrollment(course: Course, suffix: str) -> Enrollment:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email=f"conn-{suffix}@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://x.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection, provider_user_id=f"s-{suffix}", name="Alex Doe"
    )
    return Enrollment.objects.create(course=course, student=student)


def test_create_allows_assignment_with_lms_submissions(
    course: Course, assignment: Assignment
) -> None:
    """ADR 0139: LMS submission rows are inert for quizzes — ``QuizAttempt``
    is the operative submission model, so they must not block linking."""
    enrollment = _lms_enrollment(course, "sub")
    Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    other = _lms_enrollment(course, "missing")
    Submission.objects.create(
        assignment=assignment, enrollment=other, state=Submission.State.MISSING
    )
    quiz = services.create_quiz(course=course, assignment=assignment)
    assert quiz.assignment_id == assignment.pk
    # The pre-existing rows are untouched by quiz linking.
    assert assignment.submissions.count() == 2


@pytest.mark.parametrize("mode", ["uploaded_scans", "student_uploads"])
def test_create_rejects_exam_ingestion_modes(
    course: Course, assignment: Assignment, mode: str
) -> None:
    assignment.ingestion_mode = mode
    assignment.save(update_fields=["ingestion_mode"])
    with pytest.raises(ConflictError):
        services.create_quiz(course=course, assignment=assignment)


def test_create_rejects_bad_schedule(course: Course, assignment: Assignment) -> None:
    now = timezone.now()
    with pytest.raises(exceptions.ValidationError):
        services.create_quiz(
            course=course, assignment=assignment, open_at=now, due_at=now - timedelta(hours=1)
        )


def test_create_rejects_long_description(course: Course, assignment: Assignment) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_quiz(course=course, assignment=assignment, description="x" * 20001)


def test_outline_mutations_rejected_on_quiz_assignment(
    course: Course, assignment: Assignment, quiz: Quiz
) -> None:
    """Quiz questions live in the quizzes app; the exam outline is off-limits."""
    from apps.assignments import services as outline_services

    with pytest.raises(ConflictError):
        outline_services.create_question(assignment=assignment, title="Q1", points=Decimal("5"))
    with pytest.raises(ConflictError):
        outline_services.publish_outline(
            assignment=assignment,
            actor=User.objects.create_user(email="actor@example.com", password="pw"),
        )


def test_submission_import_skips_quiz_assignments(
    course: Course, assignment: Assignment, quiz: Quiz
) -> None:
    """Canvas submission import must not create items for quiz assignments."""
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


def test_patch_clears_schedule_overrides(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    open_at = timezone.now() + timedelta(days=1)
    response = client.patch(
        _detail(course, quiz),
        {"open_at": open_at.isoformat(), "expected_revision": 0},
        content_type="application/json",
    )
    assert response.status_code == 200
    # Explicit null clears the override back to Canvas inheritance.
    response = client.patch(
        _detail(course, quiz),
        {"open_at": None, "expected_revision": 1},
        content_type="application/json",
    )
    assert response.status_code == 200
    quiz.refresh_from_db()
    assert quiz.open_at is None
    assert quiz.revision == 2


def test_effective_window_override_and_inherit(course: Course, assignment: Assignment) -> None:
    open_at = timezone.now() + timedelta(days=1)
    due_at = open_at + timedelta(days=7)
    quiz = services.create_quiz(
        course=course, assignment=assignment, open_at=open_at, due_at=due_at
    )
    assert quiz.effective_window() == (open_at, due_at)
    # Clearing the overrides falls back to the Canvas cached window.
    assignment.unlock_at = open_at
    assignment.due_at = due_at
    assignment.save(update_fields=["unlock_at", "due_at"])
    quiz.open_at = None
    quiz.due_at = None
    quiz.save(update_fields=["open_at", "due_at"])
    assert quiz.effective_window() == (open_at, due_at)


def test_update_bumps_revision_and_checks_expected(course: Course, quiz: Quiz) -> None:
    updated = services.update_quiz(
        quiz=quiz, expected_revision=0, description="Hello", description_set=True
    )
    assert updated.revision == 1
    assert updated.description == "Hello"
    with pytest.raises(ConflictError):
        services.update_quiz(
            quiz=quiz, expected_revision=0, description="Stale", description_set=True
        )


def test_update_partial_fields(course: Course, quiz: Quiz) -> None:
    due_at = timezone.now() + timedelta(days=3)
    services.update_quiz(quiz=quiz, due_at=due_at, due_at_set=True)
    quiz.refresh_from_db()
    assert quiz.due_at == due_at
    assert quiz.open_at is None


def test_delete_requires_revision(course: Course, quiz: Quiz) -> None:
    with pytest.raises(ConflictError):
        services.delete_quiz(quiz=quiz, expected_revision=99)
    services.delete_quiz(quiz=quiz)
    assert not Quiz.objects.filter(pk=quiz.pk).exists()


def test_window_open_boundaries(course: Course, quiz: Quiz) -> None:
    now = timezone.now()
    assert services.quiz_window_open(quiz, now=now) is True
    quiz = services.update_quiz(quiz=quiz, due_at=now - timedelta(seconds=1), due_at_set=True)
    assert services.quiz_window_open(quiz, now=now) is False
    quiz = services.update_quiz(
        quiz=quiz,
        open_at=now + timedelta(hours=1),
        open_at_set=True,
        due_at=now + timedelta(hours=2),
        due_at_set=True,
    )
    assert services.quiz_window_open(quiz, now=now) is False


# --- API: authorization and documents ---


def test_list_requires_membership(course: Course, outsider: User) -> None:
    response = _client(outsider).get(_url(course))
    assert response.status_code == 404


def test_list_empty(course: Course, members: None, instructor: User) -> None:
    response = _client(instructor).get(_url(course))
    assert response.status_code == 200
    assert response.json() == []


def test_list_and_detail(course: Course, members: None, instructor: User, quiz: Quiz) -> None:
    client = _client(instructor)
    listed = client.get(_url(course)).json()
    assert [item["id"] for item in listed] == [quiz.pk]
    detail = client.get(_detail(course, quiz)).json()
    assert detail["assignment_name"] == "Quiz 1"
    assert detail["points_possible"] == "10.00"
    assert detail["state"] == "draft"


def test_list_reports_submission_counts(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )

    def _enrollment(provider_user_id: str, state: str = Enrollment.State.ACTIVE) -> Enrollment:
        student = Student.objects.create(
            connection=connection, provider_user_id=provider_user_id, name="S"
        )
        return Enrollment.objects.create(course=course, student=student, state=state)

    started = _enrollment("s1")
    submitted = _enrollment("s2")
    _enrollment("s3", state=Enrollment.State.INACTIVE)
    QuizAttempt.objects.create(quiz=quiz, enrollment=started)
    QuizAttempt.objects.create(
        quiz=quiz,
        enrollment=submitted,
        state=QuizAttempt.State.SUBMITTED,
        submitted_at=timezone.now(),
    )
    # An in-progress autosave is not a submission.
    QuizAttempt.objects.create(
        quiz=quiz, enrollment=_enrollment("s4"), state=QuizAttempt.State.IN_PROGRESS
    )
    # A submitted attempt on an inactive enrollment does not count.
    QuizAttempt.objects.create(
        quiz=quiz,
        enrollment=_enrollment("s5", state=Enrollment.State.INACTIVE),
        state=QuizAttempt.State.SUBMITTED,
        submitted_at=timezone.now(),
    )

    listed = _client(instructor).get(_url(course)).json()
    item = next(i for i in listed if i["id"] == quiz.pk)
    assert item["submitted_count"] == 1
    assert item["enrolled_count"] == 3


def test_create_via_api(
    course: Course, members: None, instructor: User, assignment: Assignment
) -> None:
    response = _client(instructor).post(
        _url(course),
        {"assignment_id": assignment.pk, "description": "Take this"},
        content_type="application/json",
    )
    assert response.status_code == 201
    body = response.json()
    assert body["assignment_id"] == assignment.pk
    assert body["description"] == "Take this"
    assert body["revision"] == 0


def test_create_rejects_used_assignment_via_api(
    course: Course, members: None, instructor: User, assignment: Assignment
) -> None:
    PdfAssignment.objects.create(course=course, assignment=assignment)
    response = _client(instructor).post(
        _url(course), {"assignment_id": assignment.pk}, content_type="application/json"
    )
    assert response.status_code == 409


def test_patch_with_expected_revision(
    course: Course, members: None, instructor: User, ta: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    response = client.patch(
        _detail(course, quiz),
        {"description": "Updated", "expected_revision": 0},
        content_type="application/json",
    )
    assert response.status_code == 200
    quiz.refresh_from_db()
    assert quiz.revision == 1
    # A stale expected_revision conflicts with the current revision.
    response = client.patch(
        _detail(course, quiz),
        {"description": "Stale", "expected_revision": 0},
        content_type="application/json",
    )
    assert response.status_code == 409
    # TAs hold the same configuration rights as instructors (M5 broadening).
    response = _client(ta).patch(
        _detail(course, quiz),
        {"description": "TA edit", "expected_revision": quiz.revision},
        content_type="application/json",
    )
    assert response.status_code == 200


def test_paginate_by_group_defaults_off_and_patches(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    detail = client.get(_detail(course, quiz)).json()
    assert detail["paginate_by_group"] is False
    response = client.patch(
        _detail(course, quiz),
        {"paginate_by_group": True, "expected_revision": 0},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json()["paginate_by_group"] is True
    quiz.refresh_from_db()
    assert quiz.paginate_by_group is True
    # PATCH without the field leaves the setting untouched.
    response = client.patch(
        _detail(course, quiz),
        {"description": "x", "expected_revision": quiz.revision},
        content_type="application/json",
    )
    assert response.json()["paginate_by_group"] is True


def test_create_accepts_paginate_by_group(
    course: Course, members: None, instructor: User, assignment: Assignment
) -> None:
    response = _client(instructor).post(
        _url(course),
        {"assignment_id": assignment.pk, "paginate_by_group": True},
        content_type="application/json",
    )
    assert response.status_code == 201
    assert response.json()["paginate_by_group"] is True


def test_shuffle_questions_defaults_off_and_patches(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    detail = client.get(_detail(course, quiz)).json()
    assert detail["shuffle_questions"] is False
    response = client.patch(
        _detail(course, quiz),
        {"shuffle_questions": True, "expected_revision": 0},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json()["shuffle_questions"] is True
    quiz.refresh_from_db()
    assert quiz.shuffle_questions is True
    # PATCH without the field leaves the setting untouched.
    response = client.patch(
        _detail(course, quiz),
        {"description": "x", "expected_revision": quiz.revision},
        content_type="application/json",
    )
    assert response.json()["shuffle_questions"] is True


def test_create_accepts_shuffle_questions(
    course: Course, members: None, instructor: User, assignment: Assignment
) -> None:
    response = _client(instructor).post(
        _url(course),
        {"assignment_id": assignment.pk, "shuffle_questions": True},
        content_type="application/json",
    )
    assert response.status_code == 201
    assert response.json()["shuffle_questions"] is True


def test_time_limit_minutes_defaults_null_and_patches(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    detail = client.get(_detail(course, quiz)).json()
    assert detail["time_limit_minutes"] is None
    response = client.patch(
        _detail(course, quiz),
        {"time_limit_minutes": 45, "expected_revision": 0},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json()["time_limit_minutes"] == 45
    quiz.refresh_from_db()
    assert quiz.time_limit_minutes == 45
    # Explicit null clears the limit; omitting the field leaves it alone.
    response = client.patch(
        _detail(course, quiz),
        {"description": "x", "expected_revision": quiz.revision},
        content_type="application/json",
    )
    assert response.json()["time_limit_minutes"] == 45
    quiz.refresh_from_db()
    response = client.patch(
        _detail(course, quiz),
        {"time_limit_minutes": None, "expected_revision": quiz.revision},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json()["time_limit_minutes"] is None


def test_time_limit_minutes_rejects_invalid_values(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    for bad in (0, -5, "abc", 1.5):
        response = client.patch(
            _detail(course, quiz),
            {"time_limit_minutes": bad, "expected_revision": quiz.revision},
            content_type="application/json",
        )
        assert response.status_code == 400, bad


def test_create_accepts_time_limit_minutes(
    course: Course, members: None, instructor: User, assignment: Assignment
) -> None:
    response = _client(instructor).post(
        _url(course),
        {"assignment_id": assignment.pk, "time_limit_minutes": 30},
        content_type="application/json",
    )
    assert response.status_code == 201
    assert response.json()["time_limit_minutes"] == 30


def test_delete_via_api(course: Course, members: None, instructor: User, quiz: Quiz) -> None:
    response = _client(instructor).delete(
        _detail(course, quiz), {}, content_type="application/json"
    )
    assert response.status_code == 204
    assert not Quiz.objects.filter(pk=quiz.pk).exists()


def test_outsider_gets_404_on_detail(course: Course, outsider: User, quiz: Quiz) -> None:
    assert _client(outsider).get(_detail(course, quiz)).status_code == 404
    assert (
        _client(outsider)
        .patch(_detail(course, quiz), {}, content_type="application/json")
        .status_code
        == 404
    )


def test_learner_with_approved_link_gets_404(db: None, course: Course, quiz: Quiz) -> None:
    # Approved learners hold no CourseMember row (ADR 0038/0045); staff
    # quiz endpoints must not leak to them even with course access.
    from apps.accounts.testutils import approved_learner_link
    from apps.lms.models import Enrollment, LmsConnection, Student

    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="owner2@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="S1")
    enrollment = Enrollment.objects.create(course=course, student=student)
    learner = User.objects.create_user(email="learner@example.com", password="pw")
    approved_learner_link(user=learner, enrollment=enrollment)
    assert _client(learner).get(_url(course)).status_code == 404
    assert _client(learner).get(_detail(course, quiz)).status_code == 404


def test_patch_unlinked_quiz_max_points(
    client: Client,
    course: Course,
    assignment: Assignment,
    quiz: Quiz,
    instructor: User,
    members: None,
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    client.force_login(instructor)

    response = client.patch(
        _detail(course, quiz),
        data=json.dumps({"points_possible": "12.5", "expected_revision": quiz.revision}),
        content_type="application/json",
    )

    assert response.status_code == 200, response.content
    assert response.json()["points_possible"] == "12.50"
    assert response.json()["lms_linked"] is False
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("12.50")


def test_patch_linked_quiz_max_points_rejected(
    client: Client,
    course: Course,
    assignment: Assignment,
    quiz: Quiz,
    instructor: User,
    members: None,
) -> None:
    client.force_login(instructor)
    response = client.patch(
        _detail(course, quiz),
        data=json.dumps({"points_possible": "12.50", "expected_revision": quiz.revision}),
        content_type="application/json",
    )

    assert response.status_code == 400, response.content
    assert "points_possible" in response.json()["field_errors"]
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")


def test_ta_can_patch_unlinked_quiz_max_points(
    client: Client,
    course: Course,
    assignment: Assignment,
    quiz: Quiz,
    ta: User,
    members: None,
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    client.force_login(ta)

    response = client.patch(
        _detail(course, quiz),
        data=json.dumps({"points_possible": "11.00", "expected_revision": quiz.revision}),
        content_type="application/json",
    )

    assert response.status_code == 200, response.content
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("11.00")


def test_patch_unlinked_quiz_max_points_rejects_after_attempt(
    client: Client,
    course: Course,
    assignment: Assignment,
    quiz: Quiz,
    instructor: User,
    members: None,
) -> None:
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://points-attempt.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="Learner")
    enrollment = Enrollment.objects.create(course=course, student=student)
    QuizAttempt.objects.create(quiz=quiz, enrollment=enrollment)
    client.force_login(instructor)

    response = client.patch(
        _detail(course, quiz),
        data=json.dumps({"points_possible": "11.00", "expected_revision": quiz.revision}),
        content_type="application/json",
    )

    assert response.status_code == 400, response.content
    assignment.refresh_from_db()
    assert assignment.points_possible == Decimal("10.00")
