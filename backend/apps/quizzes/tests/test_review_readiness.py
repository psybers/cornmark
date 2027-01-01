"""Quiz review/export readiness summary tests."""

from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes import review, services
from apps.quizzes.models import Quiz, QuizAnswerGrade, QuizAttempt, QuizQuestion, QuizRegradeRequest

BASE = "/api/v1/courses/{course}/quizzes"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="readiness-instructor@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    connection = LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://readiness-course.fake.invalid",
    )
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="course-readiness",
    )


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


@pytest.fixture
def quiz(course: Course) -> Quiz:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-quiz-readiness",
        name="Quiz readiness",
        points_possible=Decimal("10"),
    )
    return services.create_quiz(course=course, assignment=assignment)


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _student_connection(owner: User, label: str) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url=f"https://{label}.fake.invalid",
    )


def _enrollment(
    course: Course,
    owner: User,
    *,
    name: str,
    connection: LmsConnection | None = None,
    state: str = Enrollment.State.ACTIVE,
) -> Enrollment:
    student = Student.objects.create(
        connection=connection or _student_connection(owner, name.lower().replace(" ", "-")),
        provider_user_id=f"u-{name.lower().replace(' ', '-')}",
        name=name,
    )
    return Enrollment.objects.create(course=course, student=student, state=state)


def _attempt(quiz: Quiz, enrollment: Enrollment, state: str) -> QuizAttempt:
    return QuizAttempt.objects.create(
        quiz=quiz,
        enrollment=enrollment,
        state=state,
        started_at=timezone.now(),
        submitted_at=timezone.now() if state == QuizAttempt.State.SUBMITTED else None,
    )


def _grade(attempt: QuizAttempt, question: QuizQuestion, state: str) -> None:
    QuizAnswerGrade.objects.create(
        attempt=attempt,
        question=question,
        state=state,
        points=Decimal("5.00") if state == QuizAnswerGrade.State.GRADED else None,
        max_points=Decimal("5.00"),
        source=QuizAnswerGrade.Source.MANUAL,
    )


def _readiness_url(course: Course, quiz: Quiz) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/review-readiness/"


@pytest.mark.django_db
def test_readiness_counts_export_scope_manual_work_nonattempts_and_regrades(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
) -> None:
    q1 = services.create_question(
        quiz=quiz,
        title="Q1",
        points="5",
        question_type="short_answer",
        expected=None,
    )
    q2 = services.create_question(
        quiz=quiz,
        title="Q2",
        points="5",
        question_type="short_answer",
        expected=None,
    )

    complete_enrollment = _enrollment(course, instructor, name="Complete One")
    complete = _attempt(quiz, complete_enrollment, QuizAttempt.State.SUBMITTED)
    _grade(complete, q1, QuizAnswerGrade.State.GRADED)
    _grade(complete, q2, QuizAnswerGrade.State.EXCLUDED)

    partial_enrollment = _enrollment(course, instructor, name="Partial One")
    partial = _attempt(quiz, partial_enrollment, QuizAttempt.State.SUBMITTED)
    _grade(partial, q1, QuizAnswerGrade.State.GRADED)

    empty_enrollment = _enrollment(course, instructor, name="Empty One")
    _attempt(quiz, empty_enrollment, QuizAttempt.State.SUBMITTED)

    progress_enrollment = _enrollment(course, instructor, name="Progress One")
    _attempt(quiz, progress_enrollment, QuizAttempt.State.IN_PROGRESS)

    _enrollment(course, instructor, name="No Attempt")
    _enrollment(course, instructor, name="Inactive One", state=Enrollment.State.INACTIVE)
    QuizRegradeRequest.objects.create(
        quiz=quiz,
        attempt=complete,
        enrollment=complete_enrollment,
        question=q1,
        reason="Please review this score.",
    )

    response = _client(instructor).get(_readiness_url(course, quiz))
    assert response.status_code == 200, response.content
    assert response.json() == {
        "active_enrollments": 5,
        "submitted_attempts": 3,
        "in_progress_attempts": 1,
        "no_attempts": 1,
        "fully_graded_submitted_attempts": 1,
        "incomplete_submitted_attempts": 2,
        "ungraded_items": 3,
        "open_regrade_requests": 1,
        # The fixture learners intentionally use provider connections
        # separate from the course connection, so even the complete row is
        # visibly provider-ineligible rather than a guaranteed LMS write.
        "provider_ineligible_exportable_totals": 1,
    }


