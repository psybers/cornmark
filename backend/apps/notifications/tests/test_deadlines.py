"""Deadline reminder and digest tests (ADR 0141).

Covers the opt-in preference defaults, reminder scheduling/dedupe,
per-learner effective-deadline variations (quiz/project/PDF
extensions), completion-state suppression, not-yet-open and past-due
boundaries, digest frequency/period gating, worker-side eligibility
re-checks, and cross-learner isolation. Mail is captured with Django's
locmem backend; ``on_commit`` callbacks are executed via the capture
fixture, and Celery runs eagerly in tests, so a queued intent is
delivered end-to-end inside ``django_capture_on_commit_callbacks``.
"""

import json
from datetime import UTC, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.notifications import deadlines
from apps.notifications import services as notification_services
from apps.notifications.models import NotificationOutbox, NotificationPreference

PREFS_URL = "/api/v1/notifications/preferences/"
CSRF_URL = "/api/v1/auth/csrf/"
LOGIN_URL = "/api/v1/auth/login/"


@pytest.fixture(autouse=True)
def _locmem_email(settings: Any) -> None:
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


@pytest.fixture(autouse=True)
def _stub_env_images(monkeypatch: pytest.MonkeyPatch) -> None:
    """Match the projects-test env-image stub so publish never builds."""
    from apps.projects import envbuild

    monkeypatch.setattr(
        envbuild,
        "environment_image",
        lambda version: "cornmark-runner-env:py3.13-test",
    )


def _outbox() -> list[Any]:
    from django.core import mail

    return list(mail.outbox)


def _emails_to(email: str) -> list[Any]:
    return [m for m in _outbox() if m.to == [email]]


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    response = client.get(CSRF_URL)
    assert response.status_code == 200
    return str(_json(response)["csrf_token"])


def _send(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    kwargs: dict[str, Any] = {"HTTP_X_CSRFTOKEN": _csrf_token(client)}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    return client.generic(method, url, **cast(Any, kwargs))


# --- fixtures ---------------------------------------------------------------


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101", lms_time_zone="America/New_York")


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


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
def opted_in(learner: User) -> User:
    notification_services.update_preferences(learner, data={"learner_deadline_reminder": True})
    return learner


# --- helpers ----------------------------------------------------------------


def _make_quiz(course: Course, name: str, **kwargs: Any) -> Any:
    from apps.quizzes.models import Quiz

    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-quiz-{name}",
        name=name,
        points_possible=Decimal("10"),
        **{k: v for k, v in kwargs.items() if k in ("unlock_at", "due_at")},
    )
    quiz_kwargs = {k: v for k, v in kwargs.items() if k not in ("unlock_at", "due_at")}
    quiz_kwargs.setdefault("state", Quiz.State.PUBLISHED)
    return Quiz.objects.create(course=course, assignment=assignment, **quiz_kwargs)


def _make_pdf(course: Course, name: str, **kwargs: Any) -> Any:
    from apps.pdfassignments.models import PdfAssignment

    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-pdf-{name}",
        name=name,
        points_possible=Decimal("10"),
        **{k: v for k, v in kwargs.items() if k in ("unlock_at", "due_at")},
    )
    pdf_kwargs = {k: v for k, v in kwargs.items() if k not in ("unlock_at", "due_at")}
    pdf_kwargs.setdefault("state", PdfAssignment.State.PUBLISHED)
    return PdfAssignment.objects.create(course=course, assignment=assignment, **pdf_kwargs)


def _published_project(course: Course, name: str, owner: User, **kwargs: Any) -> Any:
    from apps.projects import services as project_services
    from apps.projects.models import ProjectTest

    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-proj-{name}",
        name=name,
        points_possible=Decimal("10"),
    )
    kwargs.setdefault("open_at", timezone.now() - timedelta(days=1))
    kwargs.setdefault("due_at", timezone.now() + timedelta(hours=23))
    project = project_services.create_project(course=course, assignment=assignment, **kwargs)
    project_services.create_test(
        project=project,
        name="unit",
        kind=ProjectTest.Kind.UNIT_TEST,
        points=Decimal("10.00"),
        source="def test_x(): pass",
    )
    project_services.publish_project(project=project, actor=owner)
    project.refresh_from_db()
    return project


