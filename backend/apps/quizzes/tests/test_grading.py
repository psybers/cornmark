"""P28-01 quiz grading tests: auto-score per type, manual grades, release."""

import json
from decimal import Decimal
from typing import Any, cast

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes import attempts as attempts_svc
from apps.quizzes import grading, services
from apps.quizzes.models import (
    Quiz,
    QuizAnswerGrade,
    QuizAttempt,
    QuizGradeEntry,
    QuizQuestion,
    QuizRelease,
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
        external_assignment_id="ext-q-gr",
        name="Quiz 1",
        points_possible=Decimal("10"),
    )
    return services.create_quiz(course=course, assignment=assignment)


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


@pytest.fixture
def learner(course: Course) -> tuple[User, Enrollment]:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-l@example.com", password="pw"),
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


def _leaf(quiz: Quiz, **kwargs: Any) -> QuizQuestion:
    return services.create_question(quiz=quiz, **kwargs)


def _published_quiz_with(
    quiz: Quiz, questions: list[dict[str, Any]]
) -> tuple[Quiz, list[QuizQuestion]]:
    nodes = [_leaf(quiz, **spec) for spec in questions]
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    return quiz, nodes


def _start_attempt(
    course: Course, quiz: Quiz, learner: tuple[User, Enrollment]
) -> tuple[Client, dict[str, Any]]:
    user, _enrollment = learner
    client = _client(user)
    resp = client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    assert resp.status_code == 200
    return client, resp.json()["attempt"]


