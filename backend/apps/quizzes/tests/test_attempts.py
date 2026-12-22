"""P27-01 quiz attempt/response tests: windows, freeze, autosave, files."""

import json
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes import attempts as attempt_services
from apps.quizzes import grading, services
from apps.quizzes.models import Quiz, QuizAttempt, QuizQuestion, QuizRelease, QuizResponse

BASE = "/api/v1/courses/{course}/quizzes"
LEARNER = "/api/v1/learner/courses/{course}/quizzes"

PDF_BYTES = b"%PDF-1.4 fake" + b"\x00" * 32
EXE_BYTES = b"MZ" + b"\x00" * 32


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
        external_assignment_id="ext-q-att",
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


def _publish(quiz: Quiz) -> Quiz:
    services.create_question(
        quiz=quiz,
        title="Define osmosis",
        points="10",
        question_type=QuizQuestion.Type.SHORT_ANSWER,
        expected={"accepted": ["water"]},
    )
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()  # publish mutated a locked copy; keep fixture fresh
    return quiz


def _learner(course: Course, email: str = "learner@example.com") -> tuple[User, Enrollment]:
    connection = LmsConnection.objects.create(
        owner=User.objects.create_user(email=f"conn-{email}", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://z.fake.invalid",
    )
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="S1")
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email=email, password="pw")
    approved_learner_link(user=user, enrollment=enrollment)
    return user, enrollment


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _quiz_url(course: Course, quiz: Quiz, suffix: str = "") -> str:
    return f"{LEARNER.format(course=course.pk)}/{quiz.pk}/{suffix}"


def _staff_url(course: Course, quiz: Quiz, suffix: str = "") -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/{suffix}"


def _resp_url(course: Course, quiz: Quiz, question_id: int) -> str:
    return _quiz_url(course, quiz, f"attempt/responses/{question_id}/")


# --- discovery + detail ----------------------------------------------------


def test_learner_quiz_list_only_published(course: Course, members: None, quiz: Quiz) -> None:
    user, _e = _learner(course)
    client = _client(user)
    resp = client.get(f"/api/v1/learner/courses/{course.pk}/quizzes/")
    assert resp.status_code == 200
    assert resp.json()["quizzes"] == []
    _publish(quiz)
    resp = client.get(f"/api/v1/learner/courses/{course.pk}/quizzes/")
    assert [q["id"] for q in resp.json()["quizzes"]] == [quiz.pk]


def test_learner_quiz_payloads_include_course_timezone(
    course: Course, members: None, quiz: Quiz
) -> None:
    course.lms_time_zone = "America/Chicago"
    course.save(update_fields=["lms_time_zone"])
    _publish(quiz)
    user, _e = _learner(course)
    client = _client(user)

    row = client.get(f"/api/v1/learner/courses/{course.pk}/quizzes/").json()["quizzes"][0]
    assert row["time_zone"] == "America/Chicago"
    detail = client.get(_quiz_url(course, quiz)).json()
    assert detail["time_zone"] == "America/Chicago"


def test_learner_quiz_list_includes_late_acceptance_window(
    course: Course, members: None, quiz: Quiz
) -> None:
    """Coursework grouping needs the same acceptance window as the detail page."""
    _publish(quiz)
    quiz.due_at = timezone.now() + timedelta(days=1)
    quiz.allow_late_submissions = True
    quiz.late_cutoff_at = timezone.now() + timedelta(days=2)
    quiz.save()
    user, _e = _learner(course)
    client = _client(user)

    row = client.get(f"/api/v1/learner/courses/{course.pk}/quizzes/").json()["quizzes"][0]
    assert row["allow_late_submissions"] is True
    actual = datetime.fromisoformat(row["late_acceptance_deadline"].replace("Z", "+00:00"))
    assert actual == quiz.late_cutoff_at


def test_learner_quiz_list_reports_release(course: Course, members: None, quiz: Quiz) -> None:
    """``released`` is true only for a submitted attempt after grade release;
    ``grade_released`` reports the course-wide closure independently."""
    user, _e = _learner(course)
    client = _client(user)
    _publish(quiz)
    url = f"/api/v1/learner/courses/{course.pk}/quizzes/"

    row = client.get(url).json()["quizzes"][0]
    assert row["released"] is False
    assert row["grade_released"] is False

    # A submitted attempt before release sees its grades after release.
    client.post(_quiz_url(course, quiz, "attempt/"))
    client.post(_quiz_url(course, quiz, "attempt/submit/"))

    # A second learner's in-progress attempt stays non-released for them.
    in_progress_user, _e_ip = _learner(course, email="inprogress@example.com")
    in_progress_client = _client(in_progress_user)
    in_progress_client.post(_quiz_url(course, quiz, "attempt/"))

    QuizRelease.objects.create(quiz=quiz, released_at=timezone.now())
    row = client.get(url).json()["quizzes"][0]
    assert row["attempt_state"] == "submitted"
    assert row["released"] is True
    assert row["grade_released"] is True

    row = in_progress_client.get(url).json()["quizzes"][0]
    assert row["attempt_state"] == "in_progress"
    assert row["released"] is False
    assert row["grade_released"] is True

    # A learner with no attempt never sees released grades but does see
    # the course-wide closure signal.
    other, _e2 = _learner(course, email="learner2@example.com")
    row = _client(other).get(url).json()["quizzes"][0]
    assert row["released"] is False
    assert row["grade_released"] is True


def test_grade_release_closes_quiz_start_writes_and_submit(
    course: Course, members: None, quiz: Quiz
) -> None:
    """An existing in-progress attempt becomes read-only at release, and
    learners who never started cannot create an attempt afterwards."""
    _publish(quiz)
    user, enrollment = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    other, other_enrollment = _learner(course, email="late-starter@example.com")
    other_client = _client(other)
    QuizRelease.objects.create(quiz=quiz, released_at=timezone.now())

    resp = other_client.post(_quiz_url(course, quiz, "attempt/"))
    assert resp.status_code == 409
    assert not QuizAttempt.objects.filter(quiz=quiz, enrollment=other_enrollment).exists()

    attempt_doc = client.get(_quiz_url(course, quiz, "attempt/")).json()["attempt"]
    assert attempt_doc["state"] == "in_progress"
    assert attempt_doc["writable"] is False

    question = QuizQuestion.objects.get(quiz=quiz, question_type=QuizQuestion.Type.SHORT_ANSWER)
    resp = client.put(
        _resp_url(course, quiz, question.pk),
        {"payload": {"text": "water"}},
        content_type="application/json",
    )
    assert resp.status_code == 409
    resp = client.post(_quiz_url(course, quiz, "attempt/submit/"))
    assert resp.status_code == 409
    attempt = QuizAttempt.objects.get(quiz=quiz, enrollment=enrollment)
    assert attempt.state == QuizAttempt.State.IN_PROGRESS

    detail = client.get(_quiz_url(course, quiz))
    assert detail.status_code == 200
    assert detail.json()["grade_released"] is True


