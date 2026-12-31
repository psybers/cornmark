"""Server-side staff quiz submissions pagination/filtering tests."""

from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes import services
from apps.quizzes.models import Quiz, QuizAttempt

BASE = "/api/v1/courses/{course}/quizzes"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="page-instructor@example.com", password="pw")


@pytest.fixture
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Bio 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://pagination.fake.invalid",
    )


@pytest.fixture
def quiz(course: Course) -> Quiz:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-quiz-pagination",
        name="Quiz pagination",
        points_possible=Decimal("10"),
    )
    return services.create_quiz(course=course, assignment=assignment)


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _url(course: Course, quiz: Quiz) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/attempts/"


def _enrollment(
    course: Course,
    connection: LmsConnection,
    *,
    key: str,
    name: str,
    state: str = Enrollment.State.ACTIVE,
    anon_id: str = "",
) -> Enrollment:
    student = Student.objects.create(
        connection=connection,
        provider_user_id=f"u-{key}",
        name=name,
    )
    return Enrollment.objects.create(
        course=course,
        student=student,
        state=state,
        anon_id=anon_id,
    )


def _attempt(quiz: Quiz, enrollment: Enrollment, state: str) -> QuizAttempt:
    return QuizAttempt.objects.create(
        quiz=quiz,
        enrollment=enrollment,
        state=state,
        started_at=timezone.now(),
        submitted_at=timezone.now() if state == QuizAttempt.State.SUBMITTED else None,
    )


@pytest.mark.django_db
def test_paged_attempt_list_slices_the_combined_roster_population(
    course: Course,
    connection: LmsConnection,
    quiz: Quiz,
    instructor: User,
) -> None:
    alpha = _enrollment(course, connection, key="alpha", name="Alpha Learner")
    bravo = _enrollment(course, connection, key="bravo", name="Bravo Learner")
    charlie = _enrollment(course, connection, key="charlie", name="Charlie Learner")
    delta = _enrollment(course, connection, key="delta", name="Delta Learner")
    _enrollment(
        course, connection, key="inactive", name="Inactive Missing", state=Enrollment.State.INACTIVE
    )
    _attempt(quiz, alpha, QuizAttempt.State.SUBMITTED)
    _attempt(quiz, charlie, QuizAttempt.State.IN_PROGRESS)

    response = _client(instructor).get(f"{_url(course, quiz)}?page=1&page_size=2")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["pagination"] == {
        "page": 1,
        "page_size": 2,
        "total_pages": 2,
        "total_rows": 4,
        "matching_rows": 4,
    }
    assert [row["enrollment_id"] for row in body["attempts"]] == [alpha.pk]
    assert [row["enrollment_id"] for row in body["non_attempts"]] == [bravo.pk]

    response = _client(instructor).get(f"{_url(course, quiz)}?page=2&page_size=2")
    assert response.status_code == 200, response.content
    body = response.json()
    assert [row["enrollment_id"] for row in body["attempts"]] == [charlie.pk]
    assert [row["enrollment_id"] for row in body["non_attempts"]] == [delta.pk]


@pytest.mark.django_db
def test_paged_attempt_list_filters_states_and_keeps_inactive_attempts_visible(
    course: Course,
    connection: LmsConnection,
    quiz: Quiz,
    instructor: User,
) -> None:
    active_submitted = _enrollment(course, connection, key="active-sub", name="Active Submitted")
    active_missing = _enrollment(course, connection, key="active-missing", name="Active Missing")
    inactive_missing = _enrollment(
        course,
        connection,
        key="inactive-missing",
        name="Inactive Missing",
        state=Enrollment.State.INACTIVE,
    )
    inactive_progress = _enrollment(
        course,
        connection,
        key="inactive-progress",
        name="Inactive Progress",
        state=Enrollment.State.INACTIVE,
    )
    _attempt(quiz, active_submitted, QuizAttempt.State.SUBMITTED)
    _attempt(quiz, inactive_progress, QuizAttempt.State.IN_PROGRESS)

    client = _client(instructor)
    response = client.get(f"{_url(course, quiz)}?page=1&state=all")
    body = response.json()
    assert body["pagination"]["total_rows"] == 3
    assert {row["enrollment_id"] for row in body["attempts"]} == {
        active_submitted.pk,
        inactive_progress.pk,
    }
    assert [row["enrollment_id"] for row in body["non_attempts"]] == [active_missing.pk]
    assert inactive_missing.pk not in {
        row["enrollment_id"] for row in body["attempts"] + body["non_attempts"]
    }

    response = client.get(f"{_url(course, quiz)}?page=1&state=no_attempt")
    body = response.json()
    assert body["attempts"] == []
    assert [row["enrollment_id"] for row in body["non_attempts"]] == [active_missing.pk]
    assert body["pagination"]["total_rows"] == 1

    response = client.get(f"{_url(course, quiz)}?page=1&state=in_progress")
    body = response.json()
    assert [row["enrollment_id"] for row in body["attempts"]] == [inactive_progress.pk]
    assert body["non_attempts"] == []
    assert body["pagination"]["total_rows"] == 1