def _save(
    client: Client, course: Course, quiz: Quiz, qid: int, payload: dict[str, Any]
) -> dict[str, Any]:
    resp = client.put(
        f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/responses/{qid}/",
        data=json.dumps({"payload": payload}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    return cast(dict[str, Any], resp.json()["attempt"])


def _grade_url(course: Course, quiz: Quiz, attempt_id: int, qid: int) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/attempts/{attempt_id}/grades/{qid}/"


def _release_url(course: Course, quiz: Quiz) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/release/"


# --- auto_score unit coverage ----------------------------------------------


def _q(quiz: Quiz, **kwargs: Any) -> QuizQuestion:
    return _leaf(quiz, **kwargs)


def test_auto_score_short_answer_variants(course: Course, quiz: Quiz) -> None:
    q = _q(
        quiz,
        title="SA",
        points="4",
        question_type="short_answer",
        expected={
            "accepted": ["H2O", "water"],
            "strip_spaces": True,
            "lowercase": True,
        },
    )
    assert grading.auto_score(q, {"text": "  Water "}) == Decimal("4.00")
    assert grading.auto_score(q, {"text": "h2 o"}) == Decimal("4.00")
    assert grading.auto_score(q, {"text": "salt"}) == Decimal("0.00")
    # Regex-enabled key: each accepted line is a whole-answer pattern.
    q2 = _q(
        quiz,
        title="SA2",
        points="2",
        question_type="short_answer",
        expected={
            "accepted": [r"\d{3}-\d{4}", r"[A-Z]{2}\d+"],
            "regex_enabled": True,
        },
    )
    assert grading.auto_score(q2, {"text": "555-1234"}) == Decimal("2.00")
    assert grading.auto_score(q2, {"text": "AB12"}) == Decimal("2.00")
    assert grading.auto_score(q2, {"text": "x555-1234"}) == Decimal("0.00")
    assert grading.auto_score(q2, {"text": "nope"}) == Decimal("0.00")
    assert grading.correct_answer_document(q2) == {
        "question_type": "short_answer",
        "accepted": [r"^\d{3}-\d{4}$", r"^[A-Z]{2}\d+$"],
        "strip_spaces": False,
        "lowercase": False,
        "regex_enabled": True,
    }
    # Legacy regex documents still grade through the canonical key.
    q2b = _q(
        quiz,
        title="SA2 legacy",
        points="2",
        question_type="short_answer",
        expected={"regex": r"\d{3}-\d{4}"},
    )
    assert grading.auto_score(q2b, {"text": "555-1234"}) == Decimal("2.00")
    assert grading.auto_score(q2b, {"text": "nope"}) == Decimal("0.00")
    # No key → manual.
    q3 = _q(quiz, title="SA3", points="2", question_type="short_answer")
    assert grading.auto_score(q3, {"text": "anything"}) is None


def test_legacy_regex_expected_is_canonicalized_on_read(course: Course, quiz: Quiz) -> None:
    q = _q(
        quiz,
        title="SA legacy stored",
        points="2",
        question_type="short_answer",
        expected={"accepted": ["water"]},
    )
    QuizQuestion.objects.filter(pk=q.pk).update(expected={"accepted": ["water"], "regex": "^H2O$"})
    q.refresh_from_db()

    assert grading.correct_answer_document(q) == {
        "question_type": "short_answer",
        "accepted": ["^water$", "^H2O$"],
        "strip_spaces": False,
        "lowercase": False,
        "regex_enabled": True,
    }
    assert grading.auto_score(q, {"text": "water"}) == Decimal("2.00")
    assert grading.auto_score(q, {"text": "H2O"}) == Decimal("2.00")
    assert grading.auto_score(q, {"text": "salt"}) == Decimal("0.00")


def test_auto_score_numeric_tolerance(course: Course, quiz: Quiz) -> None:
    q = _q(
        quiz,
        title="N",
        points="5",
        question_type="numeric",
        expected={"value": "3.5", "tolerance": "0.5"},
    )
    assert grading.auto_score(q, {"value": "3.9"}) == Decimal("5.00")
    assert grading.auto_score(q, {"value": "4.1"}) == Decimal("0.00")
    q2 = _q(
        quiz,
        title="N2",
        points="5",
        question_type="numeric",
        expected={"value": "10"},
    )
    assert grading.auto_score(q2, {"value": "10.0"}) == Decimal("5.00")
    assert grading.auto_score(q2, {"value": "10.01"}) == Decimal("0.00")


def test_auto_score_true_false(course: Course, quiz: Quiz) -> None:
    q = _q(
        quiz,
        title="TF",
        points="1",
        question_type="true_false",
        expected={"answer": True},
    )
    assert grading.auto_score(q, {"answer": True}) == Decimal("1.00")
    assert grading.auto_score(q, {"answer": False}) == Decimal("0.00")


def test_auto_score_mc_partial_credit(course: Course, quiz: Quiz) -> None:
    q = _q(
        quiz,
        title="MC",
        points="6",
        question_type="multiple_choice",
        selection_mode="multi",
        options=[
            {"text": "A", "is_correct": True},
            {"text": "B", "is_correct": True},
            {"text": "C", "is_correct": False},
            {"text": "D", "is_correct": False},
        ],
    )
    q.refresh_from_db()
    opts = list(q.options.all())
    correct_ids = [o.id for o in opts if o.is_correct]
    wrong_ids = [o.id for o in opts if not o.is_correct]
    # Exact set → full.
    assert grading.auto_score(q, {"option_ids": correct_ids}) == Decimal("6.00")
    # One correct + one wrong → (1-1)/2 = 0.
    assert grading.auto_score(q, {"option_ids": [correct_ids[0], wrong_ids[0]]}) == Decimal("0.00")
    # One correct only → 1/2 = 3.00.
    assert grading.auto_score(q, {"option_ids": [correct_ids[0]]}) == Decimal("3.00")
    # Select-one is all-or-nothing.
    single = _q(
        quiz,
        title="MC1",
        points="4",
        question_type="multiple_choice",
        selection_mode="single",
        options=[
            {"text": "A", "is_correct": True},
            {"text": "B", "is_correct": False},
        ],
    )
    single.refresh_from_db()
    sopts = list(single.options.all())
    good = next(o.id for o in sopts if o.is_correct)
    bad = next(o.id for o in sopts if not o.is_correct)
    assert grading.auto_score(single, {"option_ids": [good]}) == Decimal("4.00")
    assert grading.auto_score(single, {"option_ids": [bad]}) == Decimal("0.00")


def test_auto_score_ordering_and_matching(course: Course, quiz: Quiz) -> None:
    ordering = _q(
        quiz,
        title="Ord",
        points="9",
        question_type="ordering",
        options=[{"text": "1st"}, {"text": "2nd"}, {"text": "3rd"}],
    )
    ordering.refresh_from_db()
    ids = [o.id for o in ordering.options.all()]
    assert grading.auto_score(ordering, {"option_ids": ids}) == Decimal("9.00")
    # A swap fixes only the untouched position → 1/3 = 3.00.
    assert grading.auto_score(ordering, {"option_ids": [ids[0], ids[2], ids[1]]}) == Decimal("3.00")
    matching = _q(
        quiz,
        title="Match",
        points="4",
        question_type="matching",
        match_items=[
            {"left": "Mitochondria", "right": "Powerhouse"},
            {"left": "Nucleus", "right": "Control center"},
            {"left": "Ribosome", "right": "Protein factory"},
            {"left": "Chloroplast", "right": "Photosynthesis"},
        ],
    )
    matching.refresh_from_db()
    items = {m.left: m for m in matching.match_items.all()}
    payload = {
        str(items["Mitochondria"].id): "Powerhouse",
        str(items["Nucleus"].id): "Control center",
        str(items["Ribosome"].id): "Wrong",
        str(items["Chloroplast"].id): "Photosynthesis",
    }
    # 3/4 correct → 3.00.
    assert grading.auto_score(matching, {"matches": payload}) == Decimal("3.00")


def test_auto_score_manual_types(course: Course, quiz: Quiz) -> None:
    essay = _q(quiz, title="E", points="5", question_type="essay")
    assert grading.auto_score(essay, {"text": "long answer"}) is None
    assert grading.auto_score(essay, None) is None


def test_answer_feedback_document_status_and_details(course: Course, quiz: Quiz) -> None:
    short = _q(
        quiz,
        title="SA feedback",
        points="4",
        question_type="short_answer",
        expected={"accepted": ["water"], "lowercase": True},
    )
    feedback = grading.answer_feedback_document(short, {"text": "salt"})
    assert feedback is not None
    assert feedback["status"] == "incorrect"
    assert feedback["answered"] is True
    assert feedback["details"]["accepted"] == ["water"]
    assert feedback["details"]["regex_enabled"] is False
    missing = grading.answer_feedback_document(short, None)
    assert missing is not None and missing["status"] == "unanswered"

    manual = _q(quiz, title="Essay feedback", points="4", question_type="essay")
    unconfigured = _q(quiz, title="Unconfigured", points="4", question_type="short_answer")
    assert grading.answer_feedback_document(manual, {"text": "x"}) is None
    assert grading.answer_feedback_document(unconfigured, {"text": "x"}) is None

    choice = _q(
        quiz,
        title="MC feedback",
        points="6",
        question_type="multiple_choice",
        selection_mode="multi",
        options=[
            {"text": "A", "is_correct": True},
            {"text": "B", "is_correct": True},
            {"text": "C", "is_correct": False},
            {"text": "D", "is_correct": True},
        ],
    )
    choice.refresh_from_db()
    first, second, wrong, missed = list(choice.options.all())
    feedback = grading.answer_feedback_document(
        choice, {"option_ids": [first.id, second.id, wrong.id]}
    )
    assert feedback is not None
    assert feedback["status"] == "partial"
    assert feedback["details"]["options"] == [
        {"id": first.id, "selected": True, "correct": True},
        {"id": second.id, "selected": True, "correct": True},
        {"id": wrong.id, "selected": True, "correct": False},
        {"id": missed.id, "selected": False, "correct": True},
    ]

    ordering = _q(
        quiz,
        title="Ordering feedback",
        points="3",
        question_type="ordering",
        options=[{"text": "One"}, {"text": "Two"}, {"text": "Three"}],
    )
    ordering.refresh_from_db()
    order_ids = [o.id for o in ordering.options.all()]
    feedback = grading.answer_feedback_document(
        ordering, {"option_ids": [order_ids[0], order_ids[2], order_ids[1]]}
    )
    assert feedback is not None
    assert feedback["status"] == "partial"
    assert feedback["details"]["submitted_ids"] == [
        order_ids[0],
        order_ids[2],
        order_ids[1],
    ]
    assert feedback["details"]["correct_ids"] == order_ids

    matching = _q(
        quiz,
        title="Matching feedback",
        points="4",
        question_type="matching",
        match_items=[
            {"left": "Mitochondria", "right": "Powerhouse"},
            {"left": "Nucleus", "right": "Control center"},
        ],
    )
    matching.refresh_from_db()
    items = list(matching.match_items.all())
    feedback = grading.answer_feedback_document(
        matching,
        {
            "matches": {
                str(items[0].id): "Powerhouse",
                str(items[1].id): "Wrong",
            }
        },
    )
    assert feedback is not None
    assert feedback["status"] == "partial"
    assert feedback["details"]["pairs"] == [
        {
            "left_id": items[0].id,
            "submitted_right": "Powerhouse",
            "correct_right": "Powerhouse",
            "correct": True,
        },
        {
            "left_id": items[1].id,
            "submitted_right": "Wrong",
            "correct_right": "Control center",
            "correct": False,
        },
    ]

    # Status uses the correctness fraction, not the rounded point score:
    # zero-point leaves still mark right/wrong and tiny partial credit is
    # not rounded down to "incorrect".
    zero = _q(
        quiz,
        title="Zero-point feedback",
        points="0",
        question_type="short_answer",
        expected={"accepted": ["water"]},
    )
    zero_wrong = grading.answer_feedback_document(zero, {"text": "salt"})
    zero_right = grading.answer_feedback_document(zero, {"text": "water"})
    assert zero_wrong is not None and zero_wrong["status"] == "incorrect"
    assert zero_right is not None and zero_right["status"] == "correct"

    tiny_ordering = _q(
        quiz,
        title="Tiny ordering feedback",
        points="0.01",
        question_type="ordering",
        options=[{"text": "One"}, {"text": "Two"}, {"text": "Three"}],
    )
    tiny_ordering.refresh_from_db()
    tiny_ids = [o.id for o in tiny_ordering.options.all()]
    tiny = grading.answer_feedback_document(
        tiny_ordering, {"option_ids": [tiny_ids[0], tiny_ids[2], tiny_ids[1]]}
    )
    assert tiny is not None and tiny["status"] == "partial"


# --- API: autosave grading + submit ----------------------------------------


def test_autosave_creates_auto_grade(
    course: Course, quiz: Quiz, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["water"]},
            }
        ],
    )
    client, _attempt = _start_attempt(course, quiz, learner)
    qid = QuizQuestion.objects.get(quiz=quiz).id
    _save(client, course, quiz, qid, {"text": "water"})
    grade = QuizAnswerGrade.objects.get(attempt__quiz=quiz, question_id=qid)
    assert grade.state == "graded"
    assert grade.points == Decimal("10.00")
    assert grade.source == "auto"
    assert grade.max_points == Decimal("10.00")
    # Wrong answer → graded zero (distinct from ungraded).
    _save(client, course, quiz, qid, {"text": "wrong"})
    grade.refresh_from_db()
    assert grade.state == "graded" and grade.points == Decimal("0.00")