@pytest.mark.django_db
def test_bulk_readiness_separates_multiple_quizzes_in_one_course(
    course: Course,
    quiz: Quiz,
    instructor: User,
) -> None:
    """The batched workflow helper keys attempts/leaves by quiz rather than
    leaking completion state across assignments in the same course."""
    second_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-quiz-readiness-second",
        name="Second readiness quiz",
        points_possible=Decimal("5"),
    )
    second_quiz = services.create_quiz(course=course, assignment=second_assignment)
    first_question = services.create_question(
        quiz=quiz,
        title="First Q1",
        points="5",
        question_type="short_answer",
        expected=None,
    )
    services.create_question(
        quiz=second_quiz,
        title="Second Q1",
        points="5",
        question_type="short_answer",
        expected=None,
    )
    enrollment = _enrollment(course, instructor, name="Bulk One")
    first_attempt = _attempt(quiz, enrollment, QuizAttempt.State.SUBMITTED)
    _attempt(second_quiz, enrollment, QuizAttempt.State.SUBMITTED)
    _grade(first_attempt, first_question, QuizAnswerGrade.State.GRADED)

    readiness = review.review_readiness_for_quizzes(quizzes=[quiz, second_quiz])

    assert readiness[quiz.pk]["fully_graded_submitted_attempts"] == 1
    assert readiness[quiz.pk]["incomplete_submitted_attempts"] == 0
    assert readiness[second_quiz.pk]["fully_graded_submitted_attempts"] == 0
    assert readiness[second_quiz.pk]["incomplete_submitted_attempts"] == 1


@pytest.mark.django_db
def test_readiness_counts_course_linked_provider_identity_as_eligible(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
) -> None:
    question = services.create_question(
        quiz=quiz,
        title="Q1",
        points="5",
        question_type="short_answer",
        expected=None,
    )
    assert course.lms_connection is not None
    enrollment = _enrollment(
        course,
        instructor,
        name="Linked One",
        connection=course.lms_connection,
    )
    attempt = _attempt(quiz, enrollment, QuizAttempt.State.SUBMITTED)
    _grade(attempt, question, QuizAnswerGrade.State.GRADED)

    response = _client(instructor).get(_readiness_url(course, quiz))
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["fully_graded_submitted_attempts"] == 1
    assert body["provider_ineligible_exportable_totals"] == 0


@pytest.mark.django_db
def test_readiness_counts_manually_added_identity_as_provider_ineligible(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
) -> None:
    question = services.create_question(
        quiz=quiz,
        title="Q1",
        points="5",
        question_type="short_answer",
        expected=None,
    )
    assert course.lms_connection is not None
    student = Student.objects.create(
        connection=course.lms_connection,
        provider_user_id="manual-but-provider-connected",
        name="Manual One",
        manually_added=True,
    )
    enrollment = Enrollment.objects.create(
        course=course,
        student=student,
        state=Enrollment.State.ACTIVE,
    )
    attempt = _attempt(quiz, enrollment, QuizAttempt.State.SUBMITTED)
    _grade(attempt, question, QuizAnswerGrade.State.GRADED)

    response = _client(instructor).get(_readiness_url(course, quiz))
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["fully_graded_submitted_attempts"] == 1
    assert body["provider_ineligible_exportable_totals"] == 1


@pytest.mark.django_db
def test_attempt_list_includes_active_nonattempt_rows_without_inactive_or_started_learners(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
) -> None:
    started_enrollment = _enrollment(course, instructor, name="Started One")
    _attempt(quiz, started_enrollment, QuizAttempt.State.IN_PROGRESS)
    _enrollment(course, instructor, name="No Attempt")
    _enrollment(course, instructor, name="Inactive One", state=Enrollment.State.INACTIVE)

    response = _client(instructor).get(f"{BASE.format(course=course.pk)}/{quiz.pk}/attempts/")
    assert response.status_code == 200, response.content
    rows = response.json()["non_attempts"]
    assert [row["student_name"] for row in rows] == ["No Attempt"]
    assert rows[0]["enrollment_id"] is not None


@pytest.mark.django_db
def test_readiness_requires_course_membership(course: Course, quiz: Quiz, members: None) -> None:
    outsider = User.objects.create_user(email="readiness-outsider@example.com", password="pw")
    assert _client(outsider).get(_readiness_url(course, quiz)).status_code == 404