def test_learner_detail_hides_answers_and_points(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    resp = _client(user).get(_quiz_url(course, quiz))
    assert resp.status_code == 200
    body = resp.json()
    assert body["questions"], "expected question tree"
    for node in body["questions"]:
        assert node["expected"] is None
        assert node["points"] is None
        for opt in node.get("options", []):
            assert "is_correct" not in opt


def test_learner_detail_reports_paginate_by_group(
    course: Course, members: None, quiz: Quiz
) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    client = _client(user)
    assert client.get(_quiz_url(course, quiz)).json()["paginate_by_group"] is False
    services.update_quiz(quiz=quiz, paginate_by_group=True, paginate_by_group_set=True)
    assert client.get(_quiz_url(course, quiz)).json()["paginate_by_group"] is True
    # The staff preview serves the same document.
    staff = _client(User.objects.get(email="instructor@example.com"))
    assert staff.get(_staff_url(course, quiz, "preview/")).json()["paginate_by_group"] is True


def test_learner_detail_404_for_draft_and_outsider(
    course: Course, members: None, quiz: Quiz
) -> None:
    _publish(quiz)
    outsider = User.objects.create_user(email="out@example.com", password="pw")
    client = _client(outsider)
    assert client.get(_quiz_url(course, quiz)).status_code == 404
    draft = services.create_quiz(
        course=course,
        assignment=Assignment.objects.create(
            course=course, external_assignment_id="ext-q2", name="Q2", points_possible=Decimal("5")
        ),
    )
    user, _e = _learner(course)
    assert _client(user).get(_quiz_url(course, draft)).status_code == 404


# --- attempt lifecycle -----------------------------------------------------


def test_attempt_create_get_and_submit(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    client = _client(user)
    resp = client.get(_quiz_url(course, quiz, "attempt/"))
    assert resp.json()["attempt"] is None
    resp = client.post(_quiz_url(course, quiz, "attempt/"))
    assert resp.status_code == 200
    attempt = resp.json()["attempt"]
    assert attempt["state"] == "in_progress"
    assert attempt["writable"] is True
    # Idempotent: second POST returns the same attempt.
    resp2 = client.post(_quiz_url(course, quiz, "attempt/"))
    assert resp2.json()["attempt"]["id"] == attempt["id"]
    resp3 = client.post(_quiz_url(course, quiz, "attempt/submit/"))
    assert resp3.json()["attempt"]["state"] == "submitted"
    assert resp3.json()["attempt"]["writable"] is False
    assert QuizAttempt.objects.count() == 1


def test_attempt_blocked_before_open(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    quiz.open_at = timezone.now() + timedelta(days=1)
    quiz.save()
    user, _e = _learner(course)
    resp = _client(user).post(_quiz_url(course, quiz, "attempt/"))
    assert resp.status_code == 409


def test_attempt_blocked_after_due(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    quiz.due_at = timezone.now() - timedelta(minutes=1)
    quiz.save()
    question = QuizQuestion.objects.get(quiz=quiz)
    resp = client.put(
        _resp_url(course, quiz, question.pk),
        data=json.dumps({"payload": {"text": "water"}}),
        content_type="application/json",
    )
    assert resp.status_code == 409
    resp = client.post(_quiz_url(course, quiz, "attempt/submit/"))
    assert resp.status_code == 409


# --- autosave --------------------------------------------------------------


def test_autosave_per_type_and_cas(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    question = QuizQuestion.objects.get(quiz=quiz)
    url = _resp_url(course, quiz, question.pk)
    # First save creates the response.
    resp = client.put(
        url, data=json.dumps({"payload": {"text": "water"}}), content_type="application/json"
    )
    assert resp.status_code == 200
    saved = resp.json()["attempt"]["responses"][str(question.pk)]
    assert saved["payload"] == {"text": "water"}
    assert saved["revision"] == 0
    # CAS: stale revision conflicts; correct revision saves.
    resp = client.put(
        url,
        data=json.dumps({"payload": {"text": "h2o"}, "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    resp = client.put(
        url,
        data=json.dumps({"payload": {"text": "bad"}, "expected_revision": 0}),
        content_type="application/json",
    )
    assert resp.status_code == 409
    # Invalid payload rejected.
    resp = client.put(
        url, data=json.dumps({"payload": {"text": 5}}), content_type="application/json"
    )
    assert resp.status_code == 400


def test_autosave_rejects_group_and_foreign_question(
    course: Course, members: None, quiz: Quiz
) -> None:
    group = services.create_question(quiz=quiz, title="Section", points=None)
    leaf = services.create_question(
        quiz=quiz,
        title="Q",
        points="10",
        parent_id=group.id,
        question_type=QuizQuestion.Type.SHORT_ANSWER,
        expected={"accepted": ["x"]},
    )
    services.publish_quiz(quiz=quiz)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    resp = client.put(
        _resp_url(course, quiz, group.id),
        data=json.dumps({"payload": {"text": "x"}}),
        content_type="application/json",
    )
    assert resp.status_code == 404
    # A question id from another quiz 404s.
    other = services.create_quiz(
        course=course,
        assignment=Assignment.objects.create(
            course=course, external_assignment_id="e3", name="Q3", points_possible=Decimal("5")
        ),
    )
    foreign = services.create_question(
        quiz=other,
        title="F",
        points="5",
        question_type=QuizQuestion.Type.SHORT_ANSWER,
        expected={"accepted": ["x"]},
    )
    resp = client.put(
        _resp_url(course, quiz, foreign.id),
        data=json.dumps({"payload": {"text": "x"}}),
        content_type="application/json",
    )
    assert resp.status_code == 404
    assert leaf is not None


def test_submitted_attempt_is_frozen(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    client.post(_quiz_url(course, quiz, "attempt/submit/"))
    question = QuizQuestion.objects.get(quiz=quiz)
    resp = client.put(
        _resp_url(course, quiz, question.pk),
        data=json.dumps({"payload": {"text": "late"}}),
        content_type="application/json",
    )
    assert resp.status_code == 409


# --- file upload ------------------------------------------------------------


def _file_question(quiz: Quiz) -> QuizQuestion:
    return services.create_question(
        quiz=quiz,
        title="Upload",
        points="10",
        question_type=QuizQuestion.Type.FILE_UPLOAD,
    )


def test_file_upload_and_download(course: Course, members: None, quiz: Quiz) -> None:
    question = _file_question(quiz)
    services.publish_quiz(quiz=quiz)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    url = _resp_url(course, quiz, question.pk) + "file/"
    # Wrong type rejected.
    resp = client.post(
        url, {"file": SimpleUploadedFile("x.exe", EXE_BYTES, "application/octet-stream")}
    )
    assert resp.status_code == 400
    # PDF accepted.
    resp = client.post(url, {"file": SimpleUploadedFile("ans.pdf", PDF_BYTES, "application/pdf")})
    assert resp.status_code == 200
    assert resp.json()["has_file"] is True
    dl = client.get(url + "download/")
    assert dl.status_code == 200
    assert dl.content == PDF_BYTES
    # Staff can read the same file.
    staff = _client(User.objects.get(email="instructor@example.com"))
    attempt = QuizAttempt.objects.get()
    staff_url = _staff_url(course, quiz, f"attempts/{attempt.id}/responses/{question.id}/file/")
    resp = staff.get(staff_url)
    assert resp.status_code == 200
    # Clear.
    resp = client.delete(url)
    assert resp.status_code == 200
    assert resp.json()["has_file"] is False
    assert client.get(url + "download/").status_code == 404


def test_file_upload_respects_question_allowed_types(
    course: Course, members: None, quiz: Quiz
) -> None:
    question = services.create_question(
        quiz=quiz,
        title="Upload",
        points="10",
        question_type=QuizQuestion.Type.FILE_UPLOAD,
        allowed_file_types=["pdf"],
    )
    services.publish_quiz(quiz=quiz)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    url = _resp_url(course, quiz, question.pk) + "file/"

    # PNG is in the global catalog but not this question's allowlist.
    png = SimpleUploadedFile("diagram.png", b"\x89PNG" + b"\x00" * 32, "image/png")
    resp = client.post(url, {"file": png})
    assert resp.status_code == 400
    assert "pdf" in resp.json()["field_errors"]["file"][0]

    # PDF passes; a .jpg file maps to the ``jpeg`` token, still rejected.
    resp = client.post(url, {"file": SimpleUploadedFile("ans.pdf", PDF_BYTES, "application/pdf")})
    assert resp.status_code == 200
    jpg = SimpleUploadedFile("photo.jpg", b"\xff\xd8\xff" + b"\x00" * 32, "image/jpeg")
    resp = client.post(url, {"file": jpg})
    assert resp.status_code == 400


def test_file_upload_jpeg_alias_covers_jpg_and_jpeg(
    course: Course, members: None, quiz: Quiz
) -> None:
    question = services.create_question(
        quiz=quiz,
        title="Upload",
        points="10",
        question_type=QuizQuestion.Type.FILE_UPLOAD,
        allowed_file_types=["jpeg"],
    )
    services.publish_quiz(quiz=quiz)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    url = _resp_url(course, quiz, question.pk) + "file/"
    for name in ("a.jpg", "b.jpeg"):
        resp = client.post(
            url,
            {"file": SimpleUploadedFile(name, b"\xff\xd8\xff" + b"\x00" * 32, "image/jpeg")},
        )
        assert resp.status_code == 200


def test_learner_questions_document_includes_allowed_file_types(
    course: Course, members: None, quiz: Quiz
) -> None:
    services.create_question(
        quiz=quiz,
        title="Upload",
        points="10",
        question_type=QuizQuestion.Type.FILE_UPLOAD,
        allowed_file_types=["pdf", "csv"],
    )
    services.publish_quiz(quiz=quiz)
    user, _e = _learner(course)
    client = _client(user)
    resp = client.get(_quiz_url(course, quiz))
    assert resp.status_code == 200
    node = resp.json()["questions"][0]
    assert node["allowed_file_types"] == ["csv", "pdf"]


def test_file_answer_is_private_to_owner_and_staff(
    course: Course, members: None, quiz: Quiz
) -> None:
    question = _file_question(quiz)
    services.publish_quiz(quiz=quiz)
    user, _e = _learner(course)
    other, _e2 = _learner(course, email="other@example.com")
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    client.post(
        _resp_url(course, quiz, question.pk) + "file/",
        {"file": SimpleUploadedFile("ans.pdf", PDF_BYTES, "application/pdf")},
    )
    # Other learner has no attempt -> 404 on download.
    other_client = _client(other)
    other_client.post(_quiz_url(course, quiz, "attempt/"))
    assert (
        other_client.get(_resp_url(course, quiz, question.pk) + "file/download/").status_code == 404
    )


# --- staff attempts ----------------------------------------------------------


def test_staff_attempt_list_no_scores(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    question = QuizQuestion.objects.get(quiz=quiz)
    client.put(
        _resp_url(course, quiz, question.pk),
        data=json.dumps({"payload": {"text": "water"}}),
        content_type="application/json",
    )
    staff = _client(User.objects.get(email="instructor@example.com"))
    resp = staff.get(_staff_url(course, quiz, "attempts/"))
    assert resp.status_code == 200
    body = resp.json()["attempts"]
    assert len(body) == 1
    assert body[0]["state"] == "in_progress"
    feedback = body[0]["answer_feedback"][str(question.pk)]
    assert feedback["status"] == "correct"
    assert feedback["answered"] is True
    assert feedback["details"]["accepted"] == ["water"]
    assert "score" not in json.dumps(body).lower()
    # Outsider staff-less user gets 404.
    outsider = User.objects.create_user(email="out2@example.com", password="pw")
    assert _client(outsider).get(_staff_url(course, quiz, "attempts/")).status_code == 404


def test_staff_attempt_list_uses_display_name_for_anonymous_grading(
    course: Course, members: None, quiz: Quiz
) -> None:
    _publish(quiz)
    user, enrollment = _learner(course)
    enrollment.student.name = "Real Student Name"
    enrollment.student.save(update_fields=["name"])
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])

    staff = _client(User.objects.get(email="instructor@example.com"))
    resp = staff.get(_staff_url(course, quiz, "attempts/"))
    assert resp.status_code == 200
    body = resp.json()["attempts"][0]
    assert body["student_name"] == enrollment.anon_id
    assert body["anon_id"] == enrollment.anon_id
    assert "Real Student Name" not in json.dumps(resp.json())


def test_staff_preview_returns_learner_safe_document_for_draft(
    course: Course, members: None, quiz: Quiz
) -> None:
    leaf = services.create_question(
        quiz=quiz,
        title="Define osmosis",
        points="10",
        question_type=QuizQuestion.Type.SHORT_ANSWER,
        expected={"accepted": ["water"]},
    )
    mc = services.create_question(
        quiz=quiz,
        title="Pick one",
        points="5",
        question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
        selection_mode=QuizQuestion.SelectionMode.SINGLE,
        options=[{"text": "A", "is_correct": True}, {"text": "B"}],
    )
    staff = _client(User.objects.get(email="instructor@example.com"))
    resp = staff.get(_staff_url(course, quiz, "preview/"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "draft"
    assert body["questions"], "expected question tree"
    nodes = {node["id"]: node for node in body["questions"]}
    assert nodes[leaf.id]["expected"] is None
    assert nodes[leaf.id]["points"] is None
    for opt in nodes[mc.id]["options"]:
        assert set(opt) == {"id", "text"}
    # Preview is read-only: no attempt or response rows are created.
    assert QuizAttempt.objects.count() == 0


def test_staff_preview_requires_course_membership(
    course: Course, members: None, quiz: Quiz
) -> None:
    learner, _enrollment = _learner(course)
    assert _client(learner).get(_staff_url(course, quiz, "preview/")).status_code == 404
    outsider = User.objects.create_user(email="preview-out@example.com", password="pw")
    assert _client(outsider).get(_staff_url(course, quiz, "preview/")).status_code == 404


def test_unpublish_blocked_once_attempt_exists(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    _client(user).post(_quiz_url(course, quiz, "attempt/"))
    from config.exceptions import ConflictError

    with pytest.raises(ConflictError):
        services.unpublish_quiz(quiz=quiz)


# --- misc invariants ---------------------------------------------------------


def test_attempt_bumps_results_revision(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    before = quiz.results_revision
    user, _e = _learner(course)
    _client(user).post(_quiz_url(course, quiz, "attempt/"))
    quiz.refresh_from_db()
    assert quiz.results_revision == before + 1


# --- per-type payload validation --------------------------------------------


def _typed_quiz(course: Course) -> tuple[Quiz, dict[str, QuizQuestion]]:
    """Published quiz with one leaf of every payload-carrying type."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-types",
        name="Typed quiz",
        points_possible=Decimal("10"),
    )
    quiz = services.create_quiz(course=course, assignment=assignment)
    questions = {
        "numeric": services.create_question(
            quiz=quiz,
            title="Num",
            points="2",
            question_type=QuizQuestion.Type.NUMERIC,
        ),
        "tf": services.create_question(
            quiz=quiz,
            title="TF",
            points="2",
            question_type=QuizQuestion.Type.TRUE_FALSE,
            expected={"answer": True},
        ),
        "mc_single": services.create_question(
            quiz=quiz,
            title="MC1",
            points="2",
            question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
            selection_mode=QuizQuestion.SelectionMode.SINGLE,
            options=[{"text": "A", "is_correct": True}, {"text": "B"}],
        ),
        "mc_multi": services.create_question(
            quiz=quiz,
            title="MC2",
            points="2",
            question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
            selection_mode=QuizQuestion.SelectionMode.MULTI,
            options=[
                {"text": "A", "is_correct": True},
                {"text": "B", "is_correct": True},
                {"text": "C"},
            ],
        ),
        "ordering": services.create_question(
            quiz=quiz,
            title="Ord",
            points="1",
            question_type=QuizQuestion.Type.ORDERING,
            options=[{"text": "1st"}, {"text": "2nd"}, {"text": "3rd"}],
        ),
        "matching": services.create_question(
            quiz=quiz,
            title="Match",
            points="1",
            question_type=QuizQuestion.Type.MATCHING,
            match_items=[
                {"left": "L1", "right": "R1"},
                {"left": "L2", "right": "R2"},
            ],
        ),
    }
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    return quiz, questions


def test_payload_validation_per_type(course: Course, members: None) -> None:
    quiz, q = _typed_quiz(course)
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))

    def put(qid: int, payload: Any) -> Any:
        return client.put(
            _resp_url(course, quiz, qid),
            data=json.dumps({"payload": payload}),
            content_type="application/json",
        )

    # numeric: decimal string normalized; junk rejected.
    assert put(q["numeric"].id, {"value": "3.14"}).status_code == 200
    assert put(q["numeric"].id, {"value": "abc"}).status_code == 400
    # true/false: strict bool.
    assert put(q["tf"].id, {"answer": True}).status_code == 200
    assert put(q["tf"].id, {"answer": "true"}).status_code == 400
    # MC select-one: exactly one valid option public_id.
    opt_a = q["mc_single"].options.get(text="A")
    opt_b = q["mc_single"].options.get(text="B")
    pub_a, pub_b = str(opt_a.public_id), str(opt_b.public_id)
    assert put(q["mc_single"].id, {"option_ids": [pub_a]}).status_code == 200
    # Equivalent UUID spellings (uppercase) resolve to the same option.
    assert put(q["mc_single"].id, {"option_ids": [pub_a.upper()]}).status_code == 200
    assert put(q["mc_single"].id, {"option_ids": [pub_a, pub_b]}).status_code == 400
    # Raw sequential DB ids and non-uuid strings are rejected.
    assert put(q["mc_single"].id, {"option_ids": [opt_a.id]}).status_code == 400
    assert put(q["mc_single"].id, {"option_ids": ["not-a-uuid"]}).status_code == 400
    # A public_id from another question's options is rejected.
    ordering_first = q["ordering"].options.order_by("position").first()
    assert ordering_first is not None
    foreign = str(ordering_first.public_id)
    assert put(q["mc_single"].id, {"option_ids": [foreign]}).status_code == 400
    # MC select-many: subset of valid ids allowed.
    m_opts = list(q["mc_multi"].options.order_by("position"))
    pubs = [str(o.public_id) for o in m_opts]
    assert put(q["mc_multi"].id, {"option_ids": pubs[:2]}).status_code == 200
    unknown = "99999999-9999-4999-8999-999999999999"
    assert put(q["mc_multi"].id, {"option_ids": [unknown]}).status_code == 400
    # ordering: full permutation required.
    o_opts = list(q["ordering"].options.order_by("position"))
    o_pubs = [str(o.public_id) for o in o_opts]
    assert put(q["ordering"].id, {"option_ids": o_pubs}).status_code == 200
    assert put(q["ordering"].id, {"option_ids": o_pubs[:1]}).status_code == 400
    # matching: every left mapped to a valid right.
    items = list(q["matching"].match_items.order_by("position"))
    good = {str(items[0].id): "R1", str(items[1].id): "R2"}
    assert put(q["matching"].id, {"matches": good}).status_code == 200
    assert put(q["matching"].id, {"matches": {str(items[0].id): "R1"}}).status_code == 400
    bad = {str(items[0].id): "bogus", str(items[1].id): "R2"}
    assert put(q["matching"].id, {"matches": bad}).status_code == 400
    # Duplicate right-hand values are rejected (learner UI disables them).
    dupe = {str(items[0].id): "R1", str(items[1].id): "R1"}
    assert put(q["matching"].id, {"matches": dupe}).status_code == 400


def test_ordering_options_do_not_leak_key(course: Course, members: None, monkeypatch: Any) -> None:
    """Ordering authored order is the answer key — the learner document
    must shuffle options and drop position/is_correct (review H1)."""
    quiz, q = _typed_quiz(course)
    authored = [str(o.public_id) for o in q["ordering"].options.order_by("position")]
    real_ids = {o.id for o in q["ordering"].options.all()}

    class _Reverse:
        @staticmethod
        def shuffle(seq: list[Any]) -> None:
            seq.reverse()

    monkeypatch.setattr("apps.quizzes.attempts.random.SystemRandom", lambda: _Reverse)
    user, _e = _learner(course)
    resp = _client(user).get(_quiz_url(course, quiz))
    node = next(n for n in resp.json()["questions"] if n["id"] == q["ordering"].id)
    emitted = node["options"]
    assert [o["id"] for o in emitted] == list(reversed(authored))
    for opt in emitted:
        assert set(opt) == {"id", "text"}
        # Learner-facing ids are opaque UUIDs, never the sequential DB ids
        # that would reveal authored (key) order when sorted.
        assert opt["id"] not in {str(i) for i in real_ids}
        uuid.UUID(opt["id"])


def test_option_response_round_trips_public_ids(course: Course, members: None) -> None:
    """Learner submits ``public_id`` UUIDs; storage/grading keep real ids
    and the learner attempt document translates back (ADR 0086)."""
    quiz, q = _typed_quiz(course)
    ordering = q["ordering"]
    opts = list(ordering.options.order_by("position"))
    pubs = [str(o.public_id) for o in opts]
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    resp = client.put(
        _resp_url(course, quiz, ordering.id),
        data=json.dumps({"payload": {"option_ids": pubs}}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    # Stored payload keeps internal DB ids so grading/export are unchanged.
    stored = QuizResponse.objects.get(question=ordering).payload["option_ids"]
    assert stored == [o.id for o in opts]
    # The learner-facing attempt doc returns the public ids they submitted.
    saved = resp.json()["attempt"]["responses"][str(ordering.id)]
    assert saved["payload"]["option_ids"] == pubs


def test_mc_randomize_options_shuffle(course: Course, members: None, monkeypatch: Any) -> None:
    """MC options shuffle for learners only when the author opted in;
    a fixed-order MC keeps authored order."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-shuffle",
        name="Shuffle quiz",
        points_possible=Decimal("4"),
    )
    quiz = services.create_quiz(course=course, assignment=assignment)
    shuffled = services.create_question(
        quiz=quiz,
        title="Shuffled MC",
        points="2",
        question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
        selection_mode=QuizQuestion.SelectionMode.SINGLE,
        randomize_options=True,
        options=[
            {"text": "A", "is_correct": True},
            {"text": "B"},
            {"text": "C"},
        ],
    )
    fixed = services.create_question(
        quiz=quiz,
        title="Fixed MC",
        points="2",
        question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
        selection_mode=QuizQuestion.SelectionMode.SINGLE,
        options=[
            {"text": "A", "is_correct": True},
            {"text": "B"},
        ],
    )
    services.publish_quiz(quiz=quiz)

    class _Reverse:
        @staticmethod
        def shuffle(seq: list[Any]) -> None:
            seq.reverse()

    monkeypatch.setattr("apps.quizzes.attempts.random.SystemRandom", lambda: _Reverse)
    user, _e = _learner(course)
    resp = _client(user).get(_quiz_url(course, quiz))
    nodes = {n["id"]: n for n in resp.json()["questions"]}
    authored = [str(o.public_id) for o in shuffled.options.order_by("position")]
    emitted = nodes[shuffled.id]["options"]
    assert [o["id"] for o in emitted] == list(reversed(authored))
    for opt in emitted:
        assert set(opt) == {"id", "text"}
    fixed_authored = [str(o.public_id) for o in fixed.options.order_by("position")]
    assert [o["id"] for o in nodes[fixed.id]["options"]] == fixed_authored


def _shuffle_tree_quiz(course: Course) -> tuple[Quiz, dict[str, QuizQuestion]]:
    """Published quiz with two top-level groups, nested group, top-level leaves."""
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-shuffle-tree",
        name="Shuffle tree quiz",
        points_possible=Decimal("8"),
    )
    quiz = services.create_quiz(course=course, assignment=assignment)
    nodes: dict[str, QuizQuestion] = {}
    nodes["top_a"] = services.create_question(
        quiz=quiz,
        title="Top A",
        points="1",
        question_type=QuizQuestion.Type.ESSAY,
    )
    nodes["group_a"] = services.create_question(quiz=quiz, title="Group A")
    nodes["child_a1"] = services.create_question(
        quiz=quiz,
        title="Child A1",
        parent_id=nodes["group_a"].id,
        points="1",
        question_type=QuizQuestion.Type.ESSAY,
    )
    nodes["child_a2"] = services.create_question(
        quiz=quiz,
        title="Child A2",
        parent_id=nodes["group_a"].id,
        points="1",
        question_type=QuizQuestion.Type.ESSAY,
    )
    nodes["subgroup_a"] = services.create_question(
        quiz=quiz,
        title="Subgroup A",
        parent_id=nodes["group_a"].id,
    )
    nodes["grandchild_a"] = services.create_question(
        quiz=quiz,
        title="Grandchild A",
        parent_id=nodes["subgroup_a"].id,
        points="1",
        question_type=QuizQuestion.Type.ESSAY,
    )
    nodes["top_b"] = services.create_question(
        quiz=quiz,
        title="Top B",
        points="1",
        question_type=QuizQuestion.Type.ESSAY,
    )
    nodes["group_b"] = services.create_question(quiz=quiz, title="Group B")
    nodes["child_b1"] = services.create_question(
        quiz=quiz,
        title="Child B1",
        parent_id=nodes["group_b"].id,
        points="1",
        question_type=QuizQuestion.Type.ESSAY,
    )
    nodes["top_c"] = services.create_question(
        quiz=quiz,
        title="Top C",
        points="1",
        question_type=QuizQuestion.Type.ESSAY,
    )
    nodes["top_d"] = services.create_question(
        quiz=quiz,
        title="Top D",
        points="1",
        question_type=QuizQuestion.Type.ESSAY,
    )
    services.update_quiz(quiz=quiz, shuffle_questions=True, shuffle_questions_set=True)
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    return quiz, nodes


def test_shuffle_questions_keeps_group_subtrees_together(course: Course, monkeypatch: Any) -> None:
    """Top-level groups/questions shuffle as units; descendants stay put."""
    quiz, nodes = _shuffle_tree_quiz(course)

    class _ReverseRandom:
        def __init__(self, seed: Any) -> None:
            self.seed = seed

        def shuffle(self, seq: list[Any]) -> None:
            seq.reverse()

    monkeypatch.setattr("apps.quizzes.attempts.random.Random", _ReverseRandom)
    doc = attempt_services.learner_questions_document(quiz, shuffle_seed="enrollment:1")
    assert [n["id"] for n in doc] == [
        nodes["top_d"].id,
        nodes["top_c"].id,
        nodes["group_b"].id,
        nodes["child_b1"].id,
        nodes["top_b"].id,
        nodes["group_a"].id,
        nodes["child_a1"].id,
        nodes["child_a2"].id,
        nodes["subgroup_a"].id,
        nodes["grandchild_a"].id,
        nodes["top_a"].id,
    ]


def test_shuffle_questions_is_stable_per_learner(course: Course, members: None) -> None:
    quiz, nodes = _shuffle_tree_quiz(course)
    first_user, _ = _learner(course, email="shuffle-one@example.com")
    second_user, _ = _learner(course, email="shuffle-two@example.com")
    first = _client(first_user)
    second = _client(second_user)

    def order(client: Client) -> list[int]:
        return [n["id"] for n in client.get(_quiz_url(course, quiz)).json()["questions"]]

    first_order = order(first)
    second_order = order(second)
    assert first_order == order(first)
    assert second_order == order(second)
    assert first_order != second_order

    # Every moved group remains one contiguous authored subtree.
    for group_key, descendant_keys in (
        ("group_a", ("child_a1", "child_a2", "subgroup_a", "grandchild_a")),
        ("group_b", ("child_b1",)),
    ):
        expected = [nodes[group_key].id, *(nodes[k].id for k in descendant_keys)]
        assert any(first_order[i : i + len(expected)] == expected for i in range(len(first_order)))


def test_shuffle_questions_observer_matches_backing_student_order(
    course: Course, members: None
) -> None:
    quiz, _nodes = _shuffle_tree_quiz(course)
    student_user, enrollment = _learner(course, email="shuffle-student@example.com")
    observer = _observer_grant(course, enrollment, email="shuffle-observer@example.com")
    student = _client(student_user)
    observer_client = _client(observer)

    student_order = [n["id"] for n in student.get(_quiz_url(course, quiz)).json()["questions"]]
    observer_order = [
        n["id"]
        for n in observer_client.get(
            f"{_quiz_url(course, quiz)}?observed_enrollment={enrollment.pk}"
        ).json()["questions"]
    ]

    assert observer_order == student_order


def test_shuffle_questions_staff_preview_uses_random_order(
    course: Course, members: None, instructor: User, monkeypatch: Any
) -> None:
    quiz, nodes = _shuffle_tree_quiz(course)

    class _Reverse:
        @staticmethod
        def shuffle(seq: list[Any]) -> None:
            seq.reverse()

    monkeypatch.setattr("apps.quizzes.attempts.random.SystemRandom", lambda: _Reverse)
    staff = _client(instructor)
    resp = staff.get(_staff_url(course, quiz, "preview/"))
    assert resp.status_code == 200
    assert [n["id"] for n in resp.json()["questions"]] == [
        nodes["top_d"].id,
        nodes["top_c"].id,
        nodes["group_b"].id,
        nodes["child_b1"].id,
        nodes["top_b"].id,
        nodes["group_a"].id,
        nodes["child_a1"].id,
        nodes["child_a2"].id,
        nodes["subgroup_a"].id,
        nodes["grandchild_a"].id,
        nodes["top_a"].id,
    ]


# --- freeze / delete guards ---------------------------------------------------


def test_file_upload_rejected_after_deadline(course: Course, members: None, quiz: Quiz) -> None:
    question = _file_question(quiz)
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    user, _e = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    quiz.due_at = timezone.now() - timedelta(minutes=1)
    quiz.save()
    resp = client.post(
        _resp_url(course, quiz, question.pk) + "file/",
        {"file": SimpleUploadedFile("ans.pdf", PDF_BYTES, "application/pdf")},
    )
    assert resp.status_code == 409


def test_delete_quiz_blocked_once_attempt_exists(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _e = _learner(course)
    _client(user).post(_quiz_url(course, quiz, "attempt/"))
    from config.exceptions import ConflictError

    with pytest.raises(ConflictError):
        services.delete_quiz(quiz=quiz)
    assert Quiz.objects.filter(pk=quiz.pk).exists()


# --- optional time limit / auto-submit ---------------------------------------


def _timed_quiz(course: Course, minutes: int = 30, due_at: datetime | None = None) -> Quiz:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id=f"ext-q-timed-{minutes}-{due_at is not None}",
        name="Timed quiz",
        points_possible=Decimal("10"),
        due_at=due_at,
    )
    quiz = services.create_quiz(course=course, assignment=assignment, time_limit_minutes=minutes)
    _publish(quiz)
    return quiz


def _age_attempt(quiz: Quiz, enrollment_id: int, *, minutes_ago: int) -> None:
    QuizAttempt.objects.filter(quiz=quiz, enrollment_id=enrollment_id).update(
        started_at=timezone.now() - timedelta(minutes=minutes_ago)
    )


def test_attempt_exposes_started_at_and_deadline(course: Course, members: None) -> None:
    quiz = _timed_quiz(course, minutes=45)
    user, _enrollment = _learner(course)
    client = _client(user)
    resp = client.post(_quiz_url(course, quiz, "attempt/"))
    attempt = resp.json()["attempt"]
    assert attempt["started_at"] is not None
    assert attempt["auto_submit_at"] is not None
    delta = datetime.fromisoformat(attempt["auto_submit_at"]) - datetime.fromisoformat(
        attempt["started_at"]
    )
    assert delta == timedelta(minutes=45)


def test_time_limit_auto_submits_on_return(course: Course, members: None) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, enrollment = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    _age_attempt(quiz, enrollment.id, minutes_ago=31)
    resp = client.get(_quiz_url(course, quiz, "attempt/"))
    attempt = resp.json()["attempt"]
    assert attempt["state"] == "submitted"
    assert attempt["writable"] is False
    assert attempt["submitted_at"] is not None


def test_time_limit_freezes_writes_after_deadline(course: Course, members: None) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, enrollment = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    question = QuizQuestion.objects.get(quiz=quiz)
    _age_attempt(quiz, enrollment.id, minutes_ago=31)
    resp = client.put(
        _resp_url(course, quiz, question.pk),
        data=json.dumps({"payload": {"text": "late"}}),
        content_type="application/json",
    )
    assert resp.status_code == 409


def test_time_limit_submit_after_deadline_lands_as_auto_submit(
    course: Course, members: None
) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, enrollment = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    _age_attempt(quiz, enrollment.id, minutes_ago=31)
    resp = client.post(_quiz_url(course, quiz, "attempt/submit/"))
    assert resp.status_code == 200
    assert resp.json()["attempt"]["state"] == "submitted"


def test_time_limit_clamps_to_due_date(course: Course, members: None) -> None:
    due = timezone.now() + timedelta(minutes=10)
    quiz = _timed_quiz(course, minutes=60, due_at=due)
    user, _enrollment = _learner(course)
    client = _client(user)
    resp = client.post(_quiz_url(course, quiz, "attempt/"))
    attempt = resp.json()["attempt"]
    assert attempt["auto_submit_at"] is not None
    deadline = datetime.fromisoformat(attempt["auto_submit_at"])
    assert deadline <= due + timedelta(seconds=1)
    # The nominal 60-minute limit is clamped to the earlier due date;
    # once the due passes the lazy expire auto-submits the attempt.
    quiz.due_at = timezone.now() - timedelta(minutes=1)
    quiz.save()
    resp = client.get(_quiz_url(course, quiz, "attempt/"))
    assert resp.json()["attempt"]["state"] == "submitted"


def test_untimed_quiz_has_no_deadline_and_no_auto_submit(
    course: Course, members: None, quiz: Quiz
) -> None:
    _publish(quiz)
    user, enrollment = _learner(course)
    client = _client(user)
    resp = client.post(_quiz_url(course, quiz, "attempt/"))
    attempt = resp.json()["attempt"]
    assert attempt["auto_submit_at"] is None
    assert attempt["started_at"] is not None
    # Way past any plausible limit the untimed attempt stays open.
    _age_attempt(quiz, enrollment.id, minutes_ago=60 * 24 * 30)
    resp = client.get(_quiz_url(course, quiz, "attempt/"))
    assert resp.json()["attempt"]["state"] == "in_progress"


def test_sweep_submits_only_expired_timed_attempts(course: Course, members: None) -> None:
    from apps.quizzes.tasks import submit_expired_attempts

    timed = _timed_quiz(course, minutes=30)
    untimed_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q-untimed-sweep",
        name="Untimed quiz",
        points_possible=Decimal("10"),
    )
    untimed = services.create_quiz(course=course, assignment=untimed_assignment)
    _publish(untimed)
    user1, enrollment1 = _learner(course, "sweep1@example.com")
    user2, enrollment2 = _learner(course, "sweep2@example.com")
    client1 = _client(user1)
    client2 = _client(user2)
    client1.post(_quiz_url(course, timed, "attempt/"))
    client2.post(_quiz_url(course, untimed, "attempt/"))
    # Neither attempt is read through the API, so only the sweep can close them.
    _age_attempt(timed, enrollment1.id, minutes_ago=31)
    _age_attempt(untimed, enrollment2.id, minutes_ago=60 * 24 * 30)
    result = submit_expired_attempts()
    assert result == {"submitted": 1}
    timed_attempt = QuizAttempt.objects.get(quiz=timed, enrollment=enrollment1)
    untimed_attempt = QuizAttempt.objects.get(quiz=untimed, enrollment=enrollment2)
    assert timed_attempt.state == QuizAttempt.State.SUBMITTED
    assert untimed_attempt.state == QuizAttempt.State.IN_PROGRESS
    # Idempotent: a second sweep submits nothing.
    assert submit_expired_attempts() == {"submitted": 0}


def test_release_sweeps_already_expired_timed_attempt(
    course: Course, members: None, instructor: User
) -> None:
    """Release finalizes work whose deadline had already elapsed instead
    of leaving it for a later periodic sweep."""
    quiz = _timed_quiz(course, minutes=30)
    user, enrollment = _learner(course)
    _client(user).post(_quiz_url(course, quiz, "attempt/"))
    _age_attempt(quiz, enrollment.id, minutes_ago=31)

    grading.release_quiz(quiz=quiz, actor=instructor)

    attempt = QuizAttempt.objects.get(quiz=quiz, enrollment=enrollment)
    assert attempt.state == QuizAttempt.State.SUBMITTED
    from apps.quizzes.tasks import submit_expired_attempts

    assert submit_expired_attempts() == {"submitted": 0}


def test_post_release_deadline_sweep_finalizes_frozen_timed_attempt(
    course: Course, members: None, instructor: User
) -> None:
    """An unexpired attempt stays frozen at release; its later system
    deadline close finalizes the pre-release snapshot without accepting
    new learner writes."""
    quiz = _timed_quiz(course, minutes=30)
    user, enrollment = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))

    grading.release_quiz(quiz=quiz, actor=instructor)
    attempt = QuizAttempt.objects.get(quiz=quiz, enrollment=enrollment)
    assert attempt.state == QuizAttempt.State.IN_PROGRESS

    question = QuizQuestion.objects.get(quiz=quiz, question_type=QuizQuestion.Type.SHORT_ANSWER)
    resp = client.put(
        _resp_url(course, quiz, question.pk),
        {"payload": {"text": "post-release edit"}},
        content_type="application/json",
    )
    assert resp.status_code == 409

    _age_attempt(quiz, enrollment.id, minutes_ago=31)
    from apps.quizzes.tasks import submit_expired_attempts

    assert submit_expired_attempts() == {"submitted": 1}
    attempt.refresh_from_db()
    assert attempt.state == QuizAttempt.State.SUBMITTED
    assert not QuizResponse.objects.filter(attempt=attempt, question=question).exists()


def test_learner_detail_exposes_time_limit(course: Course, members: None) -> None:
    quiz = _timed_quiz(course, minutes=20)
    user, _e = _learner(course)
    resp = _client(user).get(_quiz_url(course, quiz))
    assert resp.status_code == 200
    assert resp.json()["time_limit_minutes"] == 20


def test_attempt_cannot_start_after_due_timed(course: Course, members: None) -> None:
    """A timed quiz started after the due date must not auto-submit zeros."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    client = _client(user)
    quiz.due_at = timezone.now() - timedelta(minutes=1)
    quiz.save()
    resp = client.post(_quiz_url(course, quiz, "attempt/"))
    assert resp.status_code == 409
    assert not QuizAttempt.objects.filter(quiz=quiz).exists()


def test_attempt_cannot_start_after_due_untimed(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _enrollment = _learner(course)
    client = _client(user)
    quiz.due_at = timezone.now() - timedelta(minutes=1)
    quiz.save()
    resp = client.post(_quiz_url(course, quiz, "attempt/"))
    assert resp.status_code == 409
    assert not QuizAttempt.objects.filter(quiz=quiz).exists()


def test_existing_attempt_still_returned_after_due(course: Course, members: None) -> None:
    """Post-start calls keep returning the attempt so it can expire."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    client = _client(user)
    first = client.post(_quiz_url(course, quiz, "attempt/"))
    assert first.status_code == 200
    quiz.due_at = timezone.now() - timedelta(minutes=1)
    quiz.save()
    resp = client.post(_quiz_url(course, quiz, "attempt/"))
    assert resp.status_code == 200
    # The clamped deadline already passed, so the attempt auto-submits.
    assert resp.json()["attempt"]["state"] == "submitted"


def test_time_limit_falls_back_to_created_at(course: Course, members: None) -> None:
    """Attempts predating ``started_at`` still get a deadline."""
    quiz = _timed_quiz(course, minutes=30)
    user, enrollment = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    QuizAttempt.objects.filter(quiz=quiz, enrollment=enrollment).update(
        started_at=None, created_at=timezone.now() - timedelta(minutes=31)
    )
    resp = client.get(_quiz_url(course, quiz, "attempt/"))
    assert resp.json()["attempt"]["state"] == "submitted"


def test_auto_submit_revalidates_deadline_under_lock(course: Course, members: None) -> None:
    """A limit change between precheck and lock must not submit early."""
    quiz = _timed_quiz(course, minutes=30)
    user, enrollment = _learner(course)
    _client(user).post(_quiz_url(course, quiz, "attempt/"))
    _age_attempt(quiz, enrollment.id, minutes_ago=31)
    # Staff extends the limit before the sweep reaches the attempt.
    services.update_quiz(quiz=quiz, time_limit_minutes=600, time_limit_minutes_set=True)
    attempt = QuizAttempt.objects.get(quiz=quiz, enrollment=enrollment)
    result, closed = attempt_services.auto_submit_attempt(quiz=quiz, attempt=attempt)
    assert closed is False
    assert result.state == QuizAttempt.State.IN_PROGRESS
    # The sweep agrees: nothing is submitted while the deadline is future.
    from apps.quizzes.tasks import submit_expired_attempts

    assert submit_expired_attempts() == {"submitted": 0}
    attempt.refresh_from_db()
    assert attempt.state == QuizAttempt.State.IN_PROGRESS


# --- per-attempt extra time (ADR 0113) ---------------------------------------


def _extra_time_url(course: Course, quiz: Quiz, attempt_id: int) -> str:
    return _staff_url(course, quiz, f"attempts/{attempt_id}/extra-time/")


def _start_attempt(client: Client, course: Course, quiz: Quiz) -> dict[str, Any]:
    resp = client.post(_quiz_url(course, quiz, "attempt/"))
    assert resp.status_code == 200
    return cast(dict[str, Any], resp.json()["attempt"])


def test_extra_time_extends_in_progress_deadline(
    course: Course, members: None, instructor: User
) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    before = datetime.fromisoformat(attempt["auto_submit_at"])

    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 15},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["extra_time_minutes"] == 15
    after = datetime.fromisoformat(body["auto_submit_at"])
    assert after - before == timedelta(minutes=15)

    # Grants accumulate.
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    assert resp.json()["extra_time_minutes"] == 25
    assert datetime.fromisoformat(resp.json()["auto_submit_at"]) - before == timedelta(minutes=25)


def test_extra_time_can_exceed_due_date(course: Course, members: None, instructor: User) -> None:
    """The granted extension may run past the effective due date."""
    due = timezone.now() + timedelta(minutes=20)
    quiz = _timed_quiz(course, minutes=60, due_at=due)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    question = QuizQuestion.objects.get(quiz=quiz)

    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 120},
        content_type="application/json",
    )
    # Move the due date into the past; the extension still covers it.
    quiz.due_at = timezone.now() - timedelta(minutes=1)
    quiz.save()

    resp = learner.get(_quiz_url(course, quiz, "attempt/"))
    doc = resp.json()["attempt"]
    assert doc["state"] == "in_progress"
    assert doc["writable"] is True
    resp = learner.put(
        _resp_url(course, quiz, question.pk),
        data=json.dumps({"payload": {"text": "late but allowed"}}),
        content_type="application/json",
    )
    assert resp.status_code == 200


def test_extra_time_reopens_submitted_attempt(
    course: Course, members: None, instructor: User
) -> None:
    """A submitted attempt re-opens with extension minutes only."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    question = QuizQuestion.objects.get(quiz=quiz)
    learner.put(
        _resp_url(course, quiz, question.pk),
        data=json.dumps({"payload": {"text": "kept"}}),
        content_type="application/json",
    )
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))

    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 20},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "in_progress"
    # The original submission time is preserved through the reopen.
    assert body["submitted_at"] is not None
    assert body["extra_time_minutes"] == 20
    # No deadline yet: the extension clock starts when the learner
    # opens the attempt again, not at grant time.
    assert body["auto_submit_at"] is None

    # The learner opens the attempt — the clock starts now, extension
    # minutes only (~20, not 30 + 20).
    resp = learner.get(_quiz_url(course, quiz, "attempt/"))
    doc = resp.json()["attempt"]
    assert doc["state"] == "in_progress"
    assert doc["writable"] is True
    deadline = datetime.fromisoformat(doc["auto_submit_at"])
    assert deadline - timezone.now() < timedelta(minutes=21)
    assert doc["responses"][str(question.pk)]["payload"]["text"] == "kept"
    resp = learner.put(
        _resp_url(course, quiz, question.pk),
        data=json.dumps({"payload": {"text": "revised"}}),
        content_type="application/json",
    )
    assert resp.status_code == 200
    resp = learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    assert resp.json()["attempt"]["state"] == "submitted"


def test_extra_time_grant_after_resubmit_reopens_again(
    course: Course, members: None, instructor: User
) -> None:
    """A second grant after the learner resubmits re-opens once more.

    Each grant re-stamps ``reopened_at`` and the window is the total
    accumulated extension counted from the latest reopen — the ADR 0113
    accepted tradeoff that can be generous to the learner.
    """
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 5},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "in_progress"
    assert body["extra_time_minutes"] == 15
    # Clock starts on the learner's next open, not at the grant.
    assert body["auto_submit_at"] is None
    resp = learner.get(_quiz_url(course, quiz, "attempt/"))
    deadline = datetime.fromisoformat(resp.json()["attempt"]["auto_submit_at"])
    # Reopened window = total extension (15 min) from the resume instant.
    assert deadline - timezone.now() < timedelta(minutes=16)
    assert deadline - timezone.now() > timedelta(minutes=14)


def test_extra_time_reopened_attempt_auto_submits_after_extension(
    course: Course, members: None, instructor: User
) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 15},
        content_type="application/json",
    )
    QuizAttempt.objects.filter(pk=attempt["id"]).update(
        resumed_at=timezone.now() - timedelta(minutes=16)
    )
    resp = learner.get(_quiz_url(course, quiz, "attempt/"))
    assert resp.json()["attempt"]["state"] == "submitted"


def test_extra_time_reopened_attempt_stays_open_until_resumed(
    course: Course, members: None, instructor: User
) -> None:
    """A reopened attempt the learner never opens has no deadline."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 15},
        content_type="application/json",
    )
    # Even long after the grant, the attempt has no auto-submit deadline
    # and the sweep leaves it alone.
    QuizAttempt.objects.filter(pk=attempt["id"]).update(
        reopened_at=timezone.now() - timedelta(hours=2)
    )
    original_submitted_at = QuizAttempt.objects.get(pk=attempt["id"]).submitted_at
    assert original_submitted_at is not None
    from apps.quizzes.tasks import submit_expired_attempts

    submit_expired_attempts()
    row = QuizAttempt.objects.get(pk=attempt["id"])
    assert row.state == QuizAttempt.State.IN_PROGRESS
    assert attempt_services.attempt_deadline(quiz, row) is None

    # Grade release is the backstop that closes it; the learner never
    # resumed, so the original submission instant is preserved.
    grading.release_quiz(quiz=quiz, actor=instructor)
    row.refresh_from_db()
    assert row.state == QuizAttempt.State.SUBMITTED
    assert row.submitted_at == original_submitted_at


def test_late_submission_accepted_until_cutoff(course: Course, members: None, quiz: Quiz) -> None:
    """An in-progress untimed attempt may submit past due while the
    late window is open (ADR 0117)."""
    _publish(quiz)
    user, _enrollment = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    quiz.due_at = timezone.now() - timedelta(hours=1)
    quiz.allow_late_submissions = True
    quiz.late_cutoff_at = timezone.now() + timedelta(hours=1)
    quiz.save()
    resp = client.post(_quiz_url(course, quiz, "attempt/submit/"))
    assert resp.status_code == 200


def test_late_submission_rejected_after_cutoff(course: Course, members: None, quiz: Quiz) -> None:
    _publish(quiz)
    user, _enrollment = _learner(course)
    client = _client(user)
    client.post(_quiz_url(course, quiz, "attempt/"))
    quiz.due_at = timezone.now() - timedelta(hours=2)
    quiz.allow_late_submissions = True
    quiz.late_cutoff_at = timezone.now() - timedelta(hours=1)
    quiz.save()
    resp = client.post(_quiz_url(course, quiz, "attempt/submit/"))
    assert resp.status_code == 409


def test_reopened_attempt_deadline_clamps_to_late_cutoff(
    course: Course, members: None, instructor: User
) -> None:
    """Extra time on a reopened attempt cannot outlive the acceptance
    deadline (ADR 0117)."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 120},
        content_type="application/json",
    )
    cutoff = timezone.now() + timedelta(minutes=30)
    quiz.due_at = timezone.now() - timedelta(hours=1)
    quiz.allow_late_submissions = True
    quiz.late_cutoff_at = cutoff
    quiz.save()
    QuizAttempt.objects.filter(pk=attempt["id"]).update(resumed_at=timezone.now())
    row = QuizAttempt.objects.get(pk=attempt["id"])
    deadline = attempt_services.attempt_deadline(quiz, row)
    assert deadline is not None
    assert abs((deadline - cutoff).total_seconds()) < 1


def test_reopened_attempt_auto_submits_at_late_cutoff(
    course: Course, members: None, instructor: User
) -> None:
    """A reopened attempt resumed after the acceptance deadline closes
    immediately rather than accepting more work (ADR 0117)."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 120},
        content_type="application/json",
    )
    quiz.due_at = timezone.now() - timedelta(hours=2)
    quiz.allow_late_submissions = True
    quiz.late_cutoff_at = timezone.now() - timedelta(hours=1)
    quiz.save()
    QuizAttempt.objects.filter(pk=attempt["id"]).update(resumed_at=timezone.now())
    resp = learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    assert resp.status_code == 200
    assert resp.json()["attempt"]["state"] == "submitted"


def test_extra_time_revoke_partial(course: Course, members: None, instructor: User) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    attempt = _start_attempt(learner, course, quiz)
    staff = _client(instructor)
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 20},
        content_type="application/json",
    )
    deadline_20 = attempt_services.attempt_deadline(quiz, QuizAttempt.objects.get(pk=attempt["id"]))
    assert deadline_20 is not None
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": -5},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["extra_time_minutes"] == 15
    deadline_15 = attempt_services.attempt_deadline(quiz, QuizAttempt.objects.get(pk=attempt["id"]))
    assert deadline_15 is not None
    assert deadline_20 - deadline_15 == timedelta(minutes=5)


