"""ADR 0085 quiz regrade-request tests: learner disputes + staff resolve."""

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
from apps.quizzes import export as export_mod
from apps.quizzes import grading, services
from apps.quizzes.models import (
    Quiz,
    QuizAnswerGrade,
    QuizAttempt,
    QuizExportBatch,
    QuizExportItem,
    QuizQuestion,
    QuizRegradeRequest,
    QuizRegradeRequestEvent,
)

BASE = "/api/v1/courses/{course}/quizzes"
LEARNER = "/api/v1/learner/courses/{course}/quizzes"


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def quiz(course: Course) -> Quiz:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-rg",
        name="Quiz 1",
        points_possible=Decimal("10"),
    )
    return services.create_quiz(course=course, assignment=assignment)


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="ta@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def learner(course: Course) -> tuple[User, Enrollment]:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-r@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="S1")
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email="learner@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment)
    return user, enrollment


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _auto_leaf(quiz: Quiz, **overrides: Any) -> QuizQuestion:
    spec: dict[str, Any] = {
        "title": "SA",
        "points": "10",
        "question_type": "short_answer",
        "expected": {"accepted": ["yes"], "lowercase": True},
    }
    spec.update(overrides)
    return services.create_question(quiz=quiz, **spec)


def _published(quiz: Quiz, *specs: dict[str, Any]) -> list[QuizQuestion]:
    nodes = [_auto_leaf(quiz, **spec) for spec in specs] if specs else []
    if not specs:
        nodes = [_auto_leaf(quiz)]
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    return nodes


def _submitted_attempt(
    course: Course,
    quiz: Quiz,
    learner: tuple[User, Enrollment],
    answer: str = "no",
) -> QuizAttempt:
    """Start, answer the auto leaf wrongly, and submit (graded zero)."""
    user, _enrollment = learner
    client = _client(user)
    leaf = quiz.questions.get(question_type="short_answer")
    resp = client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    assert resp.status_code == 200, resp.content
    attempt_id = resp.json()["attempt"]["id"]
    put = client.put(
        f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/responses/{leaf.pk}/",
        data=json.dumps({"payload": {"text": answer}}),
        content_type="application/json",
    )
    assert put.status_code == 200, put.content
    sub = client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")
    assert sub.status_code == 200, sub.content
    return QuizAttempt.objects.get(pk=attempt_id)


def _released(
    course: Course,
    quiz: Quiz,
    instructor: User,
    learner: tuple[User, Enrollment],
    answer: str = "no",
) -> tuple[QuizAttempt, QuizQuestion]:
    nodes = _published(quiz)
    attempt = _submitted_attempt(course, quiz, learner, answer=answer)
    grading.release_quiz(quiz=quiz, actor=instructor)
    quiz.refresh_from_db()
    return attempt, nodes[0]


def _requests_url(course: Course, quiz: Quiz) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/regrade-requests/"


def _request_url(course: Course, quiz: Quiz, rid: int) -> str:
    return f"{_requests_url(course, quiz)}{rid}/"


def _resolve_url(course: Course, quiz: Quiz, rid: int) -> str:
    return f"{_request_url(course, quiz, rid)}resolve/"


def _learner_url(course: Course, quiz: Quiz) -> str:
    return f"{LEARNER.format(course=course.pk)}/{quiz.pk}/regrade-requests/"


def _file(
    client: Client, course: Course, quiz: Quiz, qid: int, reason: str = "please review"
) -> Any:
    return client.post(
        _learner_url(course, quiz),
        data=json.dumps({"question_id": qid, "reason": reason}),
        content_type="application/json",
    )


def _resolve(
    client: Client,
    course: Course,
    quiz: Quiz,
    rid: int,
    body: dict[str, Any],
) -> Any:
    return client.post(
        _resolve_url(course, quiz, rid),
        data=json.dumps(body),
        content_type="application/json",
    )


# --- learner filing ---------------------------------------------------------