def test_submit_recomputes_all_leaves(
    course: Course, quiz: Quiz, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "5",
                "question_type": "short_answer",
                "expected": {"accepted": ["yes"]},
            },
            {"title": "Essay", "points": "5", "question_type": "essay"},
        ],
    )
    client, _attempt = _start_attempt(course, quiz, learner)
    q_sa = QuizQuestion.objects.get(quiz=quiz, title="SA")
    _save(client, course, quiz, q_sa.id, {"text": "yes"})
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")
    grades = {g.question.title: g for g in QuizAnswerGrade.objects.filter(attempt__quiz=quiz)}
    assert grades["SA"].points == Decimal("5.00")
    assert grades["Essay"].state == "ungraded"  # manual-only stays ungraded
    # Audit entries exist for the auto writes.
    assert QuizGradeEntry.objects.filter(grade__attempt__quiz=quiz).exists()


def test_manual_grade_cas_and_audit(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(quiz, [{"title": "Essay", "points": "10", "question_type": "essay"}])
    _client_l, _attempt_doc = _start_attempt(course, quiz, learner)
    staff = _client(instructor)
    attempt = QuizAttempt.objects.get(quiz=quiz)
    q = QuizQuestion.objects.get(quiz=quiz)
    url = _grade_url(course, quiz, attempt.id, q.id)
    # First write: no grade row → revision 0.
    resp = staff.put(
        url,
        data=json.dumps({"points": "6.5", "comment": "Good", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["state"] == "graded" and body["points"] == "6.50" and body["source"] == "manual"
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=q)
    assert grade.graded_by == instructor
    # Stale revision → 409.
    resp = staff.put(
        url,
        data=json.dumps({"points": "7", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 409
    # Out-of-range points → 400.
    resp = staff.put(
        url,
        data=json.dumps({"points": "11", "expected_revision": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 400
    # Exclude → state excluded, points cleared.
    resp = staff.put(
        url,
        data=json.dumps({"excluded": True, "expected_revision": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    grade.refresh_from_db()
    assert grade.state == "excluded" and grade.points is None
    # Audit trail: one entry per write.
    assert QuizGradeEntry.objects.filter(grade=grade).count() == 2


def test_comment_only_grade_edit_preserves_score(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(quiz, [{"title": "Essay", "points": "10", "question_type": "essay"}])
    _client_l, _attempt_doc = _start_attempt(course, quiz, learner)
    staff = _client(instructor)
    attempt = QuizAttempt.objects.get(quiz=quiz)
    q = QuizQuestion.objects.get(quiz=quiz)
    url = _grade_url(course, quiz, attempt.id, q.id)
    staff.put(
        url,
        data=json.dumps({"points": "8", "expected_revision": 0}),
        content_type="application/json",
    )
    # Comment-only PUT (no points key) must keep the score.
    resp = staff.put(
        url,
        data=json.dumps({"comment": "Well argued", "expected_revision": 1}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=q)
    assert grade.state == "graded" and grade.points == Decimal("8.00")
    assert grade.comment == "Well argued"
    # Explicit null clears to ungraded.
    resp = staff.put(
        url,
        data=json.dumps({"points": None, "expected_revision": 2}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    grade.refresh_from_db()
    assert grade.state == "ungraded" and grade.points is None


def test_manual_grade_survives_autosave(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["water"]},
            }
        ],
    )
    client, _ = _start_attempt(course, quiz, learner)
    q = QuizQuestion.objects.get(quiz=quiz)
    attempt = QuizAttempt.objects.get(quiz=quiz)
    # Staff override first.
    staff = _client(instructor)
    resp = staff.put(
        _grade_url(course, quiz, attempt.id, q.id),
        data=json.dumps({"points": "7", "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    # Learner autosaves a wrong answer — manual grade must not be overwritten.
    _save(client, course, quiz, q.id, {"text": "wrong"})
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=q)
    assert grade.state == "graded" and grade.points == Decimal("7.00")
    assert grade.source == "manual"


# --- release ---------------------------------------------------------------


def test_release_gates_learner_scores(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["water"]},
            }
        ],
    )
    client, _attempt_doc = _start_attempt(course, quiz, learner)
    q = QuizQuestion.objects.get(quiz=quiz)
    _save(client, course, quiz, q.id, {"text": "water"})
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")

    # Pre-release: no score fields anywhere in the learner payload.
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    body = resp.json()["attempt"]
    assert body["released"] is False
    assert body["grades"] == {}
    assert body["correct_answers"] == {}
    assert body["answer_feedback"] == {}
    assert body["grade_totals"] is None
    assert "points" not in json.dumps(body["responses"])

    staff = _client(instructor)
    # Staff see grades + totals regardless of release.
    staff_attempts = staff.get(f"{BASE.format(course=course.pk)}/{quiz.pk}/attempts/").json()[
        "attempts"
    ]
    assert staff_attempts[0]["grades"][str(q.id)]["points"] == "10.00"
    assert staff_attempts[0]["grade_totals"]["earned"] == "10.00"

    # Release: idempotent POST.
    resp = staff.post(_release_url(course, quiz))
    assert resp.status_code == 200 and resp.json()["released"] is True
    resp2 = staff.post(_release_url(course, quiz))
    assert resp2.json()["released_at"] == resp.json()["released_at"]
    assert QuizRelease.objects.filter(quiz=quiz).count() == 1

    # Post-release learner sees per-question score + totals.
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    body = resp.json()["attempt"]
    assert body["released"] is True
    assert body["grades"][str(q.id)]["points"] == "10.00"
    assert body["grade_totals"]["earned"] == "10.00"
    assert body["grade_totals"]["complete"] is True


def test_release_locks_in_progress_attempt_without_grade_oracle(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["water"]},
            }
        ],
    )
    client, _attempt_doc = _start_attempt(course, quiz, learner)
    q = QuizQuestion.objects.get(quiz=quiz)
    _save(client, course, quiz, q.id, {"text": "wrong"})
    staff = _client(instructor)
    staff.post(_release_url(course, quiz))
    # In-progress + released: read-only, unsubmittable, and no score oracle.
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    body = resp.json()["attempt"]
    assert body["writable"] is False
    assert body["released"] is False
    assert body["grades"] == {}
    assert body["correct_answers"] == {}
    assert body["answer_feedback"] == {}
    assert body["grade_totals"] is None
    resp = client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")
    assert resp.status_code == 409
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    body = resp.json()["attempt"]
    assert body["state"] == "in_progress"
    assert body["released"] is False
    assert body["grades"] == {}
    assert body["correct_answers"] == {}


def test_release_gates_correct_answers(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    specs: list[dict[str, Any]] = [
        {
            "title": "SA",
            "points": "1",
            "question_type": "short_answer",
            "expected": {"accepted": ["water"], "lowercase": True},
        },
        {
            "title": "Num",
            "points": "1",
            "question_type": "numeric",
            "expected": {"value": "3.5", "tolerance": "0.5"},
        },
        {
            "title": "TF",
            "points": "1",
            "question_type": "true_false",
            "expected": {"answer": True},
        },
        {
            "title": "MC",
            "points": "1",
            "question_type": "multiple_choice",
            "selection_mode": "single",
            "options": [
                {"text": "A", "is_correct": True},
                {"text": "B", "is_correct": False},
            ],
        },
        {
            "title": "Ord",
            "points": "1",
            "question_type": "ordering",
            "options": [{"text": "First"}, {"text": "Second"}, {"text": "Third"}],
        },
        {
            "title": "Match",
            "points": "1",
            "question_type": "matching",
            "match_items": [
                {"left": "Mitochondria", "right": "Powerhouse"},
                {"left": "Nucleus", "right": "Control center"},
            ],
        },
        {"title": "Essay", "points": "2", "question_type": "essay"},
        {"title": "File", "points": "1", "question_type": "file_upload"},
        {"title": "Keyless", "points": "1", "question_type": "short_answer"},
    ]
    _quiz, nodes = _published_quiz_with(quiz, specs)
    questions = {spec["title"]: node for spec, node in zip(specs, nodes, strict=True)}
    client, _attempt_doc = _start_attempt(course, quiz, learner)
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")

    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    body = resp.json()["attempt"]
    assert body["released"] is False
    assert body["correct_answers"] == {}
    assert body["answer_feedback"] == {}

    staff = _client(instructor)
    assert staff.post(_release_url(course, quiz)).status_code == 200
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    answers = resp.json()["attempt"]["correct_answers"]

    sa = questions["SA"]
    assert answers[str(sa.id)] == {
        "question_type": "short_answer",
        "accepted": ["water"],
        "strip_spaces": False,
        "lowercase": True,
        "regex_enabled": False,
    }
    num = questions["Num"]
    assert answers[str(num.id)] == {
        "question_type": "numeric",
        "value": "3.5",
        "tolerance": "0.5",
    }
    tf = questions["TF"]
    assert answers[str(tf.id)] == {"question_type": "true_false", "answer": True}

    mc = questions["MC"]
    mc_options = list(mc.options.all())
    assert answers[str(mc.id)]["option_ids"] == [
        str(o.public_id) for o in mc_options if o.is_correct
    ]

    ordering = questions["Ord"]
    ordered_options = list(ordering.options.all())
    assert answers[str(ordering.id)]["option_ids"] == [str(o.public_id) for o in ordered_options]

    matching = questions["Match"]
    match_items = list(matching.match_items.all())
    assert answers[str(matching.id)] == {
        "question_type": "matching",
        "matches": {str(m.id): m.right for m in match_items},
    }

    # Manual-only leaves and auto types without a configured key stay hidden.
    for title in ("Essay", "File", "Keyless"):
        assert str(questions[title].id) not in answers


def test_learner_answer_feedback_uses_public_ids(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    """Post-release learner markup marks items with public_id UUIDs only."""
    specs: list[dict[str, Any]] = [
        {
            "title": "SA",
            "points": "1",
            "question_type": "short_answer",
            "expected": {"accepted": ["water"]},
        },
        {
            "title": "MC",
            "points": "1",
            "question_type": "multiple_choice",
            "selection_mode": "multi",
            "options": [
                {"text": "A", "is_correct": True},
                {"text": "B", "is_correct": True},
                {"text": "C", "is_correct": False},
            ],
        },
        {
            "title": "Ord",
            "points": "1",
            "question_type": "ordering",
            "options": [{"text": "First"}, {"text": "Second"}, {"text": "Third"}],
        },
        {
            "title": "Match",
            "points": "1",
            "question_type": "matching",
            "match_items": [
                {"left": "Mitochondria", "right": "Powerhouse"},
                {"left": "Nucleus", "right": "Control center"},
            ],
        },
        {"title": "Essay", "points": "6", "question_type": "essay"},
    ]
    _quiz, nodes = _published_quiz_with(quiz, specs)
    questions = {spec["title"]: node for spec, node in zip(specs, nodes, strict=True)}
    client, _attempt_doc = _start_attempt(course, quiz, learner)

    mc = questions["MC"]
    mc_options = list(mc.options.all())
    correct_mc = [o for o in mc_options if o.is_correct]
    wrong_mc = next(o for o in mc_options if not o.is_correct)
    _save(
        client,
        course,
        quiz,
        mc.id,
        {"option_ids": [str(o.public_id) for o in correct_mc]},
    )
    _save(client, course, quiz, questions["SA"].id, {"text": "salt"})

    ordering = questions["Ord"]
    ordered = list(ordering.options.all())
    # Swap the last two positions -> partial credit, wrong positions marked.
    submitted_order = [ordered[0], ordered[2], ordered[1]]
    _save(
        client,
        course,
        quiz,
        ordering.id,
        {"option_ids": [str(o.public_id) for o in submitted_order]},
    )

    matching = questions["Match"]
    match_items = list(matching.match_items.all())
    _save(
        client,
        course,
        quiz,
        matching.id,
        {
            # Swap the right-hand values: valid (each used once) but both wrong.
            "matches": {
                str(match_items[0].id): match_items[1].right,
                str(match_items[1].id): match_items[0].right,
            }
        },
    )
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")

    # Released gate: no marks before release.
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    assert resp.json()["attempt"]["answer_feedback"] == {}

    staff = _client(instructor)
    assert staff.post(_release_url(course, quiz)).status_code == 200
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    feedback = resp.json()["attempt"]["answer_feedback"]

    # Manual leaves never get feedback.
    assert str(questions["Essay"].id) not in feedback

    sa = feedback[str(questions["SA"].id)]
    assert sa["question_type"] == "short_answer"
    assert sa["status"] == "incorrect"
    assert sa["answered"] is True

    mc_fb = feedback[str(mc.id)]
    assert mc_fb["status"] == "correct"
    marks = {m["id"]: m for m in mc_fb["details"]["options"]}
    # Every emitted id is the option's public_id UUID string, never the
    # sequential DB id — and no int ids appear anywhere in the payload.
    assert set(marks) == {str(o.public_id) for o in mc_options}
    assert marks[str(wrong_mc.public_id)]["selected"] is False
    for mark in marks.values():
        assert isinstance(mark["id"], str)
        assert mark["selected"] == mark["correct"]
    assert not any(m["selected"] and not m["correct"] for m in marks.values())

    ord_fb = feedback[str(ordering.id)]
    assert ord_fb["status"] == "partial"
    assert ord_fb["details"]["submitted_ids"] == [str(o.public_id) for o in submitted_order]
    assert ord_fb["details"]["correct_ids"] == [str(o.public_id) for o in ordered]

    match_fb = feedback[str(matching.id)]
    assert match_fb["status"] == "incorrect"
    pairs = {p["left_id"]: p for p in match_fb["details"]["pairs"]}
    assert set(pairs) == {m.id for m in match_items}
    first, second = match_items
    assert pairs[first.id]["correct"] is False
    assert pairs[first.id]["submitted_right"] == second.right
    assert pairs[first.id]["correct_right"] == first.right
    assert pairs[second.id]["correct"] is False
    assert pairs[second.id]["submitted_right"] == first.right
    assert pairs[second.id]["correct_right"] == second.right


def test_staff_grade_routes_require_membership(
    course: Course, quiz: Quiz, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(quiz, [{"title": "E", "points": "10", "question_type": "essay"}])
    client, _ = _start_attempt(course, quiz, learner)
    attempt = QuizAttempt.objects.get(quiz=quiz)
    q = QuizQuestion.objects.get(quiz=quiz)
    # Learner (no CourseMember) gets 404 on grade + release routes.
    resp = client.put(
        _grade_url(course, quiz, attempt.id, q.id),
        data=json.dumps({"points": "10"}),
        content_type="application/json",
    )
    assert resp.status_code == 404
    assert client.post(_release_url(course, quiz)).status_code == 404
    assert client.get(_release_url(course, quiz)).status_code == 404


def test_grade_totals_ungraded_vs_zero_vs_excluded(course: Course, quiz: Quiz) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "4",
                "question_type": "short_answer",
                "expected": {"accepted": ["x"]},
            },
            {"title": "Essay", "points": "6", "question_type": "essay"},
        ],
    )
    enrollment = Enrollment.objects.create(
        course=course,
        student=Student.objects.create(
            connection=LmsConnection.objects.create(
                owner=User.objects.create_user(email="c2@x.com", password="pw"),
                provider=LmsConnection.Provider.FAKE,
                base_url="https://z.fake.invalid",
            ),
            provider_user_id="s2",
            name="S2",
        ),
    )
    attempt = attempts_svc.get_or_create_attempt(quiz=quiz, enrollment_id=enrollment.id)[0]
    q_sa = QuizQuestion.objects.get(quiz=quiz, title="SA")
    q_essay = QuizQuestion.objects.get(quiz=quiz, title="Essay")
    # Auto-graded wrong answer → graded zero.
    QuizAnswerGrade.objects.create(
        attempt=attempt,
        question=q_sa,
        state="graded",
        points=Decimal("0"),
        max_points=Decimal("4"),
        source="auto",
    )
    # Essay ungraded → incomplete.
    totals = grading.grade_totals(attempt)
    assert totals["earned"] == "0.00" and totals["ungraded"] == 1 and totals["complete"] is False
    # Exclude the essay → complete with possible reduced.
    QuizAnswerGrade.objects.create(
        attempt=attempt,
        question=q_essay,
        state="excluded",
        max_points=Decimal("6"),
    )
    totals = grading.grade_totals(attempt)
    assert totals["possible"] == "4.00" and totals["complete"] is True


# --- Per-question grading groups + bulk apply -------------------------------


def _extra_enrollments(course: Course, count: int, prefix: str = "x") -> list[Enrollment]:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email=f"conn-{prefix}@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    out = []
    for i in range(count):
        out.append(
            Enrollment.objects.create(
                course=course,
                student=Student.objects.create(
                    connection=connection,
                    provider_user_id=f"{prefix}{i}",
                    name=f"{prefix.upper()}{i}",
                ),
            )
        )
    return out


def _attempt_with_response(
    quiz: Quiz, enrollment: Enrollment, question: QuizQuestion, payload: dict[str, Any]
) -> QuizAttempt:
    attempt, _ = attempts_svc.get_or_create_attempt(quiz=quiz, enrollment_id=enrollment.id)
    attempts_svc.save_response(
        quiz=quiz,
        attempt=attempt,
        question_id=question.id,
        payload=payload,
        expected_revision=None,
    )
    return attempt


def _groups_url(course: Course, quiz: Quiz, qid: int) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/questions/{qid}/grading-groups/"


def _apply_url(course: Course, quiz: Quiz, qid: int) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/questions/{qid}/grades/apply/"


def test_grading_groups_exact_match_and_unanswered(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["water"], "lowercase": True, "strip_spaces": True},
            }
        ],
    )
    q = QuizQuestion.objects.get(quiz=quiz)
    enrollments = _extra_enrollments(course, 3)
    # Two learners give the same answer modulo the lowercase flag.
    _attempt_with_response(quiz, learner[1], q, {"text": "Water"})
    _attempt_with_response(quiz, enrollments[0], q, {"text": " water "})
    # One gives a different answer; one never responds.
    _attempt_with_response(quiz, enrollments[1], q, {"text": "fire"})
    attempts_svc.get_or_create_attempt(quiz=quiz, enrollment_id=enrollments[2].id)

    client = _client(instructor)
    resp = client.get(_groups_url(course, quiz, q.id))
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["question"]["id"] == q.id
    assert doc["question"]["question_type"] == "short_answer"
    assert doc["correct_answer"] == {
        "question_type": "short_answer",
        "accepted": ["water"],
        "strip_spaces": True,
        "lowercase": True,
        "regex_enabled": False,
    }
    groups = doc["groups"]
    # Largest group first: the two "water" answers (normalized equal).
    assert len(groups[0]["members"]) == 2
    assert {m["student_name"] for m in groups[0]["members"]} == {"S1", "X0"}
    assert len(groups) == 3
    unanswered = [g for g in groups if g["key"] is None]
    assert len(unanswered) == 1 and unanswered[0]["label"] == "No answer"
    assert len(unanswered[0]["members"]) == 1
    # Shared response rendered once per group.
    assert groups[0]["members"][0]["response"]["payload"] == {"text": "Water"}


def test_grading_groups_use_display_name_order_when_anonymous(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["water"], "lowercase": True},
            }
        ],
    )
    q = QuizQuestion.objects.get(quiz=quiz)
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-anon@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection, provider_user_id="anon-s", name="Zed Last"
    )
    anon_first = Enrollment.objects.create(course=course, student=student, anon_id="AAAA AAAA")
    learner_enrollment = learner[1]
    Enrollment.objects.filter(pk=learner_enrollment.pk).update(anon_id="ZZZZ ZZZZ")
    learner_enrollment.anon_id = "ZZZZ ZZZZ"
    learner_enrollment.student.name = "Amy Able"
    learner_enrollment.student.save(update_fields=["name"])

    _attempt_with_response(quiz, learner_enrollment, q, {"text": "water"})
    _attempt_with_response(quiz, anon_first, q, {"text": "water"})
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])

    client = _client(instructor)
    resp = client.get(_groups_url(course, quiz, q.id))
    assert resp.status_code == 200
    doc = cast(dict[str, Any], resp.json())
    group_members = cast(list[dict[str, Any]], doc["groups"][0]["members"])
    assert [m["student_name"] for m in group_members] == ["AAAA AAAA", "ZZZZ ZZZZ"]
    assert "Amy Able" not in json.dumps(doc)
    assert "Zed Last" not in json.dumps(doc)