def test_extra_time_revoke_to_zero_recloses(
    course: Course, members: None, instructor: User
) -> None:
    """Revoking the full grant on a re-opened attempt re-closes it."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    original_submitted_at = QuizAttempt.objects.get(pk=attempt["id"]).submitted_at
    assert original_submitted_at is not None

    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": -10},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "submitted"
    assert body["extra_time_minutes"] == 0
    # The original submission instant is preserved, not the revoke time.
    assert body["submitted_at"] is not None
    assert datetime.fromisoformat(body["submitted_at"]) == original_submitted_at


def test_extra_time_revoke_beyond_grant_rejected(
    course: Course, members: None, instructor: User
) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    attempt = _start_attempt(_client(user), course, quiz)
    staff = _client(instructor)
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": -11},
        content_type="application/json",
    )
    assert resp.status_code == 400
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 0},
        content_type="application/json",
    )
    assert resp.status_code == 400


def test_extra_time_rejected_for_untimed_quiz(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    _publish(quiz)
    user, _enrollment = _learner(course)
    attempt = _start_attempt(_client(user), course, quiz)
    resp = _client(instructor).post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 15},
        content_type="application/json",
    )
    assert resp.status_code == 409


def test_extra_time_validates_minutes(course: Course, members: None, instructor: User) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    attempt = _start_attempt(_client(user), course, quiz)
    staff = _client(instructor)
    for bad in (
        0,
        "abc",
        1.5,
        attempt_services.MAX_EXTRA_TIME_MINUTES + 1,
        -attempt_services.MAX_EXTRA_TIME_MINUTES - 1,
    ):
        resp = staff.post(
            _extra_time_url(course, quiz, attempt["id"]),
            {"minutes": bad},
            content_type="application/json",
        )
        assert resp.status_code == 400, bad


def test_extra_time_requires_staff(course: Course, members: None) -> None:
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    attempt = _start_attempt(_client(user), course, quiz)
    resp = _client(user).post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 15},
        content_type="application/json",
    )
    assert resp.status_code == 404


def test_extra_time_grant_by_ta(course: Course, members: None) -> None:
    quiz = _timed_quiz(course, minutes=30)
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    user, _enrollment = _learner(course)
    attempt = _start_attempt(_client(user), course, quiz)
    resp = _client(ta).post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 15},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["extra_time_minutes"] == 15


def test_extra_time_revoke_on_submitted_attempt_does_not_reopen(
    course: Course, members: None, instructor: User
) -> None:
    """Negative adjustments never re-open a submitted attempt."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))

    # Partial revoke: stays submitted, stored total drops.
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": -4},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "submitted"
    assert body["extra_time_minutes"] == 6

    # Revoking the rest also leaves it submitted — only a positive
    # adjustment may re-open.
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": -6},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "submitted"
    assert body["extra_time_minutes"] == 0