def test_file_and_list_roundtrip(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    client = _client(user)

    resp = _file(client, course, quiz, question.pk)
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["status"] == "pending"
    assert body["reason"] == "please review"

    # Learner attempt document exposes the request history per question.
    doc = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/").json()
    history = doc["attempt"]["regrade_requests"][str(question.pk)]
    assert [r["status"] for r in history] == ["pending"]
    assert history[0]["id"] == body["id"]
    assert history[0]["reason"] == "please review"

    # Staff queue shows it pending-first.
    staff = _client(instructor)
    rows = staff.get(_requests_url(course, quiz)).json()
    assert len(rows) == 1
    assert rows[0]["status"] == "pending"
    assert rows[0]["question"]["id"] == question.pk
    assert rows[0]["attempt"]["id"] == attempt.pk
    assert rows[0]["student_label"] == "S1"

    detail = staff.get(_request_url(course, quiz, body["id"])).json()
    assert detail["target"]["grade"]["state"] == "graded"
    assert detail["target"]["grade"]["points"] == "0.00"
    assert [e["kind"] for e in detail["events"]] == ["filed"]


def test_file_requires_release(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    _published(quiz)
    _submitted_attempt(course, quiz, learner)
    user, _enrollment = learner
    question = quiz.questions.get(question_type="short_answer")
    assert _file(_client(user), course, quiz, question.pk).status_code == 404


def test_file_enforces_regrade_window(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    _attempt, question = _released(course, quiz, instructor, learner)
    release = grading.release_for(quiz)
    assert release is not None
    release.released_at = timezone.now() - timedelta(days=4)
    release.save(update_fields=["released_at"])
    course.regrade_request_window_days = 3
    course.save(update_fields=["regrade_request_window_days"])

    user, _enrollment = learner
    response = _file(_client(user), course, quiz, question.pk)
    assert response.status_code == 400
    assert "window" in response.json()["detail"].lower()


def test_file_requires_submitted_attempt(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    _published(quiz)
    user, _enrollment = learner
    client = _client(user)
    # In-progress attempt (never submitted) when release closes the quiz.
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    grading.release_quiz(quiz=quiz, actor=instructor)
    question = quiz.questions.get(question_type="short_answer")
    assert _file(client, course, quiz, question.pk).status_code == 400


def test_file_requires_decided_grade(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    # Manual-type leaf stays ungraded after submit → nothing to dispute.
    nodes = services.create_question(
        quiz=quiz,
        title="Essay",
        points="10",
        question_type="essay",
    )
    services.create_question(
        quiz=quiz,
        title="SA",
        points="0",
        question_type="short_answer",
        expected={"accepted": ["yes"]},
    )
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    user, _enrollment = learner
    client = _client(user)
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")
    grading.release_quiz(quiz=quiz, actor=instructor)
    assert _file(client, course, quiz, nodes.pk).status_code == 400


def test_file_rejects_non_leaf_and_foreign_question(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    # Grouping parent with the leaf nested under it (tree locks at publish).
    parent = services.create_question(quiz=quiz, title="Group")
    services.create_question(
        quiz=quiz,
        parent_id=parent.pk,
        title="SA",
        points="10",
        question_type="short_answer",
        expected={"accepted": ["yes"], "lowercase": True},
    )
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    _submitted_attempt(course, quiz, learner)
    grading.release_quiz(quiz=quiz, actor=instructor)
    user, _enrollment = learner
    client = _client(user)
    # Parent is not a leaf → 404 via the leaf-only lookup.
    assert _file(client, course, quiz, parent.pk).status_code == 404
    # Question on another quiz → 404.
    other_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-other",
        name="Other",
        points_possible=Decimal("5"),
    )
    other = services.create_quiz(course=course, assignment=other_assignment)
    foreign = services.create_question(
        quiz=other, title="F", points="5", question_type="short_answer"
    )
    assert _file(client, course, quiz, foreign.pk).status_code == 404


def test_one_open_request_and_redispute_rules(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    _published(
        quiz,
        {
            "title": "SA",
            "points": "10",
            "question_type": "short_answer",
            "expected": {"accepted": ["yes"], "lowercase": True},
        },
        {"title": "TF", "points": "0", "question_type": "true_false", "expected": {"answer": True}},
    )
    _submitted_attempt(course, quiz, learner)
    grading.release_quiz(quiz=quiz, actor=instructor)
    quiz.refresh_from_db()
    user, _enrollment = learner
    client = _client(user)
    staff = _client(instructor)
    sa = quiz.questions.get(question_type="short_answer")
    tf = quiz.questions.get(question_type="true_false")

    first = _file(client, course, quiz, sa.pk, "first").json()
    assert _file(client, course, quiz, sa.pk, "second").status_code == 409

    # Grading inputs are rejected for non-adjusted outcomes.
    bad = _resolve(
        staff,
        course,
        quiz,
        first["id"],
        {"outcome": "upheld", "note": "Grade stands.", "expected_revision": 1},
    )
    assert bad.status_code == 400
    upheld = _resolve(
        staff, course, quiz, first["id"], {"outcome": "upheld", "note": "Grade stands."}
    )
    assert upheld.status_code == 200, upheld.content
    # Any resolved request may be re-disputed, linked to the prior one.
    redispute = _file(client, course, quiz, sa.pk, "again")
    assert redispute.status_code == 201, redispute.content
    assert redispute.json()["id"] != first["id"]
    detail = staff.get(_request_url(course, quiz, redispute.json()["id"])).json()
    assert detail["previous_request_id"] == first["id"]

    # Denied → re-dispute allowed, linked to the prior request.
    rid = _file(client, course, quiz, tf.pk, "tf dispute").json()["id"]
    denied = _resolve(staff, course, quiz, rid, {"outcome": "denied", "note": "Answer was wrong."})
    assert denied.status_code == 200, denied.content
    again = _file(client, course, quiz, tf.pk, "re-dispute")
    assert again.status_code == 201, again.content
    assert again.json()["id"] != rid
    detail = staff.get(_request_url(course, quiz, again.json()["id"])).json()
    assert detail["previous_request_id"] == rid


def test_resolve_requires_pending_and_member(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
    ta: User,
) -> None:
    _attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)
    rid = _file(_client(user), course, quiz, question.pk).json()["id"]

    # Learners cannot reach staff routes.
    assert _client(user).get(_requests_url(course, quiz)).status_code == 404
    assert _client(user).get(_request_url(course, quiz, rid)).status_code == 404
    assert (
        _resolve(_client(user), course, quiz, rid, {"outcome": "upheld", "note": "x"}).status_code
        == 404
    )

    # Note is required for every outcome.
    blank = _resolve(staff, course, quiz, rid, {"outcome": "upheld", "note": "  "})
    assert blank.status_code == 400

    # TA who never saved the item cannot resolve.
    assert (
        _resolve(_client(ta), course, quiz, rid, {"outcome": "upheld", "note": "no"}).status_code
        == 403
    )

    # Instructor resolves; a second resolve is a 409.
    ok = _resolve(staff, course, quiz, rid, {"outcome": "denied", "note": "Not eligible."})
    assert ok.status_code == 200, ok.content
    assert ok.json()["status"] == "denied"
    assert ok.json()["resolution_note"] == "Not eligible."
    assert [e["kind"] for e in ok.json()["events"]] == ["filed", "resolved"]
    again = _resolve(staff, course, quiz, rid, {"outcome": "upheld", "note": "x"})
    assert again.status_code == 409


def test_adjusted_resolution_updates_grade_with_cas(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)
    rid = _file(_client(user), course, quiz, question.pk).json()["id"]

    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=question)
    assert grade.points == Decimal("0.00")
    revision = grade.revision
    results_rev = quiz.results_revision

    # Stale CAS → 409 and the request stays pending.
    stale = _resolve(
        staff,
        course,
        quiz,
        rid,
        {
            "outcome": "adjusted",
            "note": "Partial credit.",
            "expected_revision": revision + 5,
            "points": "5",
        },
    )
    assert stale.status_code == 409
    assert QuizRegradeRequest.objects.get(pk=rid).status == "pending"

    # Adjusted without grading inputs → 400.
    missing = _resolve(
        staff,
        course,
        quiz,
        rid,
        {"outcome": "adjusted", "note": "x", "expected_revision": revision},
    )
    assert missing.status_code == 400

    ok = _resolve(
        staff,
        course,
        quiz,
        rid,
        {
            "outcome": "adjusted",
            "note": "Partial credit.",
            "expected_revision": revision,
            "points": "5",
            "comment": "Accepted with reservation.",
        },
    )
    assert ok.status_code == 200, ok.content
    assert ok.json()["status"] == "adjusted"
    grade.refresh_from_db()
    quiz.refresh_from_db()
    assert grade.points == Decimal("5.00")
    assert grade.source == "manual"
    assert grade.comment == "Accepted with reservation."
    assert grade.graded_by == instructor
    assert grade.revision == revision + 1
    assert quiz.results_revision == results_rev + 1
    resolved_event = ok.json()["events"][-1]
    assert resolved_event["payload"]["score_before"] == "0.00"
    assert resolved_event["payload"]["score_after"] == "5.00"

    # Learner sees the resolution note + adjusted status.
    doc = _client(user).get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/").json()
    history = doc["attempt"]["regrade_requests"][str(question.pk)]
    assert history[-1]["status"] == "adjusted"
    assert history[-1]["resolution_note"] == "Partial credit."
    # UX-13: the learner summary exposes the before/after delta recorded
    # on the resolving event.
    assert history[-1]["score_before"] == "0.00"
    assert history[-1]["score_after"] == "5.00"


def test_adjusted_resolution_clearing_points_exposes_null_after(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    """UX-13: an adjusted resolution that clears the score back to
    ungraded records ``score_after`` null; the learner summary exposes
    exactly that (before set, after null)."""
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)
    rid = _file(_client(user), course, quiz, question.pk).json()["id"]

    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=question)
    ok = _resolve(
        staff,
        course,
        quiz,
        rid,
        {
            "outcome": "adjusted",
            "note": "This question should not have been graded.",
            "expected_revision": grade.revision,
            "points": None,
        },
    )
    assert ok.status_code == 200, ok.content

    doc = _client(user).get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/").json()
    history = doc["attempt"]["regrade_requests"][str(question.pk)]
    assert history[-1]["status"] == "adjusted"
    assert history[-1]["score_before"] == "0.00"
    assert history[-1]["score_after"] is None


def test_redispute_chain_keeps_per_request_deltas(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    """UX-13: each request in a dispute chain exposes its own resolution
    delta — an adjusted first request keeps its before/after pair while a
    later upheld re-dispute exposes nulls (no cross-contamination)."""
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)
    learner_client = _client(user)

    first = _file(learner_client, course, quiz, question.pk).json()["id"]
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=question)
    ok = _resolve(
        staff,
        course,
        quiz,
        first,
        {
            "outcome": "adjusted",
            "note": "Partial credit.",
            "expected_revision": grade.revision,
            "points": "5",
        },
    )
    assert ok.status_code == 200, ok.content

    second = _file(learner_client, course, quiz, question.pk, reason="Still wrong.").json()["id"]
    grade.refresh_from_db()
    ok = _resolve(
        staff,
        course,
        quiz,
        second,
        {"outcome": "upheld", "note": "The adjusted grade stands."},
    )
    assert ok.status_code == 200, ok.content

    doc = learner_client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/").json()
    history = doc["attempt"]["regrade_requests"][str(question.pk)]
    assert [r["status"] for r in history] == ["adjusted", "upheld"]
    assert history[0]["score_before"] == "0.00"
    assert history[0]["score_after"] == "5.00"
    assert history[1]["score_before"] is None
    assert history[1]["score_after"] is None


def test_upheld_resolution_exposes_no_score_delta(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    """UX-13: upheld/denied resolutions record no score delta, so the
    learner summary carries null before/after scores."""
    _attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)
    rid = _file(_client(user), course, quiz, question.pk).json()["id"]

    ok = _resolve(
        staff,
        course,
        quiz,
        rid,
        {"outcome": "upheld", "note": "The grade stands."},
    )
    assert ok.status_code == 200, ok.content

    doc = _client(user).get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/").json()
    history = doc["attempt"]["regrade_requests"][str(question.pk)]
    assert history[-1]["status"] == "upheld"
    assert history[-1]["score_before"] is None
    assert history[-1]["score_after"] is None


def test_adjusted_comment_only_preserves_score(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)
    rid = _file(_client(user), course, quiz, question.pk).json()["id"]
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=question)

    ok = _resolve(
        staff,
        course,
        quiz,
        rid,
        {
            "outcome": "adjusted",
            "note": "Clarified feedback.",
            "expected_revision": grade.revision,
            "comment": "See rubric note.",
        },
    )
    assert ok.status_code == 200, ok.content
    grade.refresh_from_db()
    assert grade.points == Decimal("0.00")  # preserved, not wiped
    assert grade.comment == "See rubric note."


def test_ta_last_saver_may_resolve(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
    ta: User,
) -> None:
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    rid = _file(_client(user), course, quiz, question.pk).json()["id"]

    # TA saves the grade manually → becomes the latest saver.
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=question)
    ta_client = _client(ta)
    put = ta_client.put(
        f"{BASE.format(course=course.pk)}/{quiz.pk}/attempts/{attempt.pk}/grades/{question.pk}/",
        data=json.dumps(
            {
                "points": "4",
                "comment": "TA review",
                "expected_revision": grade.revision,
            }
        ),
        content_type="application/json",
    )
    assert put.status_code == 200, put.content

    ok = _resolve(
        ta_client,
        course,
        quiz,
        rid,
        {"outcome": "upheld", "note": "TA stands by the score."},
    )
    assert ok.status_code == 200, ok.content
    assert ok.json()["status"] == "upheld"


