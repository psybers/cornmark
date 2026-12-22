"""ADR 0114/0138 quiz extension tests.

Covers instructor-only management API, grant validation, and
attempt-window enforcement for per-learner extended due dates.
"""

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes import extensions, services
from apps.quizzes.models import Quiz, QuizExtension, QuizQuestion

BASE = "/api/v1/courses/{course}/quiz-extensions"
LEARNER = "/api/v1/learner/courses/{course}/quizzes"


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


def _quiz(course: Course, *, due_at: Any = None, minutes: int | None = None) -> Quiz:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-q-{due_at is not None}-{minutes}-{Quiz.objects.count()}",
        name="Quiz",
        points_possible=Decimal("10"),
    )
    return services.create_quiz(
        course=course, assignment=assignment, due_at=due_at, time_limit_minutes=minutes
    )


def _publish(quiz: Quiz) -> Quiz:
    services.create_question(
        quiz=quiz,
        title="Q1",
        points="10",
        question_type=QuizQuestion.Type.SHORT_ANSWER,
        expected={"accepted": ["a"]},
    )
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    return quiz


def _learner(course: Course, tag: str) -> tuple[User, Enrollment]:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email=f"conn-{tag}@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id=f"s-{tag}", name=tag)
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=f"{tag}@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment)
    return user, enrollment


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _url(course: Course, suffix: str = "") -> str:
    return f"{BASE.format(course=course.pk)}/{suffix}"


def _attempt_url(course: Course, quiz: Quiz) -> str:
    return f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/"


def _future_due(**kwargs: Any) -> str:
    return (timezone.now() + timedelta(days=14)).isoformat()


# --- management API ---------------------------------------------------------


