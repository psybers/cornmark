"""Canvas-metadata sync prompts for quizzes (ADR 0076).

Covers prompt creation on provider changes, the override-only rule for
date prompts, the remember-decision rule, accept-clears-override
resolution, and the staff API surface.
"""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.adapter import ProviderAssignment
from apps.lms.models import Assignment
from apps.quizzes import services, sync_prompts
from apps.quizzes.models import Quiz, QuizSyncPrompt
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/quiz-sync-prompts"

OLD_DUE = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
NEW_DUE = datetime(2026, 3, 8, 12, 0, tzinfo=UTC)
NEWER_DUE = datetime(2026, 3, 15, 12, 0, tzinfo=UTC)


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
        due_at=OLD_DUE,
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
    # A due override makes date prompts meaningful (ADR 0076).
    return services.create_quiz(course=course, assignment=assignment, due_at=OLD_DUE)


def _provider(due_at: datetime | None = NEW_DUE, points: str = "10") -> ProviderAssignment:
    return ProviderAssignment(
        provider_assignment_id="ext-q1",
        course_id="c1",
        name="Quiz 1",
        points_possible=Decimal(points),
        due_at=due_at,
    )


def _record(
    assignment: Assignment,
    provider: ProviderAssignment,
    changed: dict[str, object],
) -> None:
    sync_prompts.record_assignment_changes(
        assignment=assignment, provider_assignment=provider, changed_fields=changed
    )


# --- detection / remember semantics -----------------------------------------


@pytest.mark.django_db
def test_change_creates_pending_prompts(quiz: Quiz, assignment: Assignment) -> None:
    _record(
        assignment,
        _provider(points="20"),
        {"due_at": OLD_DUE, "points_possible": Decimal("10")},
    )
    prompts = QuizSyncPrompt.objects.filter(quiz=quiz)
    assert prompts.count() == 2
    due = prompts.get(field=QuizSyncPrompt.Field.DUE_AT)
    assert due.status == QuizSyncPrompt.Status.PENDING
    assert due.provider_value == NEW_DUE.isoformat()
    assert due.previous_provider_value == OLD_DUE.isoformat()
    points = prompts.get(field=QuizSyncPrompt.Field.POINTS_POSSIBLE)
    assert points.provider_value == "20.00"
    assert points.previous_provider_value == "10.00"


@pytest.mark.django_db
def test_no_quiz_no_prompts(assignment: Assignment) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    assert QuizSyncPrompt.objects.count() == 0


@pytest.mark.django_db
def test_no_override_no_date_prompt(course: Course, assignment: Assignment) -> None:
    """An unset override already tracks Canvas — nothing to decide."""
    quiz = services.create_quiz(course=course, assignment=assignment)
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    assert not QuizSyncPrompt.objects.filter(quiz=quiz, field=QuizSyncPrompt.Field.DUE_AT).exists()
    # Points prompts are unaffected by overrides.
    _record(assignment, _provider(points="20"), {"points_possible": Decimal("10")})
    assert QuizSyncPrompt.objects.filter(
        quiz=quiz, field=QuizSyncPrompt.Field.POINTS_POSSIBLE
    ).exists()


@pytest.mark.django_db
def test_dismissed_prompt_not_reasked_for_same_value(
    quiz: Quiz, assignment: Assignment, instructor: User
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="dismiss", actor=instructor)
    # Same provider value on the next sync: decision remembered.
    _record(assignment, _provider(), {"due_at": NEW_DUE})
    prompt.refresh_from_db()
    assert prompt.status == QuizSyncPrompt.Status.DISMISSED
    assert prompt.decided_by == instructor


@pytest.mark.django_db
def test_provider_change_reopens_dismissed_prompt(
    quiz: Quiz, assignment: Assignment, instructor: User
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="dismiss", actor=instructor)
    # Canvas moves the date again -> ask again.
    _record(assignment, _provider(due_at=NEWER_DUE), {"due_at": NEW_DUE})
    prompt.refresh_from_db()
    assert prompt.status == QuizSyncPrompt.Status.PENDING
    assert prompt.provider_value == NEWER_DUE.isoformat()
    assert prompt.previous_provider_value == NEW_DUE.isoformat()
    assert prompt.decided_by is None