def test_adjusted_marks_needs_reexport(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    """Post-export stale marking: adjusted total ≠ accepted total → flag."""
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    _file(_client(user), course, quiz, question.pk)

    # Simulate a prior accepted export of the zero total.
    batch = QuizExportBatch.objects.create(
        quiz=quiz,
        requested_by=instructor,
        results_revision=quiz.results_revision,
        destination={"provider": "fake"},
        snapshot={},
    )
    item = QuizExportItem.objects.create(
        batch=batch,
        attempt=attempt,
        enrollment=attempt.enrollment,
        student_name="S1",
        provider_user_id="s1",
        intended_total=Decimal("0.00"),
        status=QuizExportItem.Status.ACCEPTED,
    )
    assert not item.needs_reexport

    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=question)
    rid = QuizRegradeRequest.objects.get(attempt=attempt).pk
    ok = _resolve(
        _client(instructor),
        course,
        quiz,
        rid,
        {
            "outcome": "adjusted",
            "note": "Restored credit.",
            "expected_revision": grade.revision,
            "points": "10",
        },
    )
    assert ok.status_code == 200, ok.content
    item.refresh_from_db()
    assert item.needs_reexport is True

    # Export detail surfaces the flag + count.
    detail = export_mod.export_batch_detail(quiz=quiz, batch_id=batch.pk)
    assert detail is not None
    assert detail["needs_reexport_count"] == 1
    assert detail["items"][0]["needs_reexport"] is True
    batches = export_mod.export_batches(quiz=quiz)
    assert batches[0]["needs_reexport_count"] == 1

    # A reconverging total clears the mark (resolved requests cannot be
    # re-disputed, so exercise the service path directly).
    QuizAnswerGrade.objects.filter(pk=grade.pk).update(points=Decimal("0.00"))
    export_mod.mark_reexport_if_changed(quiz=quiz, attempt=attempt)
    item.refresh_from_db()
    assert item.needs_reexport is False