def test_grading_groups_mc_order_and_numeric_canonical(
    course: Course, quiz: Quiz, instructor: User, members: None
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "MC",
                "points": "5",
                "question_type": "multiple_choice",
                "selection_mode": "multi",
                "options": [
                    {"text": "A", "is_correct": True},
                    {"text": "B", "is_correct": True},
                    {"text": "C", "is_correct": False},
                ],
            },
            {
                "title": "N",
                "points": "5",
                "question_type": "numeric",
                "expected": {"value": "2"},
            },
        ],
    )
    q_mc = QuizQuestion.objects.get(quiz=quiz, title="MC")
    q_n = QuizQuestion.objects.get(quiz=quiz, title="N")
    opts = list(q_mc.options.order_by("position"))
    enrollments = _extra_enrollments(course, 2)
    # Same MC selection in different orders → one group.
    _attempt_with_response(
        quiz, enrollments[0], q_mc, {"option_ids": [str(opts[0].public_id), str(opts[1].public_id)]}
    )
    _attempt_with_response(
        quiz, enrollments[1], q_mc, {"option_ids": [str(opts[1].public_id), str(opts[0].public_id)]}
    )
    # Numeric formatting variants → one group.
    _attempt_with_response(quiz, enrollments[0], q_n, {"value": "2.0"})
    _attempt_with_response(quiz, enrollments[1], q_n, {"value": "2.00"})

    client = _client(instructor)
    mc_doc = client.get(_groups_url(course, quiz, q_mc.id)).json()
    assert len(mc_doc["groups"]) == 1
    assert len(mc_doc["groups"][0]["members"]) == 2
    n_doc = client.get(_groups_url(course, quiz, q_n.id)).json()
    assert len(n_doc["groups"]) == 1
    assert len(n_doc["groups"][0]["members"]) == 2