@pytest.mark.django_db
def test_paged_attempt_list_searches_visible_names_and_reports_filter_counts(
    course: Course,
    connection: LmsConnection,
    quiz: Quiz,
    instructor: User,
) -> None:
    matching = _enrollment(course, connection, key="matching", name="Needle Learner")
    _enrollment(course, connection, key="other-a", name="Other Alpha")
    _enrollment(course, connection, key="other-b", name="Other Beta")
    _attempt(quiz, matching, QuizAttempt.State.SUBMITTED)

    response = _client(instructor).get(f"{_url(course, quiz)}?page=1&q=needle")
    assert response.status_code == 200, response.content
    body = response.json()
    assert [row["enrollment_id"] for row in body["attempts"]] == [matching.pk]
    assert body["pagination"]["total_rows"] == 3
    assert body["pagination"]["matching_rows"] == 1


@pytest.mark.django_db
def test_paged_attempt_list_anonymous_courses_search_and_sort_only_visible_anonymous_ids(
    course: Course,
    connection: LmsConnection,
    quiz: Quiz,
    instructor: User,
) -> None:
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    first_by_anonymous_id = _enrollment(
        course,
        connection,
        key="zed",
        name="Zed Hidden",
        anon_id="AA00 AA00",
    )
    _enrollment(
        course,
        connection,
        key="alpha",
        name="Alpha Hidden",
        anon_id="ZZ99 ZZ99",
    )

    response = _client(instructor).get(f"{_url(course, quiz)}?page=1&page_size=1")
    assert response.status_code == 200, response.content
    body = response.json()
    assert [row["enrollment_id"] for row in body["non_attempts"]] == [first_by_anonymous_id.pk]
    assert body["non_attempts"][0]["student_name"] == "AA00 AA00"
    assert body["non_attempts"][0]["student_name_is_person"] is False

    response = _client(instructor).get(f"{_url(course, quiz)}?page=1&q=Zed%20Hidden")
    assert response.json()["pagination"]["matching_rows"] == 0
    response = _client(instructor).get(f"{_url(course, quiz)}?page=1&q=zz99")
    body = response.json()
    assert body["pagination"]["matching_rows"] == 1
    assert body["non_attempts"][0]["student_name"] == "ZZ99 ZZ99"


@pytest.mark.django_db
def test_paged_attempt_list_clamps_out_of_range_pages_to_the_last_page(
    course: Course,
    connection: LmsConnection,
    quiz: Quiz,
    instructor: User,
) -> None:
    for index in range(3):
        _enrollment(course, connection, key=f"row-{index}", name=f"Learner {index}")

    response = _client(instructor).get(f"{_url(course, quiz)}?page=9&page_size=2")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["pagination"]["page"] == 2
    assert body["pagination"]["total_pages"] == 2
    assert len(body["non_attempts"]) == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "suffix",
    [
        "page=0",
        "page=abc",
        "page=1&page_size=0",
        "page=1&page_size=201",
        "page=1&state=bogus",
        "page=1&q=" + "x" * 101,
        "state=no_attempt",
        "page_size=50",
        "q=abc",
    ],
)
def test_staff_attempt_page_parameters_are_validated(
    course: Course,
    quiz: Quiz,
    instructor: User,
    suffix: str,
) -> None:
    response = _client(instructor).get(f"{_url(course, quiz)}?{suffix}")
    assert response.status_code == 400


@pytest.mark.django_db
def test_unpaged_attempt_list_preserves_legacy_full_response(
    course: Course,
    connection: LmsConnection,
    quiz: Quiz,
    instructor: User,
) -> None:
    started = _enrollment(course, connection, key="started", name="Started Learner")
    missing = _enrollment(course, connection, key="missing", name="Missing Learner")
    _attempt(quiz, started, QuizAttempt.State.SUBMITTED)

    response = _client(instructor).get(_url(course, quiz))
    assert response.status_code == 200, response.content
    body = response.json()
    assert [row["enrollment_id"] for row in body["attempts"]] == [started.pk]
    assert [row["enrollment_id"] for row in body["non_attempts"]] == [missing.pk]
    assert body["pagination"] is None