def test_events_and_status_filter(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    _attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)
    rid = _file(_client(user), course, quiz, question.pk).json()["id"]
    _resolve(staff, course, quiz, rid, {"outcome": "upheld", "note": "ok"})

    assert staff.get(f"{_requests_url(course, quiz)}?status=pending").json() == []
    rows = staff.get(f"{_requests_url(course, quiz)}?status=upheld").json()
    assert len(rows) == 1
    assert staff.get(f"{_requests_url(course, quiz)}?status=bogus").status_code == 400
    events = QuizRegradeRequestEvent.objects.filter(request_id=rid).order_by("id")
    assert [e.kind for e in events] == [
        QuizRegradeRequestEvent.Kind.FILED,
        QuizRegradeRequestEvent.Kind.RESOLVED,
    ]


def test_adjusted_points_only_preserves_comment(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    """ADR 0085: absent comment preserves the existing student comment."""
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)

    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=question)
    grading.set_manual_grade(
        quiz=quiz,
        attempt=attempt,
        question=question,
        points=Decimal("2"),
        points_provided=True,
        comment="Partial — see key.",
        excluded=None,
        expected_revision=grade.revision,
        actor=instructor,
    )
    grade.refresh_from_db()

    rid = _file(_client(user), course, quiz, question.pk).json()["id"]
    ok = _resolve(
        staff,
        course,
        quiz,
        rid,
        {
            "outcome": "adjusted",
            "note": "Bump to full credit.",
            "expected_revision": grade.revision,
            "points": "10",
        },
    )
    assert ok.status_code == 200, ok.content
    grade.refresh_from_db()
    assert grade.points == Decimal("10.00")
    assert grade.comment == "Partial — see key."