def test_grading_groups_answer_feedback(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "MC",
                "points": "10",
                "question_type": "multiple_choice",
                "selection_mode": "multi",
                "options": [
                    {"text": "A", "is_correct": True},
                    {"text": "B", "is_correct": True},
                    {"text": "C", "is_correct": False},
                ],
            }
        ],
    )
    q = QuizQuestion.objects.get(quiz=quiz)
    opts = list(q.options.order_by("position"))
    enrollments = _extra_enrollments(course, 3)
    # Two learners share the same partial answer (one of two correct picks).
    for e in (learner[1], enrollments[0]):
        _attempt_with_response(
            quiz,
            e,
            q,
            {"option_ids": [str(opts[0].public_id)]},
        )
    # One fully correct answer (both correct options); one never responds.
    _attempt_with_response(
        quiz,
        enrollments[1],
        q,
        {"option_ids": [str(opts[0].public_id), str(opts[1].public_id)]},
    )
    attempts_svc.get_or_create_attempt(quiz=quiz, enrollment_id=enrollments[2].id)

    client = _client(instructor)
    doc = client.get(_groups_url(course, quiz, q.id)).json()
    by_status = {g["answer_feedback"]["status"]: g for g in doc["groups"]}
    assert set(by_status) == {"partial", "correct", "unanswered"}

    partial = by_status["partial"]["answer_feedback"]
    assert partial["question_type"] == "multiple_choice"
    assert partial["answered"] is True
    marks = {m["id"]: m for m in partial["details"]["options"]}
    # Staff id space: sequential int ids, never public_id UUIDs.
    assert set(marks) == {o.id for o in opts}
    assert all(isinstance(i, int) for i in marks)
    assert marks[opts[0].id] == {"id": opts[0].id, "selected": True, "correct": True}
    assert marks[opts[1].id]["selected"] is False and marks[opts[1].id]["correct"] is True
    assert marks[opts[2].id] == {"id": opts[2].id, "selected": False, "correct": False}
    assert len(by_status["partial"]["members"]) == 2

    correct = by_status["correct"]["answer_feedback"]
    assert correct["status"] == "correct"
    unanswered = by_status["unanswered"]["answer_feedback"]
    assert unanswered["status"] == "unanswered" and unanswered["answered"] is False
    assert by_status["unanswered"]["key"] is None


