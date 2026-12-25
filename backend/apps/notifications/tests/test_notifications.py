"""Email notification system tests.

Covers the preference model/API, the ``notify`` pipeline (preference
gating, dedupe claims, best-effort delivery), recipient resolution for
each event kind, the join-request/release/regrade call-site wiring, and
the open-window sweep. Mail is captured with Django's locmem outbox;
``on_commit`` callbacks are executed via the capture fixture so sends
happen inside the test transaction.
"""

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts import services as registration_services
from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.accounts.testutils import approved_learner_link
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseInvite, CourseMember
from apps.grading import regrade as regrade_services
from apps.grading import services as grading_services
from apps.grading.models import GradingResult
from apps.grading.services import release_exam_grades
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from apps.notifications import services as notification_services
from apps.notifications.models import (
    NotificationDelivery,
    NotificationOutbox,
    NotificationPreference,
)

PREFS_URL = "/api/v1/notifications/preferences/"
CSRF_URL = "/api/v1/auth/csrf/"
LOGIN_URL = "/api/v1/auth/login/"


@pytest.fixture(autouse=True)
def _locmem_email(settings: Any) -> None:
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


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
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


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
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


# --- preferences ------------------------------------------------------------


def test_preferences_default_all_on(db: None, instructor: User) -> None:
    doc = notification_services.preferences_document(instructor)
    assert set(doc) == set(notification_services.PREFERENCE_FIELDS)
    for field in notification_services.BOOLEAN_PREFERENCE_FIELDS:
        expected = field not in notification_services.OPT_IN_PREFERENCE_FIELDS
        assert doc[field] is expected, field
    # Event notifications default on; deadline reminders and digests are
    # opt-in (ADR 0141).
    assert doc["learner_deadline_reminder"] is False
    assert doc["learner_digest_frequency"] == "off"


def test_preferences_update_partial(db: None, instructor: User) -> None:
    doc = notification_services.update_preferences(instructor, data={"staff_join_request": False})
    assert doc["staff_join_request"] is False
    assert doc["learner_grade_release"] is True
    assert doc["learner_submission_receipt"] is True
    preference = NotificationPreference.objects.get(user=instructor)
    assert preference.staff_join_request is False
    assert preference.staff_grade_release is True


def test_preferences_api_get_patch(db: None, instructor: User) -> None:
    client = Client(enforce_csrf_checks=True)
    assert client.get(PREFS_URL).status_code == 401
    _send(client, "POST", LOGIN_URL, {"email": "instructor@example.com", "password": "pw"})

    response = client.get(PREFS_URL)
    assert response.status_code == 200
    doc = _json(response)
    assert doc["staff_regrade_request"] is True

    response = _send(client, "PATCH", PREFS_URL, {"learner_assignment_open": False})
    assert response.status_code == 200
    assert _json(response)["learner_assignment_open"] is False

    response = _send(client, "PATCH", PREFS_URL, {"bogus_kind": True})
    assert response.status_code == 400


def test_audience_flags_staff_learner_and_dual_role(
    db: None,
    course: Course,
    members: None,
    connection: LmsConnection,
    enrollment: Enrollment,
    learner: User,
    instructor: User,
    ta: User,
) -> None:
    # Staff member with no enrollment: staff audience only.
    assert notification_services.audience_flags(instructor) == {
        "staff": True,
        "learner": False,
    }
    assert notification_services.audience_flags(ta) == {"staff": True, "learner": False}
    # Approved enrollment, no membership: learner audience only.
    assert notification_services.audience_flags(learner) == {
        "staff": False,
        "learner": True,
    }
    # Dual role: both audiences (a second enrollment — one approved
    # join per enrollment is enforced).
    other_student = Student.objects.create(
        connection=connection, provider_user_id="stu-2", name="Other"
    )
    other_enrollment = Enrollment.objects.create(course=course, student=other_student)
    approved_learner_link(user=instructor, enrollment=other_enrollment, name="Instructor")
    assert notification_services.audience_flags(instructor) == {
        "staff": True,
        "learner": True,
    }