def test_adjusted_excluded(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    """``excluded`` alone is a valid adjustment and excludes the item."""
    attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    staff = _client(instructor)
    rid = _file(_client(user), course, quiz, question.pk).json()["id"]
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=question)

    ok = _resolve(
        staff,
        course,
        quiz,
        rid,
        {
            "outcome": "adjusted",
            "note": "Exclude this item.",
            "expected_revision": grade.revision,
            "excluded": True,
        },
    )
    assert ok.status_code == 200, ok.content
    grade.refresh_from_db()
    assert grade.state == QuizAnswerGrade.State.EXCLUDED
    assert grade.points is None


def test_strict_serializers_reject_unknown_fields(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: tuple[User, Enrollment],
) -> None:
    _attempt, question = _released(course, quiz, instructor, learner)
    user, _enrollment = learner
    client = _client(user)
    staff = _client(instructor)

    bad_file = client.post(
        _learner_url(course, quiz),
        data=json.dumps({"question_id": question.pk, "reason": "x", "score": 5}),
        content_type="application/json",
    )
    assert bad_file.status_code == 400

    rid = _file(client, course, quiz, question.pk).json()["id"]
    bad_resolve = _resolve(
        staff,
        course,
        quiz,
        rid,
        {"outcome": "upheld", "note": "ok", "score": "5"},
    )
    assert bad_resolve.status_code == 400