def _sweep_reminders() -> dict[str, int]:
    return deadlines.sweep_deadline_reminders()


# --- reminder scheduling ------------------------------------------------------


def test_reminder_opt_in_default_off_sends_nothing(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
) -> None:
    _make_quiz(course, "Quiz 1", due_at=timezone.now() + timedelta(hours=23))
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts == {"quiz": 0, "project": 0, "pdf_assignment": 0}
    assert _outbox() == []
    assert NotificationOutbox.objects.count() == 0


def test_reminder_queued_once_when_opted_in(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    due = timezone.now() + timedelta(hours=23)
    _make_quiz(course, "Quiz 1", due_at=due)
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["quiz"] == 1
    emails = _emails_to("learner@example.com")
    assert len(emails) == 1
    body = str(emails[0].body)
    assert "Quiz 1" in body
    assert "Bio 101" in body
    assert f"/learner/courses/{course.pk}/quizzes/" in body
    assert "grades" in body  # only the no-grades disclaimer
    # Staff receive nothing: the reminder is learner-only.
    assert _emails_to("instructor@example.com") == []

    # Overlapping second scan: the dedupe key prevents a second email.
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["quiz"] == 0
    assert len(_emails_to("learner@example.com")) == 1


def test_reminder_skips_far_future_past_and_unopened(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    now = timezone.now()
    _make_quiz(course, "Far Quiz", due_at=now + timedelta(hours=25))
    _make_quiz(course, "Past Quiz", due_at=now - timedelta(hours=1))
    _make_quiz(
        course,
        "Unopened Quiz",
        open_at=now + timedelta(hours=2),
        due_at=now + timedelta(hours=23),
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["quiz"] == 0
    assert _outbox() == []


def test_reminder_exact_deadline_boundaries(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deadlines are instants compared in UTC: exactly now+lead is inside
    the window; exactly now is not."""
    now = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: now)
    _make_quiz(course, "Edge Quiz", due_at=now + deadlines.REMINDER_LEAD)
    _make_quiz(course, "Now Quiz", due_at=now)
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["quiz"] == 1
    emails = _emails_to("learner@example.com")
    assert len(emails) == 1
    assert "Edge Quiz" in str(emails[0].body)


def test_reminder_skips_submitted_quiz_but_not_in_progress(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    connection: LmsConnection,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    from apps.accounts.testutils import approved_learner_link as link
    from apps.lms.models import Student as StudentModel
    from apps.quizzes.models import QuizAttempt

    due = timezone.now() + timedelta(hours=23)
    submitted_quiz = _make_quiz(course, "Submitted Quiz", due_at=due)
    open_quiz = _make_quiz(course, "Open Quiz", due_at=due)
    QuizAttempt.objects.create(
        quiz=submitted_quiz, enrollment=enrollment, state=QuizAttempt.State.SUBMITTED
    )
    QuizAttempt.objects.create(
        quiz=open_quiz, enrollment=enrollment, state=QuizAttempt.State.IN_PROGRESS
    )
    # A second learner with no attempts is reminded for both quizzes.
    other_enrollment = Enrollment.objects.create(
        course=course,
        student=StudentModel.objects.create(
            connection=connection, provider_user_id="stu-2", name="Second Student"
        ),
    )
    other = User.objects.create_user(email="second@example.com", password="pw")
    link(user=other, enrollment=other_enrollment, name="Second")
    notification_services.update_preferences(other, data={"learner_deadline_reminder": True})

    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    emails = _emails_to("learner@example.com")
    # In-progress attempt still needs submitting before the deadline.
    assert len(emails) == 1
    assert "Open Quiz" in str(emails[0].body)
    # The unsubmitted second learner is reminded for both.
    assert len(_emails_to("second@example.com")) == 2
    assert counts["quiz"] == 3


def test_reminder_uses_quiz_extension_deadline(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    """The learner's effective deadline — not the base deadline — drives
    both timing and content."""
    from apps.quizzes.models import QuizExtension

    # The extension moves this learner's deadline later within the
    # window; max() makes the extension the effective deadline.
    base_due = timezone.now() + timedelta(hours=20)
    extended = timezone.now() + timedelta(hours=23)
    quiz = _make_quiz(course, "Extended Quiz", due_at=base_due)
    QuizExtension.objects.create(quiz=quiz, enrollment=enrollment, extended_due_at=extended)
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["quiz"] == 1
    outbox_row = NotificationOutbox.objects.get()
    assert outbox_row.context is not None
    assert outbox_row.context["due_at"] == extended.isoformat()


def test_reminder_extension_beyond_window_defers(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    """An extension that moves the deadline past the lead window defers
    the reminder — the learner is not warned against the base deadline
    they no longer have."""
    from apps.quizzes.models import QuizExtension

    quiz = _make_quiz(course, "Deferred Quiz", due_at=timezone.now() + timedelta(hours=20))
    QuizExtension.objects.create(
        quiz=quiz,
        enrollment=enrollment,
        extended_due_at=timezone.now() + timedelta(hours=30),
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["quiz"] == 0
    assert _outbox() == []


def test_reminder_extension_on_other_learner_does_not_apply(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    connection: LmsConnection,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    from apps.quizzes.models import QuizExtension

    # Base deadline outside the window; someone else's extension must not
    # pull this learner into it.
    quiz = _make_quiz(course, "Base Quiz", due_at=timezone.now() + timedelta(hours=30))
    other_student = Student.objects.create(
        connection=connection, provider_user_id="stu-9", name="Other Student"
    )
    other_enrollment = Enrollment.objects.create(course=course, student=other_student)
    QuizExtension.objects.create(
        quiz=quiz,
        enrollment=other_enrollment,
        extended_due_at=timezone.now() + timedelta(hours=23),
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["quiz"] == 0
    assert _outbox() == []


def test_reminder_moved_deadline_requeues_with_new_key(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    quiz = _make_quiz(course, "Moving Quiz", due_at=timezone.now() + timedelta(hours=23))
    with django_capture_on_commit_callbacks(execute=True):
        assert _sweep_reminders()["quiz"] == 1
    assert len(_emails_to("learner@example.com")) == 1
    # Staff move the deadline later (still inside the window): the new
    # deadline produces a fresh reminder exactly once.
    quiz.due_at = timezone.now() + timedelta(hours=20)
    quiz.save(update_fields=["due_at"])
    with django_capture_on_commit_callbacks(execute=True):
        assert _sweep_reminders()["quiz"] == 1
        assert _sweep_reminders()["quiz"] == 0
    assert len(_emails_to("learner@example.com")) == 2


# --- projects and PDF assignments -------------------------------------------


def test_reminder_project_without_attempts(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
    instructor: User,
) -> None:
    _published_project(course, "Project 1", instructor)
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["project"] == 1
    body = str(_emails_to("learner@example.com")[0].body)
    assert "Project 1" in body
    assert f"/learner/courses/{course.pk}/code-projects/" in body


def test_reminder_project_skips_existing_attempt_and_released(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
    instructor: User,
) -> None:
    from apps.projects.models import CodeAttempt, ProjectRelease

    attempted = _published_project(course, "Attempted Project", instructor)
    CodeAttempt.objects.create(
        project=attempted,
        enrollment=enrollment,
        project_version=attempted.active_version,
        attempt_number=1,
        state=CodeAttempt.State.COMPLETED,
    )
    released = _published_project(course, "Released Project", instructor)
    ProjectRelease.objects.create(
        project=released, released_at=timezone.now(), released_by=instructor
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["project"] == 0
    assert _outbox() == []


def test_reminder_project_group_submission_covers_members(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    connection: LmsConnection,
    enrollment: Enrollment,
    opted_in: User,
    instructor: User,
) -> None:
    """A teammate's group submission means the group has submitted — the
    member who never personally uploaded is not reminded."""
    from apps.projects.models import (
        CodeAttempt,
        ProjectGroup,
        ProjectGroupMember,
    )

    project = _published_project(
        course, "Group Project", instructor, group_submissions=True, group_max_size=3
    )
    group = ProjectGroup.objects.create(project=project)
    teammate_student = Student.objects.create(
        connection=connection, provider_user_id="stu-3", name="Teammate Student"
    )
    teammate_enrollment = Enrollment.objects.create(course=course, student=teammate_student)
    ProjectGroupMember.objects.create(group=group, project=project, enrollment=enrollment)
    ProjectGroupMember.objects.create(group=group, project=project, enrollment=teammate_enrollment)
    CodeAttempt.objects.create(
        project=project,
        enrollment=teammate_enrollment,
        group=group,
        project_version=project.active_version,
        attempt_number=1,
        state=CodeAttempt.State.COMPLETED,
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["project"] == 0
    assert _outbox() == []


def test_reminder_project_extension_deadline(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
    instructor: User,
) -> None:
    from apps.projects.models import ProjectExtension

    project = _published_project(
        course, "Extended Project", instructor, due_at=timezone.now() + timedelta(hours=20)
    )
    ProjectExtension.objects.create(
        project=project,
        enrollment=enrollment,
        extended_due_at=timezone.now() + timedelta(hours=23),
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["project"] == 1
    outbox_row = NotificationOutbox.objects.get()
    assert outbox_row.context is not None


def test_reminder_pdf_assignment_states(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    from apps.lms.models import Submission

    due = timezone.now() + timedelta(hours=23)
    open_pdf_obj = _make_pdf(course, "Open PDF", due_at=due)
    submitted_pdf = _make_pdf(course, "Submitted PDF", due_at=due)
    excluded_pdf = _make_pdf(course, "Excluded PDF", due_at=due)
    Submission.objects.create(
        assignment=submitted_pdf.assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
    )
    Submission.objects.create(
        assignment=excluded_pdf.assignment,
        enrollment=enrollment,
        state=Submission.State.EXCLUDED,
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["pdf_assignment"] == 1
    body = str(_emails_to("learner@example.com")[0].body)
    assert "Open PDF" in body
    # The learner route resolves the PdfAssignment primary key, not the
    # linked LMS assignment id.
    assert f"/learner/courses/{course.pk}/assignments/{open_pdf_obj.pk}" in body


def test_reminder_pdf_extension_and_lms_inherited_due(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    """PDF assignments inherit the LMS-cached due when no override is set."""
    from apps.pdfassignments.models import PdfAssignmentExtension

    inherited = _make_pdf(course, "Inherited PDF", due_at=timezone.now() + timedelta(hours=23))
    # ``due_at`` above landed on the LMS assignment cache, not the override.
    assert inherited.due_at is None
    extended_pdf = _make_pdf(course, "Extended PDF")
    extended_pdf.assignment.due_at = timezone.now() + timedelta(hours=20)
    extended_pdf.assignment.save(update_fields=["due_at"])
    PdfAssignmentExtension.objects.create(
        pdf_assignment=extended_pdf,
        enrollment=enrollment,
        extended_due_at=timezone.now() + timedelta(hours=22),
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["pdf_assignment"] == 2


def test_reminder_pdf_skips_grade_released(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
    instructor: User,
) -> None:
    """Release closes submission intake, so a released assignment is not actionable."""
    from apps.pdfassignments.models import PdfAssignmentGradeRelease

    released_pdf = _make_pdf(course, "Released PDF", due_at=timezone.now() + timedelta(hours=23))
    PdfAssignmentGradeRelease.objects.create(
        pdf_assignment=released_pdf,
        released_at=timezone.now(),
        released_by=instructor,
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["pdf_assignment"] == 0
    assert _emails_to("learner@example.com") == []


# --- worker-side re-checks ----------------------------------------------------


def _queue_one_reminder(course: Course, name: str = "Recheck Quiz") -> NotificationOutbox:
    due = timezone.now() + timedelta(hours=23)
    quiz = _make_quiz(course, name, due_at=due)
    counts = _sweep_reminders()
    assert counts["quiz"] == 1
    row = NotificationOutbox.objects.get(kind="learner_deadline_reminder")
    assert quiz.pk is not None
    return row


def test_recheck_suppresses_when_preference_turned_off(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    row = _queue_one_reminder(course)
    notification_services.update_preferences(opted_in, data={"learner_deadline_reminder": False})
    assert not notification_services.process_outbox_email(row.pk, processing_task_id="t1")
    row.refresh_from_db()
    assert row.suppressed_at is not None
    assert row.sent_at is None
    assert _outbox() == []


def test_recheck_suppresses_when_deadline_moved(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    row = _queue_one_reminder(course)
    from apps.quizzes.models import Quiz

    quiz = Quiz.objects.get()
    quiz.due_at = timezone.now() + timedelta(hours=10)
    quiz.save(update_fields=["due_at"])
    assert not notification_services.process_outbox_email(row.pk, processing_task_id="t1")
    row.refresh_from_db()
    assert row.suppressed_at is not None
    assert _outbox() == []


def test_recheck_suppresses_when_enrollment_inactive(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    row = _queue_one_reminder(course)
    enrollment.state = Enrollment.State.INACTIVE
    enrollment.save(update_fields=["state"])
    assert not notification_services.process_outbox_email(row.pk, processing_task_id="t1")
    row.refresh_from_db()
    assert row.suppressed_at is not None
    assert _outbox() == []


def test_recheck_allows_and_delivers_when_nothing_changed(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    row = _queue_one_reminder(course)
    assert notification_services.process_outbox_email(row.pk, processing_task_id="t1")
    row.refresh_from_db()
    assert row.sent_at is not None
    assert len(_emails_to("learner@example.com")) == 1


def test_recheck_suppresses_after_quiz_submission(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    """A learner who submits while delivery is delayed must not get stale copy."""
    from apps.quizzes.models import QuizAttempt

    row = _queue_one_reminder(course)
    QuizAttempt.objects.create(
        quiz_id=int((row.context or {})["item_id"]),
        enrollment=enrollment,
        state=QuizAttempt.State.SUBMITTED,
        submitted_at=timezone.now(),
    )
    assert not notification_services.process_outbox_email(row.pk, processing_task_id="t1")
    row.refresh_from_db()
    assert row.suppressed_at is not None
    assert row.sent_at is None
    assert _outbox() == []


def test_recheck_suppresses_after_grade_release(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
    instructor: User,
) -> None:
    from apps.quizzes.models import QuizRelease

    row = _queue_one_reminder(course)
    QuizRelease.objects.create(
        quiz_id=int((row.context or {})["item_id"]),
        released_at=timezone.now(),
        released_by=instructor,
    )
    assert not notification_services.process_outbox_email(row.pk, processing_task_id="t1")
    row.refresh_from_db()
    assert row.suppressed_at is not None
    assert row.sent_at is None
    assert _outbox() == []


def test_suppressed_rows_are_not_redispatched(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    row = _queue_one_reminder(course)
    notification_services.update_preferences(opted_in, data={"learner_deadline_reminder": False})
    notification_services.process_outbox_email(row.pk, processing_task_id="t1")
    row.refresh_from_db()
    assert row.suppressed_at is not None
    publish = Mock()
    monkeypatch.setattr("apps.notifications.tasks.deliver_outbox_email.delay", publish)
    # Rewind the dispatch markers so only the terminal state can exclude it.
    NotificationOutbox.objects.filter(pk=row.pk).update(last_dispatch_at=None)
    assert notification_services.sweep_outbox_dispatches() == 0
    publish.assert_not_called()


# --- digests ------------------------------------------------------------------


def _digest_time(hour: int = 14, weekday: int = 0) -> Any:
    """A fixed UTC instant at ``hour`` on a Monday (2026-12-21)."""
    from datetime import datetime as dt

    base = dt(2026, 12, 21, hour, tzinfo=UTC)  # a Monday
    while base.weekday() != weekday:
        base += timedelta(days=1)
    return base


def test_digest_off_by_default(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _digest_time()
    monkeypatch.setattr(timezone, "now", lambda: now)
    _make_quiz(course, "Digest Quiz", due_at=now + timedelta(days=2))
    with django_capture_on_commit_callbacks(execute=True):
        counts = deadlines.send_due_digests()
    assert counts == {"daily": 0, "weekly": 0}
    assert _outbox() == []


def test_digest_daily_lists_actionable_items(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    instructor: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _digest_time()
    monkeypatch.setattr(timezone, "now", lambda: now)
    notification_services.update_preferences(learner, data={"learner_digest_frequency": "daily"})
    _make_quiz(course, "Soon Quiz", due_at=now + timedelta(days=2))
    _make_quiz(course, "Far Quiz", due_at=now + timedelta(days=9))  # beyond horizon
    _published_project(course, "Digest Project", instructor, due_at=now + timedelta(days=3))
    with django_capture_on_commit_callbacks(execute=True):
        counts = deadlines.send_due_digests()
    assert counts["daily"] == 1
    emails = _emails_to("learner@example.com")
    assert len(emails) == 1
    body = str(emails[0].body)
    assert "Bio 101" in body
    assert "Soon Quiz" in body
    assert "Digest Project" in body
    assert "Far Quiz" not in body
    assert f"/learner/courses/{course.pk}/quizzes/" in body
    assert f"/learner/courses/{course.pk}/code-projects/" in body


def test_digest_send_hour_gate_and_dedupe(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notification_services.update_preferences(learner, data={"learner_digest_frequency": "daily"})
    early = _digest_time(hour=deadlines.DIGEST_SEND_HOUR_UTC - 1)
    monkeypatch.setattr(timezone, "now", lambda: early)
    _make_quiz(course, "Timed Quiz", due_at=early + timedelta(days=2))
    with django_capture_on_commit_callbacks(execute=True):
        assert deadlines.send_due_digests()["daily"] == 0
    assert _outbox() == []
    # At the send hour the digest goes out exactly once for the period.
    ontime = _digest_time(hour=deadlines.DIGEST_SEND_HOUR_UTC)
    monkeypatch.setattr(timezone, "now", lambda: ontime)
    with django_capture_on_commit_callbacks(execute=True):
        assert deadlines.send_due_digests()["daily"] == 1
        assert deadlines.send_due_digests()["daily"] == 0
    assert len(_emails_to("learner@example.com")) == 1


def test_digest_weekly_only_on_monday(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notification_services.update_preferences(learner, data={"learner_digest_frequency": "weekly"})
    tuesday = _digest_time(weekday=1)
    monkeypatch.setattr(timezone, "now", lambda: tuesday)
    _make_quiz(course, "Weekly Quiz", due_at=tuesday + timedelta(days=2))
    with django_capture_on_commit_callbacks(execute=True):
        assert deadlines.send_due_digests()["weekly"] == 0
    monday = _digest_time(weekday=0)
    monkeypatch.setattr(timezone, "now", lambda: monday)
    with django_capture_on_commit_callbacks(execute=True):
        assert deadlines.send_due_digests()["weekly"] == 1
    assert len(_emails_to("learner@example.com")) == 1
    assert "weekly" in str(_emails_to("learner@example.com")[0].subject)


def test_digest_empty_when_nothing_actionable(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _digest_time()
    monkeypatch.setattr(timezone, "now", lambda: now)
    notification_services.update_preferences(learner, data={"learner_digest_frequency": "daily"})
    with django_capture_on_commit_callbacks(execute=True):
        counts = deadlines.send_due_digests()
    assert counts["daily"] == 0
    # No dedupe claim either: the learner can still receive a same-day
    # digest if an item becomes due-actionable later that day.
    assert NotificationOutbox.objects.count() == 0


def test_digest_marks_not_yet_open_items(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _digest_time()
    monkeypatch.setattr(timezone, "now", lambda: now)
    notification_services.update_preferences(learner, data={"learner_digest_frequency": "daily"})
    _make_quiz(
        course,
        "Future Quiz",
        open_at=now + timedelta(days=1),
        due_at=now + timedelta(days=3),
    )
    with django_capture_on_commit_callbacks(execute=True):
        assert deadlines.send_due_digests()["daily"] == 1
    body = str(_emails_to("learner@example.com")[0].body)
    assert "Future Quiz" in body
    assert "opens" in body


def test_digest_recheck_suppresses_after_preference_change(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _digest_time()
    monkeypatch.setattr(timezone, "now", lambda: now)
    notification_services.update_preferences(learner, data={"learner_digest_frequency": "daily"})
    _make_quiz(course, "Recheck Digest Quiz", due_at=now + timedelta(days=2))
    assert deadlines.send_due_digests()["daily"] == 1
    row = NotificationOutbox.objects.get(kind="learner_digest")
    notification_services.update_preferences(learner, data={"learner_digest_frequency": "off"})
    assert not notification_services.process_outbox_email(row.pk, processing_task_id="t1")
    row.refresh_from_db()
    assert row.suppressed_at is not None
    assert _outbox() == []


def test_digest_excludes_users_without_active_enrollment(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A user with the preference on but no approved active enrollment
    never receives deadline content for courses they cannot see."""
    now = _digest_time()
    monkeypatch.setattr(timezone, "now", lambda: now)
    outsider = User.objects.create_user(email="outsider@example.com", password="pw")
    notification_services.update_preferences(outsider, data={"learner_digest_frequency": "daily"})
    notification_services.update_preferences(learner, data={"learner_digest_frequency": "daily"})
    _make_quiz(course, "Isolated Quiz", due_at=now + timedelta(days=2))
    with django_capture_on_commit_callbacks(execute=True):
        assert deadlines.send_due_digests()["daily"] == 1
    assert _emails_to("outsider@example.com") == []
    assert len(_emails_to("learner@example.com")) == 1


def test_reminder_excludes_inactive_enrollment_at_scan(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    opted_in: User,
) -> None:
    enrollment.state = Enrollment.State.INACTIVE
    enrollment.save(update_fields=["state"])
    _make_quiz(course, "Inactive Quiz", due_at=timezone.now() + timedelta(hours=23))
    with django_capture_on_commit_callbacks(execute=True):
        counts = _sweep_reminders()
    assert counts["quiz"] == 0
    assert _outbox() == []


# --- preferences API round-trip ------------------------------------------------


def test_preferences_api_round_trips_new_fields(db: None, instructor: User) -> None:
    client = Client(enforce_csrf_checks=True)
    _send(client, "POST", LOGIN_URL, {"email": "instructor@example.com", "password": "pw"})
    doc = _json(client.get(PREFS_URL))
    assert doc["learner_deadline_reminder"] is False
    assert doc["learner_digest_frequency"] == "off"

    response = _send(
        client,
        "PATCH",
        PREFS_URL,
        {"learner_deadline_reminder": True, "learner_digest_frequency": "weekly"},
    )
    assert response.status_code == 200
    doc = _json(response)
    assert doc["learner_deadline_reminder"] is True
    assert doc["learner_digest_frequency"] == "weekly"
    preference = NotificationPreference.objects.get(user=instructor)
    assert preference.learner_deadline_reminder is True
    assert preference.learner_digest_frequency == "weekly"

    assert (
        _send(client, "PATCH", PREFS_URL, {"learner_digest_frequency": "hourly"}).status_code == 400
    )


def test_user_allows_missing_row_defaults(db: None) -> None:
    user = User.objects.create_user(email="fresh@example.com", password="pw")
    assert notification_services.user_allows(user, "learner_assignment_open") is True
    assert notification_services.user_allows(user, "learner_deadline_reminder") is False
    assert deadlines.digest_frequency_for(user) == "off"
    assert user.pk is not None