@pytest.mark.django_db
def test_unchanged_sync_leaves_pending_prompt(quiz: Quiz, assignment: Assignment) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    # A repeat sync reporting the same provider value does not churn it.
    _record(assignment, _provider(), {"due_at": NEW_DUE})
    prompt.refresh_from_db()
    assert prompt.status == QuizSyncPrompt.Status.PENDING
    assert prompt.provider_value == NEW_DUE.isoformat()


# --- resolution ---------------------------------------------------------------


@pytest.mark.django_db
def test_accept_clears_override_to_match_canvas(
    quiz: Quiz, assignment: Assignment, instructor: User
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="accept", actor=instructor)
    quiz.refresh_from_db()
    # Accept clears the override: the effective window now tracks Canvas.
    assert quiz.due_at is None
    assert quiz.effective_window()[1] == assignment.due_at
    prompt.refresh_from_db()
    assert prompt.status == QuizSyncPrompt.Status.ACCEPTED


@pytest.mark.django_db
def test_accept_open_at_clears_override(
    course: Course, assignment: Assignment, instructor: User
) -> None:
    open_at = OLD_DUE
    quiz = services.create_quiz(course=course, assignment=assignment, open_at=open_at)
    _record(assignment, _provider(), {"unlock_at": None})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz, field=QuizSyncPrompt.Field.OPEN_AT)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="accept", actor=instructor)
    quiz.refresh_from_db()
    assert quiz.open_at is None


@pytest.mark.django_db
def test_accept_points_rejected(quiz: Quiz, assignment: Assignment, instructor: User) -> None:
    _record(assignment, _provider(points="20"), {"points_possible": Decimal("10")})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz, field=QuizSyncPrompt.Field.POINTS_POSSIBLE)
    with pytest.raises(exceptions.ValidationError):
        sync_prompts.resolve_sync_prompt(prompt=prompt, action="accept", actor=instructor)
    prompt.refresh_from_db()
    assert prompt.status == QuizSyncPrompt.Status.PENDING


@pytest.mark.django_db
def test_double_resolve_conflicts(quiz: Quiz, assignment: Assignment, instructor: User) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    sync_prompts.resolve_sync_prompt(prompt=prompt, action="dismiss", actor=instructor)
    with pytest.raises(ConflictError):
        sync_prompts.resolve_sync_prompt(prompt=prompt, action="accept", actor=instructor)


@pytest.mark.django_db
def test_invalid_action_rejected(quiz: Quiz, assignment: Assignment) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    with pytest.raises(exceptions.ValidationError):
        sync_prompts.resolve_sync_prompt(prompt=prompt, action="maybe", actor=None)


# --- API ---------------------------------------------------------------------


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _url(course: Course) -> str:
    return BASE.format(course=course.pk) + "/"


def _resolve(course: Course, prompt: QuizSyncPrompt) -> str:
    return f"{_url(course)}{prompt.pk}/resolve/"


@pytest.mark.django_db
def test_api_list_and_resolve(
    course: Course, members: None, instructor: User, ta: User, quiz: Quiz, assignment: Assignment
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    for user in (instructor, ta):
        listed = _client(user).get(_url(course))
        assert listed.status_code == 200
        rows = listed.json()
        assert [row["id"] for row in rows] == [prompt.pk]
        assert rows[0]["field"] == "due_at"
        assert rows[0]["quiz_value"] == OLD_DUE.isoformat()
    response = _client(instructor).post(
        _resolve(course, prompt), {"action": "accept"}, content_type="application/json"
    )
    assert response.status_code == 200
    assert response.json()["quiz_id"] == quiz.pk
    quiz.refresh_from_db()
    assert quiz.due_at is None


@pytest.mark.django_db
def test_api_requires_membership(
    course: Course, members: None, outsider: User, quiz: Quiz, assignment: Assignment
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    assert _client(outsider).get(_url(course)).status_code == 404
    assert (
        _client(outsider)
        .post(_resolve(course, prompt), {"action": "dismiss"}, content_type="application/json")
        .status_code
        == 404
    )


@pytest.mark.django_db
def test_api_resolve_validates_action(
    course: Course, members: None, instructor: User, quiz: Quiz, assignment: Assignment
) -> None:
    _record(assignment, _provider(), {"due_at": OLD_DUE})
    prompt = QuizSyncPrompt.objects.get(quiz=quiz)
    response = _client(instructor).post(
        _resolve(course, prompt), {"action": "bogus"}, content_type="application/json"
    )
    assert response.status_code == 400