def test_audience_flags_pending_join_and_inactive_enrollment(
    db: None,
    course: Course,
    members: None,
    connection: LmsConnection,
    enrollment: Enrollment,
) -> None:
    pending = User.objects.create_user(email="pending@example.com", password="pw")
    registration = StudentRegistration.objects.create(
        email=pending.email, name="Pending", password_hash="x", user=pending
    )
    CourseJoinRequest.objects.create(
        registration=registration,
        course=course,
        enrollment=enrollment,
        status=CourseJoinRequest.Status.PENDING,
    )
    assert notification_services.audience_flags(pending) == {
        "staff": False,
        "learner": False,
    }

    # Approved join but the roster enrollment was deactivated: the
    # learner surfaces 404, so no learner audience either.
    inactive = User.objects.create_user(email="inactive@example.com", password="pw")
    approved_learner_link(user=inactive, enrollment=enrollment, name="Inactive")
    enrollment.state = Enrollment.State.INACTIVE
    enrollment.save(update_fields=["state"])
    assert notification_services.audience_flags(inactive) == {
        "staff": False,
        "learner": False,
    }


def test_preferences_api_reports_audiences(
    db: None,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    instructor: User,
) -> None:
    client = Client(enforce_csrf_checks=True)
    _send(client, "POST", LOGIN_URL, {"email": "instructor@example.com", "password": "pw"})
    doc = _json(client.get(PREFS_URL))
    assert doc["audiences"] == {"staff": True, "learner": False}
    # PATCH response carries the same audience block.
    doc = _json(_send(client, "PATCH", PREFS_URL, {"staff_grade_release": False}))
    assert doc["staff_grade_release"] is False
    assert doc["audiences"] == {"staff": True, "learner": False}
    # "audiences" is read-only: rejected as an unknown writable key.
    assert _send(client, "PATCH", PREFS_URL, {"audiences": {"staff": False}}).status_code == 400

    learner_client = Client(enforce_csrf_checks=True)
    _send(
        learner_client,
        "POST",
        LOGIN_URL,
        {"email": "learner@example.com", "password": "pw"},
    )
    doc = _json(learner_client.get(PREFS_URL))
    assert doc["audiences"] == {"staff": False, "learner": True}


# --- notify pipeline ---------------------------------------------------------