def test_grading_groups_file_uploads_never_group(
    course: Course, quiz: Quiz, instructor: User, members: None
) -> None:
    _published_quiz_with(quiz, [{"title": "F", "points": "10", "question_type": "file_upload"}])
    q = QuizQuestion.objects.get(quiz=quiz)
    enrollments = _extra_enrollments(course, 2)
    for e in enrollments:
        attempt, _ = attempts_svc.get_or_create_attempt(quiz=quiz, enrollment_id=e.id)
        # Simulate an uploaded file answer directly (bytes not needed here).
        from apps.quizzes.models import QuizResponse

        QuizResponse.objects.create(
            attempt=attempt,
            question=q,
            payload={},
            file_object_key=f"quiz-files/{attempt.id}/{q.id}.pdf",
            file_filename="ans.pdf",
            file_size=10,
        )
    client = _client(instructor)
    doc = client.get(_groups_url(course, quiz, q.id)).json()
    assert doc["correct_answer"] is None
    assert len(doc["groups"]) == 2
    assert all(g["label"] == "File upload" for g in doc["groups"])
    assert all(len(g["members"]) == 1 for g in doc["groups"])
    # Manual types carry no auto-grading marks.
    assert all(g["answer_feedback"] is None for g in doc["groups"])


def test_grading_groups_permissions_and_leaf_only(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    group_q = _leaf(quiz, title="Group")
    _leaf(quiz, title="Nested", parent_id=group_q.id, points="10", question_type="essay")
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    q = QuizQuestion.objects.get(quiz=quiz, title="Nested")
    client = _client(instructor)
    # Group (non-leaf) question → 404.
    assert client.get(_groups_url(course, quiz, group_q.id)).status_code == 404
    # Outsider (learner, no membership) → 404.
    learner_client = _client(learner[0])
    assert learner_client.get(_groups_url(course, quiz, q.id)).status_code == 404
    # Unrelated user → 404.
    stranger = _client(User.objects.create_user(email="stranger@example.com", password="pw"))
    assert stranger.get(_groups_url(course, quiz, q.id)).status_code == 404
    assert (
        stranger.post(
            _apply_url(course, quiz, q.id),
            data=json.dumps({"targets": [{"attempt_id": 1}], "points": "1"}),
            content_type="application/json",
        ).status_code
        == 404
    )


def test_apply_group_grade_bulk_cas_and_audit(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(quiz, [{"title": "Essay", "points": "10", "question_type": "essay"}])
    q = QuizQuestion.objects.get(quiz=quiz)
    enrollments = _extra_enrollments(course, 2)
    attempts = [
        _attempt_with_response(quiz, learner[1], q, {"text": "same"}),
        _attempt_with_response(quiz, enrollments[0], q, {"text": "same"}),
        _attempt_with_response(quiz, enrollments[1], q, {"text": "other"}),
    ]
    client = _client(instructor)
    # Current revisions from the groups document.
    doc = client.get(_groups_url(course, quiz, q.id)).json()
    revs = {
        m["attempt_id"]: (m["grade"] or {}).get("revision", 0)
        for g in doc["groups"]
        for m in g["members"]
    }
    targets = [{"attempt_id": a.id, "expected_revision": revs[a.id]} for a in attempts[:2]]
    # One stale target mixed in → conflict, others still save.
    targets.append({"attempt_id": attempts[2].id, "expected_revision": 999})
    targets.append({"attempt_id": 999999})
    resp = client.post(
        _apply_url(course, quiz, q.id),
        data=json.dumps(
            {
                "targets": targets,
                "points": "7.5",
                "comment": "common feedback",
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200
    results = {r["attempt_id"]: r for r in resp.json()["results"]}
    assert results[attempts[0].id]["status"] == "saved"
    assert results[attempts[1].id]["status"] == "saved"
    assert results[attempts[2].id]["status"] == "conflict"
    assert results[999999]["status"] == "missing"
    for a in attempts[:2]:
        grade = QuizAnswerGrade.objects.get(attempt=a, question=q)
        assert grade.state == "graded"
        assert grade.points == Decimal("7.50")
        assert grade.source == "manual"
        assert grade.comment == "common feedback"
        assert grade.graded_by == instructor
    # Audit rows exist for each saved grade.
    assert QuizGradeEntry.objects.filter(grade__attempt__in=attempts[:2]).count() >= 2
    # results_revision bumped per save.
    quiz.refresh_from_db()


def test_apply_group_grade_comment_only_and_bounds(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    _published_quiz_with(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["x"]},
            }
        ],
    )
    q = QuizQuestion.objects.get(quiz=quiz)
    attempt = _attempt_with_response(quiz, learner[1], q, {"text": "x"})
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=q)
    assert grade.state == "graded" and grade.points == Decimal("10.00")
    client = _client(instructor)
    # Comment-only apply (no points key) preserves the auto score.
    resp = client.post(
        _apply_url(course, quiz, q.id),
        data=json.dumps({"targets": [{"attempt_id": attempt.id}], "comment": "well done"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    grade.refresh_from_db()
    assert grade.points == Decimal("10.00")
    assert grade.comment == "well done"
    assert grade.source == "manual"
    # Out-of-bounds points → per-target invalid, no write.
    resp = client.post(
        _apply_url(course, quiz, q.id),
        data=json.dumps({"targets": [{"attempt_id": attempt.id}], "points": "99"}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    result = resp.json()["results"][0]
    assert result["status"] == "invalid"
    grade.refresh_from_db()
    assert grade.points == Decimal("10.00")


def test_apply_group_grade_excluded_tri_state(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: tuple[User, Enrollment]
) -> None:
    """Omitted `excluded` preserves exclusion; explicit false clears it."""
    _published_quiz_with(quiz, [{"title": "Essay", "points": "10", "question_type": "essay"}])
    q = QuizQuestion.objects.get(quiz=quiz)
    attempt = _attempt_with_response(quiz, learner[1], q, {"text": "x"})
    client = _client(instructor)
    # Exclude the member via the single-grade PUT.
    resp = client.put(
        _grade_url(course, quiz, attempt.id, q.id),
        data=json.dumps({"excluded": True}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    grade = QuizAnswerGrade.objects.get(attempt=attempt, question=q)
    assert grade.state == "excluded"
    rev = grade.revision
    # Bulk apply without `excluded` (comment only) keeps the exclusion.
    resp = client.post(
        _apply_url(course, quiz, q.id),
        data=json.dumps(
            {"targets": [{"attempt_id": attempt.id, "expected_revision": rev}], "comment": "n/a"}
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["results"][0]["status"] == "saved"
    grade.refresh_from_db()
    assert grade.state == "excluded"
    assert grade.comment == "n/a"
    # Explicit excluded=false clears the exclusion back to ungraded.
    resp = client.post(
        _apply_url(course, quiz, q.id),
        data=json.dumps(
            {
                "targets": [{"attempt_id": attempt.id, "expected_revision": grade.revision}],
                "excluded": False,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 200
    grade.refresh_from_db()
    assert grade.state == "ungraded"