def test_extra_time_adjustment_rejected_after_release(
    course: Course, members: None, instructor: User
) -> None:
    """Grants/revokes are frozen once grades are released — a reopened
    attempt would otherwise have no deadline and no close path."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    grading.release_quiz(quiz=quiz, actor=instructor)

    for minutes in (5, -5):
        resp = staff.post(
            _extra_time_url(course, quiz, attempt["id"]),
            {"minutes": minutes},
            content_type="application/json",
        )
        assert resp.status_code == 409, minutes
    assert QuizAttempt.objects.get(pk=attempt["id"]).extra_time_minutes == 10


def test_extra_time_grant_on_reopened_attempt_extends_window(
    course: Course, members: None, instructor: User
) -> None:
    """A further grant while the reopened window runs extends it from
    the same resume instant — it does not re-base the clock."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    learner.post(_quiz_url(course, quiz, "attempt/submit/"))
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 5},
        content_type="application/json",
    )
    # Learner resumes; window = 15 min from now.
    learner.get(_quiz_url(course, quiz, "attempt/"))
    row = QuizAttempt.objects.get(pk=attempt["id"])
    resumed_at = row.resumed_at
    assert resumed_at is not None

    # Mid-window grant of 10 more: deadline = resumed_at + 25 min.
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["extra_time_minutes"] == 25
    deadline = attempt_services.attempt_deadline(quiz, QuizAttempt.objects.get(pk=attempt["id"]))
    assert deadline is not None
    assert deadline - resumed_at == timedelta(minutes=25)