def test_notify_sends_when_enabled(
    db: None, django_capture_on_commit_callbacks: Any, instructor: User
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        assert notification_services.notify(
            instructor,
            kind=notification_services.KIND_STAFF_JOIN_REQUEST,
            subject="Hi",
            body="Body",
            dedupe_key="k1",
        )
    assert len(_emails_to("instructor@example.com")) == 1
    assert NotificationDelivery.objects.filter(dedupe_key="k1").exists()


def test_notify_respects_preference(
    db: None, django_capture_on_commit_callbacks: Any, instructor: User
) -> None:
    notification_services.update_preferences(instructor, data={"staff_join_request": False})
    with django_capture_on_commit_callbacks(execute=True):
        assert not notification_services.notify(
            instructor,
            kind=notification_services.KIND_STAFF_JOIN_REQUEST,
            subject="Hi",
            body="Body",
        )
    assert _outbox() == []


def test_notify_dedupe_key_is_at_most_once(
    db: None, django_capture_on_commit_callbacks: Any, instructor: User
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        assert notification_services.notify(
            instructor,
            kind="staff_grade_release",
            subject="S",
            body="B",
            dedupe_key="dup:1",
        )
        # Same key: claim exists → no second send.
        assert not notification_services.notify(
            instructor,
            kind="staff_grade_release",
            subject="S",
            body="B",
            dedupe_key="dup:1",
        )
    assert len(_outbox()) == 1


def test_notify_send_failure_releases_claim(
    db: None, django_capture_on_commit_callbacks: Any, instructor: User
) -> None:
    from unittest.mock import patch

    with (
        patch("apps.notifications.services.send_mail", side_effect=RuntimeError("smtp down")),
        django_capture_on_commit_callbacks(execute=True),
    ):
        assert notification_services.notify(
            instructor,
            kind="staff_grade_release",
            subject="S",
            body="B",
            dedupe_key="fail:1",
        )
    assert _outbox() == []
    assert not NotificationDelivery.objects.filter(dedupe_key="fail:1").exists()


def test_join_decision_email_is_queued_atomically_and_deduped(
    db: None,
    course: Course,
    enrollment: Enrollment,
    instructor: User,
) -> None:
    from django.contrib.auth.hashers import make_password

    registration = StudentRegistration.objects.create(
        email="first.course@example.com",
        name="Learner",
        password_hash=make_password("a-safe-test-password"),
    )
    join_request = CourseJoinRequest.objects.create(
        registration=registration,
        course=course,
        enrollment=enrollment,
        status=CourseJoinRequest.Status.PENDING,
    )
    assert not User.objects.filter(email=registration.email).exists()

    registration_services.approve_join_request(
        join_request=join_request,
        enrollment=enrollment,
        actor=instructor,
    )

    learner = User.objects.get(email=registration.email)
    message = NotificationOutbox.objects.get(dedupe_key=f"join-decision:{join_request.pk}:approved")
    assert message.recipient_user_id == learner.pk
    assert message.recipient_email == learner.email
    assert "approved" in message.body
    assert "sign in" in message.body
    assert not notification_services.queue_outbox_email(
        kind="learner_join_decision",
        dedupe_key=message.dedupe_key,
        recipient_email=learner.email,
        recipient_user=learner,
        subject=message.subject,
        body=message.body,
    )
    assert NotificationOutbox.objects.filter(dedupe_key=message.dedupe_key).count() == 1


def test_rejection_email_does_not_create_a_login_account(
    db: None,
    course: Course,
    enrollment: Enrollment,
    instructor: User,
) -> None:
    from django.contrib.auth.hashers import make_password

    registration = StudentRegistration.objects.create(
        email="rejected.learner@example.com",
        name="Learner",
        password_hash=make_password("a-safe-test-password"),
    )
    join_request = CourseJoinRequest.objects.create(
        registration=registration,
        course=course,
        enrollment=enrollment,
        status=CourseJoinRequest.Status.PENDING,
    )
    registration_services.reject_join_request(join_request=join_request, actor=instructor)

    message = NotificationOutbox.objects.get(dedupe_key=f"join-decision:{join_request.pk}:rejected")
    assert message.recipient_user_id is None
    assert message.recipient_email == registration.email
    assert "not approved" in message.body
    assert "invite code" in message.body
    assert not User.objects.filter(email=registration.email).exists()


def test_submission_receipt_is_plain_and_deduped_by_source(db: None, learner: User) -> None:
    assert notification_services.learner_submission_received(
        user=learner,
        submission_kind="quiz",
        item_label="Quiz 1",
        source_key="quiz-attempt:42",
    )
    assert not notification_services.learner_submission_received(
        user=learner,
        submission_kind="quiz",
        item_label="Quiz 1",
        source_key="quiz-attempt:42",
    )
    message = NotificationOutbox.objects.get()
    assert message.recipient_email == learner.email
    assert "received your quiz submission" in message.body
    assert "answers" in message.body
    assert "grades" in message.body
    assert "water" not in message.body


def test_outbox_delivery_and_failure_retry(
    db: None, learner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    message = NotificationOutbox.objects.create(
        kind="learner_submission_receipt",
        dedupe_key="receipt:outbox-test",
        recipient_user=learner,
        recipient_email=learner.email,
        subject="Submission received",
        body="We received your submission.",
    )
    send_mail = Mock(side_effect=RuntimeError("mail service unavailable"))
    monkeypatch.setattr("apps.notifications.services.send_mail", send_mail)
    assert not notification_services.process_outbox_email(
        message.pk, processing_task_id="task-failed"
    )
    message.refresh_from_db()
    assert message.dispatch_pending
    assert message.send_attempts == 1
    assert message.next_retry_at is not None
    assert message.sent_at is None

    message.next_retry_at = timezone.now() - timedelta(seconds=1)
    message.save(update_fields=["next_retry_at"])
    send_mail.side_effect = None
    assert notification_services.process_outbox_email(message.pk, processing_task_id="task-retry")
    message.refresh_from_db()
    assert message.sent_at is not None
    assert not message.dispatch_pending
    assert send_mail.call_count == 2


def test_outbox_dispatch_recovery_publishes_only_ids(
    db: None, learner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import Mock

    message = NotificationOutbox.objects.create(
        kind="learner_submission_receipt",
        dedupe_key="receipt:dispatch-recovery",
        recipient_user=learner,
        recipient_email=learner.email,
        subject="Submission received",
        body="Body",
        last_dispatch_at=timezone.now() - notification_services.OUTBOX_DISPATCH_BACKOFF,
    )
    publish = Mock()
    monkeypatch.setattr("apps.notifications.tasks.deliver_outbox_email.delay", publish)
    assert notification_services.sweep_outbox_dispatches() == 1
    publish.assert_called_once_with(message.pk)


# --- event wiring ------------------------------------------------------------


def test_join_request_pending_notifies_instructors_only(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    instructor: User,
    ta: User,
) -> None:
    registration = StudentRegistration.objects.create(
        email="new.student@example.com", name="New Student", password_hash="x"
    )
    invite, _token = CourseInvite.create_for_course(course=course, approval_mode="manual")
    with django_capture_on_commit_callbacks(execute=True):
        join_request = registration_services.request_join(
            registration=registration, course=course, invite=invite, student_id="S001"
        )
    assert join_request.status == CourseJoinRequest.Status.PENDING
    assert len(_emails_to("instructor@example.com")) == 1
    assert _emails_to("ta@example.com") == []


def test_join_request_cancelled_notifies_instructors_only(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    instructor: User,
    ta: User,
) -> None:
    registration = StudentRegistration.objects.create(
        email="new.student@example.com", name="New Student", password_hash="x"
    )
    invite, _token = CourseInvite.create_for_course(course=course, approval_mode="manual")
    with django_capture_on_commit_callbacks(execute=True):
        join_request = registration_services.request_join(
            registration=registration, course=course, invite=invite, student_id="S001"
        )
    assert join_request.status == CourseJoinRequest.Status.PENDING
    # The pending notice already emailed the instructor once; cancellation
    # adds a second, distinct notice.
    assert len(_emails_to("instructor@example.com")) == 1

    # Self-cancel requires the registration's login user (the learner
    # endpoint scopes by registration__user); link one for the test.
    requester = User.objects.create_user(email="requester@example.com", password="pw")
    registration.user = requester
    registration.save(update_fields=["user"])
    with django_capture_on_commit_callbacks(execute=True):
        registration_services.cancel_join_request(join_request=join_request, actor=requester)
    instructor_mail = _emails_to("instructor@example.com")
    assert len(instructor_mail) == 2
    assert _emails_to("ta@example.com") == []
    assert "withdrawn" in instructor_mail[-1].subject.lower()


def test_join_request_auto_approved_sends_nothing(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    connection: LmsConnection,
    instructor: User,
) -> None:
    Student.objects.create(
        connection=connection,
        provider_user_id="stu-9",
        name="Roster",
        login_id="auto.student@example.com",
    )
    Enrollment.objects.create(course=course, student=Student.objects.get(provider_user_id="stu-9"))
    registration = StudentRegistration.objects.create(
        email="auto.student@example.com", name="Auto", password_hash="x"
    )
    invite, _token = CourseInvite.create_for_course(course=course, approval_mode="auto")
    with django_capture_on_commit_callbacks(execute=True):
        join_request = registration_services.request_join(
            registration=registration, course=course, invite=invite, student_id="S001"
        )
    assert join_request.status == CourseJoinRequest.Status.APPROVED
    assert _outbox() == []


def test_exam_grades_released_notifies_staff_and_submitters(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    assignment: Assignment,
    enrollment: Enrollment,
    learner: User,
    instructor: User,
    ta: User,
) -> None:
    Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    with django_capture_on_commit_callbacks(execute=True):
        release_exam_grades(assignment=assignment, actor=instructor)
    # All staff except the actor, plus the submitting learner.
    assert len(_emails_to("ta@example.com")) == 1
    assert _emails_to("instructor@example.com") == []
    assert len(_emails_to("learner@example.com")) == 1
    # Idempotent second release sends nothing new.
    with django_capture_on_commit_callbacks(execute=True):
        release_exam_grades(assignment=assignment, actor=instructor)
    assert len(_emails_to("learner@example.com")) == 1


@pytest.fixture
def leaf(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Question 1", points=Decimal("10.00")
    )


@pytest.fixture
def published(assignment: Assignment, instructor: User, leaf: Question) -> None:
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Part", points=Decimal("4.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)


@pytest.fixture
def submission(enrollment: Enrollment, assignment: Assignment) -> Submission:
    return Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )


@pytest.fixture
def version(submission: Submission) -> SubmissionVersion:
    return SubmissionVersion.objects.create(
        submission=submission, attempt=1, provider_submission_id="sub-1"
    )


@pytest.fixture
def result(version: SubmissionVersion, leaf: Question, ta: User, published: None) -> GradingResult:
    entry = leaf.rubric_entries.get()
    return grading_services.create_result(
        version=version, question=leaf, actor=ta, selected_item_ids=[entry.pk]
    )


def test_exam_regrade_filed_and_resolved_notify(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    assignment: Assignment,
    enrollment: Enrollment,
    learner: User,
    instructor: User,
    ta: User,
    leaf: Question,
    result: GradingResult,
) -> None:
    membership = CourseMember.objects.get(course=course, user=instructor)
    with django_capture_on_commit_callbacks(execute=True):
        request = regrade_services.file_exam_regrade_request(
            assignment=assignment,
            enrollment=enrollment,
            user=learner,
            question=leaf,
            reason="I think this was scored wrong.",
        )
    # Instructors plus the TA who last graded the item.
    assert len(_emails_to("instructor@example.com")) == 1
    assert len(_emails_to("ta@example.com")) == 1
    assert _emails_to("learner@example.com") == []

    with django_capture_on_commit_callbacks(execute=True):
        regrade_services.resolve_exam_regrade_request(
            request=request,
            actor=instructor,
            membership=membership,
            outcome="upheld",
            note="Score stands.",
        )
    learner_mail = _emails_to("learner@example.com")
    assert len(learner_mail) == 1
    assert "upheld" in learner_mail[0].subject
    assert "Score stands." in learner_mail[0].body


def test_pdf_grades_released_and_regrade_notify(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    instructor: User,
    ta: User,
) -> None:
    """ADR 0115: PDF-assignment release/regrade fan-out mirrors exams."""
    from apps.pdfassignments import grades as pdf_grade_services
    from apps.pdfassignments import regrade as pdf_regrade_services
    from apps.pdfassignments import services as pdf_services

    # A PDF-mapped assignment owns its outline exclusively (mutually
    # exclusive with exam mapping), so build the full chain inline.
    pdf_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pdf-n",
        name="Problem Set",
        points_possible=Decimal("10"),
    )
    pdf = pdf_services.create_pdf_assignment(course=course, assignment=pdf_assignment)
    question = outline_services.create_question(
        assignment=pdf_assignment, title="Problem 1", points=Decimal("10.00")
    )
    entry = outline_services.create_rubric_entry(
        question=question, kind="item", title="Part", points=Decimal("4.00")
    )
    outline_services.publish_outline(assignment=pdf_assignment, actor=instructor)
    submission = Submission.objects.create(
        assignment=pdf_assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission, attempt=1, provider_submission_id="sub-pdf"
    )
    grading_services.create_result(
        version=version, question=question, actor=ta, selected_item_ids=[entry.pk]
    )
    with django_capture_on_commit_callbacks(execute=True):
        pdf_grade_services.release_pdf_grades(pdf=pdf, actor=instructor)
    # All staff except the actor, plus the submitting learner.
    assert len(_emails_to("ta@example.com")) == 1
    assert _emails_to("instructor@example.com") == []
    assert len(_emails_to("learner@example.com")) == 1
    # Idempotent second release sends nothing new.
    with django_capture_on_commit_callbacks(execute=True):
        pdf_grade_services.release_pdf_grades(pdf=pdf, actor=instructor)
    assert len(_emails_to("learner@example.com")) == 1

    membership = CourseMember.objects.get(course=course, user=instructor)
    with django_capture_on_commit_callbacks(execute=True):
        request = pdf_regrade_services.file_pdf_regrade_request(
            pdf=pdf,
            enrollment=enrollment,
            user=learner,
            question=question,
            reason="I think this was scored wrong.",
        )
    # Instructors plus the TA who last graded the item.
    assert len(_emails_to("instructor@example.com")) == 1
    assert len(_emails_to("ta@example.com")) == 2  # release + filed
    # The filer is not notified of their own request.
    assert len(_emails_to("learner@example.com")) == 1

    with django_capture_on_commit_callbacks(execute=True):
        pdf_regrade_services.resolve_pdf_regrade_request(
            request=request,
            actor=instructor,
            membership=membership,
            outcome="upheld",
            note="Score stands.",
        )
    learner_mail = _emails_to("learner@example.com")
    assert len(learner_mail) == 2  # release + resolved
    assert "upheld" in learner_mail[-1].subject
    assert "Score stands." in learner_mail[-1].body


# --- open-window sweep ---------------------------------------------------------


def _make_quiz(course: Course, name: str, **kwargs: Any) -> Any:
    from apps.quizzes.models import Quiz

    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-{name}",
        name=name,
        points_possible=Decimal("10"),
        **{k: v for k, v in kwargs.items() if k in ("unlock_at",)},
    )
    quiz_kwargs = {k: v for k, v in kwargs.items() if k != "unlock_at"}
    return Quiz.objects.create(course=course, assignment=assignment, **quiz_kwargs)