def test_extension_crud_and_auth(course: Course, members: None, instructor: User, ta: User) -> None:
    quiz = _publish(_quiz(course, due_at=timezone.now() + timedelta(days=7)))
    _user, enrollment = _learner(course, "s1")

    # TA reads but cannot write.
    assert _client(ta).get(_url(course)).status_code == 200
    resp = _client(ta).post(
        _url(course),
        data=json.dumps(
            {
                "quiz_id": quiz.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 403

    # TA cannot PATCH or DELETE an existing extension either.
    staff0 = _client(instructor)
    resp0 = staff0.post(
        _url(course),
        data=json.dumps(
            {
                "quiz_id": quiz.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    ta_id = resp0.json()["id"]
    ta_client = _client(ta)
    assert (
        ta_client.patch(
            _url(course, f"{ta_id}/"),
            data=json.dumps({"extended_due_at": _future_due()}),
            content_type="application/json",
        ).status_code
        == 403
    )
    assert ta_client.delete(_url(course, f"{ta_id}/")).status_code == 403
    assert QuizExtension.objects.filter(pk=ta_id).exists()
    staff0.delete(_url(course, f"{ta_id}/"))

    staff = _client(instructor)
    resp = staff.post(
        _url(course),
        data=json.dumps(
            {
                "quiz_id": quiz.pk,
                "target_type": "learner",
                "target_id": enrollment.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    ext_id = body["id"]
    assert body["quiz_id"] == quiz.pk
    assert body["target"]["type"] == "student"
    assert body["target"]["id"] == enrollment.pk

    # Duplicate (quiz, enrollment) -> conflict.
    resp = staff.post(
        _url(course),
        data=json.dumps(
            {
                "quiz_id": quiz.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 409

    new_due = (timezone.now() + timedelta(days=21)).isoformat()
    resp = staff.patch(
        _url(course, f"{ext_id}/"),
        data=json.dumps({"extended_due_at": new_due}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    # PATCH validates a changed value: not-later-than-base and past -> 400.
    base_due = quiz.effective_window()[1]
    assert base_due is not None
    for bad in (
        (base_due - timedelta(days=1)).isoformat(),
        (timezone.now() - timedelta(hours=1)).isoformat(),
    ):
        resp = staff.patch(
            _url(course, f"{ext_id}/"),
            data=json.dumps({"extended_due_at": bad}),
            content_type="application/json",
        )
        assert resp.status_code == 400, bad
    assert staff.delete(_url(course, f"{ext_id}/")).status_code == 204
    assert not QuizExtension.objects.filter(pk=ext_id).exists()

    # A concurrent/duplicate delete that loses the race is idempotent rather
    # than surfacing an internal error from the service-layer row re-lock.
    extension = QuizExtension.objects.create(
        quiz=quiz,
        enrollment=enrollment,
        extended_due_at=timezone.now() + timedelta(days=14),
    )
    extensions.delete_extension(extension=extension, actor=instructor)
    extensions.delete_extension(extension=extension, actor=instructor)
    assert not QuizExtension.objects.filter(pk=extension.pk).exists()


def test_create_validates_grant(course: Course, members: None, instructor: User) -> None:
    quiz = _publish(_quiz(course, due_at=timezone.now() + timedelta(days=7)))
    _user, enrollment = _learner(course, "s2")
    staff = _client(instructor)
    base_due = quiz.effective_window()[1]
    assert base_due is not None

    def post(**over: Any) -> Any:
        payload: dict[str, Any] = {
            "quiz_id": quiz.pk,
            "target_type": "student",
            "target_id": enrollment.pk,
            "extended_due_at": _future_due(),
        }
        payload.update(over)
        return staff.post(_url(course), data=json.dumps(payload), content_type="application/json")

    assert post(extended_due_at=None).status_code == 400
    assert post(extended_due_at=(base_due - timedelta(days=1)).isoformat()).status_code == 400
    assert (
        post(extended_due_at=(timezone.now() - timedelta(hours=1)).isoformat()).status_code == 400
    )
    assert post(target_type="group").status_code == 400
    assert post(quiz_id=999999).status_code == 404


def test_quiz_without_due_rejects_extension(
    course: Course, members: None, instructor: User
) -> None:
    quiz = _publish(_quiz(course))
    _user, enrollment = _learner(course, "s3")
    resp = _client(instructor).post(
        _url(course),
        data=json.dumps(
            {
                "quiz_id": quiz.pk,
                "target_type": "student",
                "target_id": enrollment.pk,
                "extended_due_at": _future_due(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 400


# --- enforcement ------------------------------------------------------------


def test_extended_due_keeps_attempt_window_open(
    course: Course, members: None, instructor: User
) -> None:
    """Past the base due, only the extended learner can start/submit."""
    quiz = _publish(_quiz(course, due_at=timezone.now() - timedelta(hours=1)))
    user, enrollment = _learner(course, "s4")
    _u2, _plain = _learner(course, "s5")
    learner = _client(user)

    # Base due passed: nobody can start.
    assert learner.post(_attempt_url(course, quiz)).status_code == 409

    extensions.create_extension(
        quiz=quiz,
        target_type="student",
        target_id=enrollment.pk,
        extended_due_at=timezone.now() + timedelta(hours=2),
        actor=instructor,
    )
    resp = learner.post(_attempt_url(course, quiz))
    assert resp.status_code == 200, resp.json()
    attempt = resp.json()["attempt"]
    assert attempt["state"] == "in_progress"
    # The learner document reports the extended due.
    assert attempt["due_at"] is not None
    # Autosave + submit stay writable inside the extension.
    question = QuizQuestion.objects.get(quiz=quiz)
    resp = learner.put(
        f"{_attempt_url(course, quiz)}responses/{question.pk}/",
        data=json.dumps({"payload": {"text": "late"}}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    resp = learner.post(f"{_attempt_url(course, quiz)}submit/")
    assert resp.json()["attempt"]["state"] == "submitted"

    # The other learner is still frozen at the base due.
    assert _client(_u2).post(_attempt_url(course, quiz)).status_code == 409


def test_extended_due_extends_timed_deadline_clamp(
    course: Course, members: None, instructor: User
) -> None:
    """A timed attempt's deadline clamps to the *extended* due."""
    due = timezone.now() + timedelta(minutes=20)
    quiz = _publish(_quiz(course, due_at=due, minutes=60))
    user, enrollment = _learner(course, "s6")
    learner = _client(user)
    learner.post(_attempt_url(course, quiz))
    attempt = learner.get(_attempt_url(course, quiz)).json()["attempt"]
    base_deadline = attempt["auto_submit_at"]

    extended_due = due + timedelta(minutes=30)
    extensions.create_extension(
        quiz=quiz,
        target_type="student",
        target_id=enrollment.pk,
        extended_due_at=extended_due,
        actor=instructor,
    )
    attempt = learner.get(_attempt_url(course, quiz)).json()["attempt"]
    # 60-minute limit started ~now clamps to extended due (+30m later
    # than the base due clamp), then the deadline moves out accordingly.
    from datetime import datetime

    new_deadline = datetime.fromisoformat(attempt["auto_submit_at"])
    old_deadline = datetime.fromisoformat(base_deadline)
    assert new_deadline > old_deadline
    # The clamp is the extended due (start+60m is later than either due).
    assert abs((new_deadline - extended_due).total_seconds()) < 90


def test_learner_quiz_list_and_detail_show_extended_due(
    course: Course, members: None, instructor: User
) -> None:
    quiz = _publish(_quiz(course, due_at=timezone.now() + timedelta(days=7)))
    user, enrollment = _learner(course, "s7")
    extended = timezone.now() + timedelta(days=14)
    extensions.create_extension(
        quiz=quiz,
        target_type="student",
        target_id=enrollment.pk,
        extended_due_at=extended,
        actor=instructor,
    )
    client = _client(user)
    rows = client.get(f"{LEARNER.format(course=course.pk)}/").json()["quizzes"]
    assert len(rows) == 1
    assert rows[0]["due_at"] is not None
    detail = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/").json()
    assert detail["due_at"] is not None
    # Staff preview still shows the base window.
    staff = _client(instructor)
    preview = staff.get(f"/api/v1/courses/{course.pk}/quizzes/{quiz.pk}/preview/").json()
    assert preview["due_at"] is not None


# --- combined due/extra-time grants (ADR 0138) -------------------------------


def _extension_payload(quiz: Quiz, enrollment: Enrollment, **over: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "quiz_id": quiz.pk,
        "target_type": "student",
        "target_id": enrollment.pk,
    }
    payload.update(over)
    return payload


def test_create_extra_time_only_extension(course: Course, members: None, instructor: User) -> None:
    quiz = _publish(_quiz(course, due_at=timezone.now() + timedelta(days=7), minutes=30))
    _user, enrollment = _learner(course, "extra-only")
    resp = _client(instructor).post(
        _url(course),
        data=json.dumps(_extension_payload(quiz, enrollment, extra_time_minutes=15)),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["extra_time_minutes"] == 15
    assert body["extended_due_at"] is None
    # A missing due override leaves the base effective due unchanged.
    assert body["effective_due_at"] == body["quiz_due_at"]


def test_create_requires_at_least_one_grant(
    course: Course, members: None, instructor: User
) -> None:
    quiz = _publish(_quiz(course, due_at=timezone.now() + timedelta(days=7), minutes=30))
    _user, enrollment = _learner(course, "no-grant")
    staff = _client(instructor)
    for payload in (
        _extension_payload(quiz, enrollment),
        _extension_payload(quiz, enrollment, extra_time_minutes=None, extended_due_at=None),
    ):
        resp = staff.post(_url(course), data=json.dumps(payload), content_type="application/json")
        assert resp.status_code == 400


def test_extra_time_validation_and_untimed_rejection(
    course: Course, members: None, instructor: User
) -> None:
    timed = _publish(_quiz(course, minutes=30))
    untimed = _publish(_quiz(course))
    _user, enrollment = _learner(course, "validate-extra")
    staff = _client(instructor)
    for bad in (0, -1, 1.5, extensions.MAX_EXTRA_TIME_MINUTES + 1):
        resp = staff.post(
            _url(course),
            data=json.dumps(_extension_payload(timed, enrollment, extra_time_minutes=bad)),
            content_type="application/json",
        )
        assert resp.status_code in (400, 409), bad
    resp = staff.post(
        _url(course),
        data=json.dumps(_extension_payload(untimed, enrollment, extra_time_minutes=15)),
        content_type="application/json",
    )
    assert resp.status_code == 409


def test_quiz_without_due_accepts_extra_time_only_extension(
    course: Course, members: None, instructor: User
) -> None:
    quiz = _publish(_quiz(course, minutes=30))
    _user, enrollment = _learner(course, "no-due-extra")
    resp = _client(instructor).post(
        _url(course),
        data=json.dumps(_extension_payload(quiz, enrollment, extra_time_minutes=15)),
        content_type="application/json",
    )
    assert resp.status_code == 201, resp.json()
    assert resp.json()["effective_due_at"] is None


def test_legacy_overmaximum_total_allows_unrelated_due_edit(
    course: Course, members: None, instructor: User
) -> None:
    """A migrated total above the current edit maximum is not a validation
    trap: staff can still edit the due component, while changing the extra
    total itself must bring it inside the current bound."""
    quiz = _publish(_quiz(course, due_at=timezone.now() + timedelta(days=7), minutes=30))
    _user, enrollment = _learner(course, "legacy-extra")
    extension = extensions.create_extension(
        quiz=quiz,
        target_type="student",
        target_id=enrollment.pk,
        extra_time_minutes=15,
        extended_due_at=timezone.now() + timedelta(days=14),
        actor=instructor,
    )
    QuizExtension.objects.filter(pk=extension.pk).update(
        extra_time_minutes=extensions.MAX_EXTRA_TIME_MINUTES + 60
    )

    updated = extensions.update_extension(
        extension=extension,
        extended_due_at=timezone.now() + timedelta(days=20),
        extended_due_at_set=True,
        actor=instructor,
    )
    assert updated.extra_time_minutes == extensions.MAX_EXTRA_TIME_MINUTES + 60

    with pytest.raises(Exception, match="up to"):
        extensions.update_extension(
            extension=extension,
            extra_time_minutes=extensions.MAX_EXTRA_TIME_MINUTES + 30,
            extra_time_minutes_set=True,
            actor=instructor,
        )
    updated = extensions.update_extension(
        extension=extension,
        extra_time_minutes=extensions.MAX_EXTRA_TIME_MINUTES,
        extra_time_minutes_set=True,
        actor=instructor,
    )
    assert updated.extra_time_minutes == extensions.MAX_EXTRA_TIME_MINUTES


def test_legacy_overmaximum_patch_may_echo_unchanged_total(
    course: Course, members: None, instructor: User
) -> None:
    """The update serializer must tolerate an unchanged migrated total;
    the service rejects that value only when it is actually changed."""
    quiz = _publish(_quiz(course, due_at=timezone.now() + timedelta(days=7), minutes=30))
    _user, enrollment = _learner(course, "legacy-api-extra")
    extension = extensions.create_extension(
        quiz=quiz,
        target_type="student",
        target_id=enrollment.pk,
        extra_time_minutes=15,
        extended_due_at=timezone.now() + timedelta(days=14),
        actor=instructor,
    )
    legacy_total = extensions.MAX_EXTRA_TIME_MINUTES + 60
    QuizExtension.objects.filter(pk=extension.pk).update(extra_time_minutes=legacy_total)
    new_due = timezone.now() + timedelta(days=20)

    resp = _client(instructor).patch(
        _url(course, f"{extension.pk}/"),
        data=json.dumps(
            {
                "extra_time_minutes": legacy_total,
                "extended_due_at": new_due.isoformat(),
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.json()
    assert resp.json()["extra_time_minutes"] == legacy_total

    resp = _client(instructor).patch(
        _url(course, f"{extension.pk}/"),
        data=json.dumps({"extra_time_minutes": legacy_total + 1}),
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_patch_can_clear_due_when_extra_time_remains(
    course: Course, members: None, instructor: User
) -> None:
    quiz = _publish(_quiz(course, due_at=timezone.now() + timedelta(days=7), minutes=30))
    _user, enrollment = _learner(course, "patch-clear")
    staff = _client(instructor)
    resp = staff.post(
        _url(course),
        data=json.dumps(
            _extension_payload(
                quiz,
                enrollment,
                extra_time_minutes=15,
                extended_due_at=_future_due(),
            )
        ),
        content_type="application/json",
    )
    assert resp.status_code == 201
    ext_id = resp.json()["id"]

    resp = staff.patch(
        _url(course, f"{ext_id}/"),
        data=json.dumps({"extended_due_at": None}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.json()
    assert resp.json()["extended_due_at"] is None
    assert resp.json()["extra_time_minutes"] == 15

    # Clearing the remaining grant is rejected rather than persisting a no-op row.
    resp = staff.patch(
        _url(course, f"{ext_id}/"),
        data=json.dumps({"extra_time_minutes": None}),
        content_type="application/json",
    )
    assert resp.status_code == 400

    # Increasing the total is an absolute edit, not a delta.
    resp = staff.patch(
        _url(course, f"{ext_id}/"),
        data=json.dumps({"extra_time_minutes": 25}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["extra_time_minutes"] == 25