def test_extra_time_revoke_allowed_after_time_limit_cleared(
    course: Course, members: None, instructor: User
) -> None:
    """Clearing the quiz's time limit must not strand a stale grant —
    revokes stay allowed so staff can still zero it out."""
    quiz = _timed_quiz(course, minutes=30)
    user, _enrollment = _learner(course)
    learner = _client(user)
    staff = _client(instructor)
    attempt = _start_attempt(learner, course, quiz)
    staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 10},
        content_type="application/json",
    )
    quiz.time_limit_minutes = None
    quiz.save(update_fields=["time_limit_minutes", "updated_at"])

    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": -10},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["extra_time_minutes"] == 0
    # Positive grants remain rejected on an untimed quiz.
    resp = staff.post(
        _extra_time_url(course, quiz, attempt["id"]),
        {"minutes": 5},
        content_type="application/json",
    )
    assert resp.status_code == 409


# --- observer delegated access (ADR 0137) ---------------------------------


def _observer_grant(
    course: Course, enrollment: Enrollment, email: str = "observer@example.com"
) -> User:
    from apps.courses.models import CourseObserverGrant, CourseObserverTarget

    user = User.objects.create_user(email=email, password="pw")
    grant = CourseObserverGrant.objects.create(
        course=course,
        user=user,
        source=CourseObserverGrant.Source.MANUAL,
    )
    CourseObserverTarget.objects.create(grant=grant, enrollment=enrollment)
    return user