def test_sweep_notifies_learners_once_for_open_quiz(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
    instructor: User,
) -> None:
    from apps.quizzes.models import Quiz

    quiz = _make_quiz(
        course,
        "Quiz 1",
        state=Quiz.State.PUBLISHED,
        open_at=timezone.now() - timedelta(minutes=5),
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = notification_services.sweep_open_windows()
    assert counts["quiz"] == 1
    assert len(_emails_to("learner@example.com")) == 1
    assert "Quiz 1" in _emails_to("learner@example.com")[0].subject
    # Staff are not learners — no staff email.
    assert _emails_to("instructor@example.com") == []
    assert _emails_to("ta@example.com") == []

    # Second sweep inside the lookback: dedupe prevents re-mail.
    with django_capture_on_commit_callbacks(execute=True):
        counts = notification_services.sweep_open_windows()
    assert counts["quiz"] == 0
    assert len(_emails_to("learner@example.com")) == 1
    assert quiz.pk is not None


def test_sweep_skips_draft_and_future_windows(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
) -> None:
    from apps.quizzes.models import Quiz

    _make_quiz(
        course,
        "Draft Quiz",
        state=Quiz.State.DRAFT,
        open_at=timezone.now() - timedelta(minutes=5),
    )
    _make_quiz(
        course,
        "Future Quiz",
        state=Quiz.State.PUBLISHED,
        open_at=timezone.now() + timedelta(hours=1),
    )
    # A draft PDF assignment whose window already opened must not notify
    # either (ADR 0098 — the sweep filters on state=published).
    from apps.pdfassignments.models import PdfAssignment

    draft_pdf_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pdf-draft",
        name="Draft PDF Homework",
        points_possible=Decimal("10"),
        unlock_at=timezone.now() - timedelta(minutes=3),
    )
    PdfAssignment.objects.create(
        course=course,
        assignment=draft_pdf_assignment,
        state=PdfAssignment.State.DRAFT,
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = notification_services.sweep_open_windows()
    assert counts == {"quiz": 0, "pdf_assignment": 0, "project": 0}
    assert _outbox() == []


def test_sweep_uses_lms_unlock_at_when_no_override(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
) -> None:
    from apps.pdfassignments.models import PdfAssignment
    from apps.quizzes.models import Quiz

    _make_quiz(
        course,
        "Inherited Quiz",
        state=Quiz.State.PUBLISHED,
        unlock_at=timezone.now() - timedelta(minutes=2),
    )
    # Published PDF assignments follow the same inherit rule (ADR 0098).
    pdf_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-pdf",
        name="PDF Homework",
        points_possible=Decimal("10"),
        unlock_at=timezone.now() - timedelta(minutes=3),
    )
    PdfAssignment.objects.create(
        course=course,
        assignment=pdf_assignment,
        state=PdfAssignment.State.PUBLISHED,
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = notification_services.sweep_open_windows()
    assert counts["quiz"] == 1
    assert counts["pdf_assignment"] == 1
    assert len(_emails_to("learner@example.com")) == 2


def test_sweep_project_open_ignores_lms_unlock_at(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
) -> None:
    """CodeProject gates submissions on ``open_at`` alone — a passing
    ``assignment.unlock_at`` must not trigger an open notification."""
    from apps.projects.models import CodeProject

    unlocked = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-proj-unlocked",
        name="Unlocked Project",
        points_possible=Decimal("10"),
        unlock_at=timezone.now() - timedelta(minutes=2),
    )
    CodeProject.objects.create(
        course=course, assignment=unlocked, state=CodeProject.State.PUBLISHED
    )
    gated_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-proj-gated",
        name="Gated Project",
        points_possible=Decimal("10"),
    )
    CodeProject.objects.create(
        course=course,
        assignment=gated_assignment,
        state=CodeProject.State.PUBLISHED,
        open_at=timezone.now() - timedelta(minutes=3),
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = notification_services.sweep_open_windows()
    assert counts["project"] == 1
    subjects = [m.subject for m in _emails_to("learner@example.com")]
    assert subjects == ["Project 'Gated Project' is now open — " + course.name]


def test_sweep_respects_learner_preference(
    db: None,
    django_capture_on_commit_callbacks: Any,
    course: Course,
    members: None,
    enrollment: Enrollment,
    learner: User,
) -> None:
    from apps.quizzes.models import Quiz

    notification_services.update_preferences(learner, data={"learner_assignment_open": False})
    _make_quiz(
        course,
        "Quiet Quiz",
        state=Quiz.State.PUBLISHED,
        open_at=timezone.now() - timedelta(minutes=5),
    )
    with django_capture_on_commit_callbacks(execute=True):
        counts = notification_services.sweep_open_windows()
    assert counts["quiz"] == 0
    assert _outbox() == []
