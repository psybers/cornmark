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
    # Regex-only key.
    q2 = _q(
        quiz,
        title="SA2",
        points="2",
        question_type="short_answer",
        expected={"regex": r"\d{3}-\d{4}"},
    )
    assert grading.auto_score(q2, {"text": "555-1234"}) == Decimal("2.00")
    assert grading.auto_score(q2, {"text": "nope"}) == Decimal("0.00")
    # No key → manual.
    q3 = _q(quiz, title="SA3", points="2", question_type="short_answer")
    assert grading.auto_score(q3, {"text": "anything"}) is None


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


def test_released_grades_hidden_until_submit(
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
    # In-progress + released: no score oracle.
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    body = resp.json()["attempt"]
    assert body["released"] is False
    assert body["grades"] == {}
    assert body["grade_totals"] is None
    # After submit the released grades appear.
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")
    resp = client.get(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    body = resp.json()["attempt"]
    assert body["released"] is True
    assert body["grades"][str(q.id)]["points"] == "0.00"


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