def test_observer_attempt_read_never_resumes_or_expires_student_attempt(
    course: Course, members: None, quiz: Quiz
) -> None:
    _publish(quiz)
    _learner_user, enrollment = _learner(course)
    attempt = attempt_services.get_or_create_attempt(quiz=quiz, enrollment_id=enrollment.id)[0]
    now = timezone.now()
    QuizAttempt.objects.filter(pk=attempt.pk).update(reopened_at=now, resumed_at=None)
    observer = _observer_grant(course, enrollment)
    client = _client(observer)

    resp = client.get(f"{_quiz_url(course, quiz, 'attempt/')}?observed_enrollment={enrollment.pk}")

    assert resp.status_code == 200
    assert resp.json()["attempt"]["writable"] is False
    attempt.refresh_from_db()
    assert attempt.resumed_at is None
    assert attempt.state == QuizAttempt.State.IN_PROGRESS

    # The same read by the student remains the extension-clock contact.
    student_client = _client(_learner_user)
    assert student_client.get(_quiz_url(course, quiz, "attempt/")).status_code == 200
    attempt.refresh_from_db()
    assert attempt.resumed_at is not None


def test_observer_quiz_mutations_are_rejected_before_domain_effects(
    course: Course, members: None, quiz: Quiz
) -> None:
    _publish(quiz)
    _learner_user, enrollment = _learner(course)
    observer = _observer_grant(course, enrollment)
    client = _client(observer)
    suffix = f"?observed_enrollment={enrollment.pk}"

    question = quiz.questions.first()
    assert question is not None
    responses = [
        client.post(f"{_quiz_url(course, quiz, 'attempt/')}{suffix}"),
        client.post(f"{_quiz_url(course, quiz, 'attempt/submit/')}{suffix}"),
        client.put(
            f"{_resp_url(course, quiz, question.pk)}{suffix}",
            data=json.dumps({"payload": {"text": "water"}}),
            content_type="application/json",
        ),
        client.delete(f"{_resp_url(course, quiz, question.pk)}file/{suffix}"),
        client.post(
            f"{_quiz_url(course, quiz, 'regrade-requests/')}{suffix}",
            data=json.dumps({"question_id": question.pk, "reason": "review"}),
            content_type="application/json",
        ),
    ]

    assert [response.status_code for response in responses] == [403] * len(responses)
    assert not QuizAttempt.objects.filter(quiz=quiz, enrollment=enrollment).exists()
    assert not QuizResponse.objects.exists()


def test_observer_attempt_payload_exposes_backing_student_writability(
    course: Course, members: None, quiz: Quiz
) -> None:
    """ADR 0137: observer reads stay read-only (``writable`` false) while
    ``student_writable`` mirrors the backing student's true attempt state,
    so observer UIs do not guess at lock reasons."""
    quiz.time_limit_minutes = 5
    quiz.save(update_fields=["time_limit_minutes"])
    _publish(quiz)
    learner_user, enrollment = _learner(course)
    attempt = attempt_services.get_or_create_attempt(quiz=quiz, enrollment_id=enrollment.id)[0]
    QuizAttempt.objects.filter(pk=attempt.pk).update(started_at=timezone.now())
    observer = _observer_grant(course, enrollment)

    resp = _client(observer).get(
        f"{_quiz_url(course, quiz, 'attempt/')}?observed_enrollment={enrollment.pk}"
    )

    assert resp.status_code == 200
    body = resp.json()["attempt"]
    assert body["writable"] is False
    assert body["student_writable"] is True

    # The student's own payload reports the same truth through both fields.
    own = _client(learner_user).get(_quiz_url(course, quiz, "attempt/")).json()["attempt"]
    assert own["writable"] is True
    assert own["student_writable"] is True
