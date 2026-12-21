"""P29-01 quiz Canvas export + responses CSV tests.

Covers: course-policy export authorization against a released quiz, per-enrollment
snapshot accounting (no silent zero for missing work), submitted-but-
incomplete blocking, per-write rechecks (revision/destination/membership/
target), the SENT→UNCERTAIN→reconcile outcome taxonomy, definite-failure
retry, and the staff responses CSV.
"""

import csv
import io
import json
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.accounts.testutils import approved_learner_link
from apps.courses.models import Course, CourseMember
from apps.jobs.models import Job, JobItem
from apps.jobs.tasks import _run_job_body
from apps.lms.adapter import LMSAmbiguousError, ProviderPage, ProviderSubmission
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.quizzes import export as export_mod
from apps.quizzes import grading, services
from apps.quizzes.models import Quiz, QuizAttempt, QuizExportItem, QuizQuestion

BASE = "/api/v1/courses/{course}/quizzes"
LEARNER = "/api/v1/learner/courses/{course}/quizzes"


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def lms_connection(db: None, course: Course) -> LmsConnection:
    conn = LmsConnection.objects.create(
        owner=User.objects.create_user(email="conn-owner@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://course.fake.invalid",
    )
    course.lms_connection = conn
    course.external_course_id = "course-1"
    course.save()
    return conn


@pytest.fixture
def quiz(course: Course) -> Quiz:
    assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q1",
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
def learner(db: None, course: Course) -> tuple[User, Enrollment]:
    connection_obj = LmsConnection.objects.create(
        owner=User.objects.create_user(email="learner-conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://learner.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection_obj, provider_user_id="s1", name="Learner One"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email="learner@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Learner One")
    return user, enrollment


@pytest.fixture
def learner2(db: None, course: Course) -> tuple[User, Enrollment]:
    connection_obj = LmsConnection.objects.create(
        owner=User.objects.create_user(email="learner2-conn@example.com", password="pw"),
        provider=LmsConnection.Provider.FAKE,
        base_url="https://learner2.fake.invalid",
    )
    student = Student.objects.create(
        connection=connection_obj, provider_user_id="s2", name="Learner Two"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email="learner2@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Learner Two")
    return user, enrollment


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _published_quiz(quiz: Quiz, questions: list[dict[str, Any]]) -> list[QuizQuestion]:
    nodes = [services.create_question(quiz=quiz, **spec) for spec in questions]
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    return nodes


def _auto_leaf(quiz: Quiz, **overrides: Any) -> QuizQuestion:
    spec: dict[str, Any] = {
        "title": "SA",
        "points": "10",
        "question_type": "short_answer",
        "expected": {"accepted": ["yes"], "lowercase": True},
    }
    spec.update(overrides)
    return services.create_question(quiz=quiz, **spec)


def _submitted_attempt(
    course: Course, quiz: Quiz, learner: tuple[User, Enrollment], answer: str = "yes"
) -> QuizAttempt:
    """Start, answer the auto-graded leaf correctly, and submit."""
    user, _enrollment = learner
    client = _client(user)
    leaf = quiz.questions.get(question_type="short_answer")
    resp = client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    assert resp.status_code == 200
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


def _released_quiz(quiz: Quiz, instructor: User, learners: list[tuple[User, Enrollment]]) -> Quiz:
    """Publish one auto leaf, submit+grade every learner, release."""
    _published_quiz(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["yes"], "lowercase": True},
            }
        ],
    )
    for learner in learners:
        _submitted_attempt(quiz.course, quiz, learner)
    grading.release_quiz(quiz=quiz, actor=instructor)
    quiz.refresh_from_db()
    return quiz


class _Recorder:
    """Recording LMS adapter stub (same shape as projects export tests)."""

    provider = "fake"

    def __init__(
        self,
        behavior: Any = None,
        remote: dict[str, Decimal | None] | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reads: list[tuple[str, str]] = []
        self.behavior = behavior
        self.remote = remote or {}

    def update_grade(
        self,
        course_id: str,
        assignment_id: str,
        user_id: str,
        grade: Decimal,
        comment: str | None = None,
    ) -> None:
        self.calls.append(
            {
                "course_id": course_id,
                "assignment_id": assignment_id,
                "user_id": user_id,
                "grade": grade,
                "comment": comment,
            }
        )
        if self.behavior is not None:
            self.behavior(user_id)

    def list_submissions(
        self,
        course_id: str,
        assignment_id: str,
        page: int = 1,
        per_page: int = 50,
    ) -> ProviderPage[ProviderSubmission]:
        self.reads.append((course_id, assignment_id))
        items = [
            ProviderSubmission(
                provider_submission_id=f"remote-{user_id}",
                course_id=course_id,
                assignment_id=assignment_id,
                user_id=user_id,
                attempt=1,
                workflow_state="graded",
                submitted_at=None,
                score=score,
            )
            for user_id, score in self.remote.items()
        ]
        return ProviderPage(items=items, next_page=None)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    return rec


def _exports_url(course: Course, quiz: Quiz) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/exports/"


# --- eligibility + permissions ---------------------------------------------


def test_export_requires_release(
    course: Course, quiz: Quiz, instructor: User, members: None, learner: Any
) -> None:
    from config.exceptions import ConflictError

    _published_quiz(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["yes"], "lowercase": True},
            }
        ],
    )
    _submitted_attempt(course, quiz, learner)
    with pytest.raises(ConflictError, match="Release"):
        export_mod.start_export(quiz=quiz, actor=instructor)


def test_restricted_export_denies_ta_and_learners(
    client: Client,
    course: Course,
    quiz: Quiz,
    instructor: User,
    ta: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
) -> None:
    _released_quiz(quiz, instructor, [learner])
    url = _exports_url(course, quiz)
    course.grade_export_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["grade_export_policy"])

    client.force_login(ta)
    assert client.get(url).status_code == 200
    assert client.post(url).status_code == 403

    # Approved learner holds no CourseMember row → 404 like an outsider.
    learner_user, _e = learner
    client.force_login(learner_user)
    assert client.get(url).status_code == 404
    assert client.post(url).status_code == 404


def test_export_blocked_by_incomplete_grading(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
) -> None:
    """A submitted attempt with an ungraded leaf blocks the whole export."""
    _published_quiz(
        quiz,
        [
            {
                "title": "SA",
                "points": "6",
                "question_type": "short_answer",
                "expected": {"accepted": ["yes"], "lowercase": True},
            },
            {"title": "Essay", "points": "4", "question_type": "essay"},
        ],
    )
    user, _e = learner
    client = _client(user)
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    sa = quiz.questions.get(question_type="short_answer")
    client.put(
        f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/responses/{sa.pk}/",
        data=json.dumps({"payload": {"text": "yes"}}),
        content_type="application/json",
    )
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/submit/")
    grading.release_quiz(quiz=quiz, actor=instructor)

    from config.exceptions import ConflictError

    with pytest.raises(ConflictError, match="ungraded"):
        export_mod.start_export(quiz=quiz, actor=instructor)


# --- batch lifecycle ---------------------------------------------------------


def test_export_writes_approved_totals_once(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    learner2: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    _released_quiz(quiz, instructor, [learner, learner2])
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.items.count() == 2
    job = batch.job
    assert job is not None
    assert _run_job_body(job.pk) is True

    item = batch.items.get(enrollment__student__provider_user_id="s1")
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.ACCEPTED
    assert item.intended_total == Decimal("10.00")
    assert len(recorder.calls) == 2
    call = recorder.calls[0]
    assert call["course_id"] == "course-1"
    assert call["assignment_id"] == "ext-q1"
    assert call["comment"] is None  # total-only passback
    assert {c["user_id"] for c in recorder.calls} == {"s1", "s2"}
    assert all(c["grade"] == Decimal("10.00") for c in recorder.calls)


def test_ta_delegated_export_job_is_processed_by_worker(
    course: Course,
    quiz: Quiz,
    instructor: User,
    ta: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    """ADR 0136: under the default all-staff grade-export policy a fresh
    TA-requested export job must be processed by the worker, not revoked
    by the requester-authorization check (no instructor-owned job is
    involved)."""
    _released_quiz(quiz, instructor, [learner])
    batch = export_mod.start_export(quiz=quiz, actor=ta)
    assert batch.job is not None

    assert _run_job_body(batch.job.pk) is True

    batch.job.refresh_from_db()
    assert batch.job.status == Job.Status.SUCCEEDED
    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.ACCEPTED
    assert len(recorder.calls) == 1


def test_manual_roster_export_item_is_not_sent_to_lms(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    """A complete manual learner still appears as an audited export item,
    but the per-write recheck terminates it before any provider write."""
    student = Student.objects.create(
        connection=None,
        provider_user_id="manual-quiz-learner",
        name="Manual Learner",
        login_id="manual-quiz@example.com",
        manually_added=True,
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    user = User.objects.create_user(email="manual-quiz@example.com", password="pw")
    approved_learner_link(user=user, enrollment=enrollment, name="Manual Learner")
    _released_quiz(quiz, instructor, [(user, enrollment)])

    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.items.count() == 1
    assert batch.job is not None
    assert _run_job_body(batch.job.pk) is True

    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.NOT_SENT
    assert "roster_row_not_lms_exportable" in item.error
    assert recorder.calls == []


def test_export_skips_non_submitters_never_zeroes(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    learner2: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    """Roster accounting: a learner who never attempted gets no item and
    no remote write — missing work is never silently zeroed."""
    _released_quiz(quiz, instructor, [learner])
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    assert batch.items.count() == 1
    rows = {r["enrollment_id"]: r for r in batch.snapshot["students"]}
    assert len(rows) == 2
    dispositions = {r["disposition"] for r in rows.values()}
    assert dispositions == {"exported", "no_attempt"}
    _run_job_body(batch.job.pk)
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["user_id"] == "s1"


def test_export_detail_and_csv_use_display_name_after_anonymous_toggle(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    learner2: Any,
    lms_connection: LmsConnection,
) -> None:
    _released_quiz(quiz, instructor, [learner, learner2])
    Enrollment.objects.filter(pk=learner[1].pk).update(anon_id="ZZZZ ZZZZ")
    Enrollment.objects.filter(pk=learner2[1].pk).update(anon_id="AAAA AAAA")

    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])

    detail = export_mod.export_batch_detail(quiz=quiz, batch_id=batch.pk)
    assert detail is not None
    assert [i["student_name"] for i in detail["items"]] == ["AAAA AAAA", "ZZZZ ZZZZ"]
    detail_json = json.dumps(detail, default=str)
    assert "Learner One" not in detail_json
    assert "Learner Two" not in detail_json

    csv_text = export_mod.attempts_csv(quiz=quiz)
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert [r[0] for r in rows[1:]] == ["AAAA AAAA", "ZZZZ ZZZZ"]
    assert "Learner One" not in csv_text
    assert "Learner Two" not in csv_text


def test_export_item_recheck_blocks_write_after_grade_change(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    _released_quiz(quiz, instructor, [learner])
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    item = batch.items.get()
    assert item.attempt is not None
    # A manual grade edit lands between batch creation and the write.
    attempt = item.attempt
    leaf = quiz.questions.get(question_type="short_answer")
    grade = attempt.grades.get(question=leaf)
    grading.set_manual_grade(
        quiz=quiz,
        attempt=attempt,
        question=leaf,
        points=Decimal("7.00"),
        points_provided=True,
        comment="",
        excluded=False,
        expected_revision=grade.revision,
        actor=instructor,
    )
    export_mod.export_quiz_item(JobItem.objects.get(job=batch.job, key=str(item.pk)), batch.job)
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.NOT_SENT
    assert "revision_changed" in item.error
    assert recorder.calls == []


def test_export_item_recheck_blocks_after_membership_loss(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    _released_quiz(quiz, instructor, [learner])
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    _learner_user, enrollment = learner
    enrollment.state = Enrollment.State.INACTIVE
    enrollment.save()
    _run_job_body(batch.job.pk)
    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.NOT_SENT
    assert "membership_changed" in item.error
    assert recorder.calls == []


def test_export_sent_redelivery_marks_uncertain(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    """Worker loss after SENT: redelivery must not rewrite — it marks the
    item UNCERTAIN for read-back reconciliation."""
    _released_quiz(quiz, instructor, [learner])
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    item = batch.items.get()
    QuizExportItem.objects.filter(pk=item.pk).update(status=QuizExportItem.Status.SENT)
    job_item = JobItem.objects.get(job=batch.job, key=str(item.pk))
    export_mod.export_quiz_item(job_item, batch.job)
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.UNCERTAIN
    assert recorder.calls == []


def test_export_uncertain_item_reconciles_via_readback(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _released_quiz(quiz, instructor, [learner])
    rec = _Recorder(
        behavior=lambda uid: (_ for _ in ()).throw(LMSAmbiguousError("timeout after send")),
        remote={"s1": Decimal("10.00")},
    )
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    assert _run_job_body(batch.job.pk) is True
    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.UNCERTAIN
    assert len(rec.calls) == 1  # write attempted exactly once, never retried

    export_mod.reconcile_export(quiz=quiz, batch_id=batch.pk)
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.ACCEPTED
    assert "Reconciled" in (item.error or "")
    assert len(rec.calls) == 1  # reconciliation is read-only
    assert rec.reads


def _uncertain_item(
    course: Course,
    quiz: Quiz,
    instructor: User,
    learner: Any,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
    remote: dict[str, Decimal | None] | None = None,
) -> tuple[Any, _Recorder]:
    """Build a released+submitted quiz, run an ambiguous export to
    UNCERTAIN, and return (batch, recorder)."""
    _released_quiz(quiz, instructor, [learner])
    rec = _Recorder(
        behavior=lambda uid: (_ for _ in ()).throw(LMSAmbiguousError("timeout after send")),
        remote=remote or {},
    )
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    assert _run_job_body(batch.job.pk) is True
    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.UNCERTAIN
    return batch, rec


def test_reconcile_marks_failed_when_remote_missing_or_mismatched(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batch, rec = _uncertain_item(course, quiz, instructor, learner, lms_connection, monkeypatch)
    item = batch.items.get()

    # No remote submission → the write did not land → FAILED (retryable).
    export_mod.reconcile_export(quiz=quiz, batch_id=batch.pk)
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.FAILED
    assert "no remote submission" in (item.error or "")

    # Remote score differs from the approved total → FAILED.
    QuizExportItem.objects.filter(pk=item.pk).update(status=QuizExportItem.Status.UNCERTAIN)
    rec.remote = {"s1": Decimal("4.00")}
    export_mod.reconcile_export(quiz=quiz, batch_id=batch.pk)
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.FAILED
    assert "differs" in (item.error or "")


def test_reconcile_skips_when_destination_changed(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    batch, rec = _uncertain_item(
        course,
        quiz,
        instructor,
        learner,
        lms_connection,
        monkeypatch,
        remote={"s1": Decimal("10.00")},
    )
    item = batch.items.get()
    course.external_course_id = "course-other"
    course.save()

    export_mod.reconcile_export(quiz=quiz, batch_id=batch.pk)
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.UNCERTAIN
    assert "Reconciliation skipped" in (item.error or "")
    assert rec.reads == []  # never reads back against the wrong course


def test_export_failed_item_retries_only_failed(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _released_quiz(quiz, instructor, [learner])
    rec = _Recorder(behavior=lambda uid: (_ for _ in ()).throw(ValueError("definite reject")))
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    _run_job_body(batch.job.pk)
    item = batch.items.get()
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.FAILED

    rec.behavior = None
    retried = export_mod.retry_export(quiz=quiz, batch_id=batch.pk, actor=instructor)
    assert retried is not None
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.PENDING
    job2 = retried.job
    assert job2 is not None
    assert job2.pk != batch.job_id
    assert _run_job_body(job2.pk) is True
    item.refresh_from_db()
    assert item.status == QuizExportItem.Status.ACCEPTED
    assert len(rec.calls) == 2


def test_retry_blocked_after_grade_change(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _released_quiz(quiz, instructor, [learner])
    rec = _Recorder(behavior=lambda uid: (_ for _ in ()).throw(ValueError("reject")))
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    _run_job_body(batch.job.pk)

    attempt = batch.items.get().attempt
    assert attempt is not None
    leaf = quiz.questions.get(question_type="short_answer")
    grade = attempt.grades.get(question=leaf)
    grading.set_manual_grade(
        quiz=quiz,
        attempt=attempt,
        question=leaf,
        points=Decimal("8.00"),
        points_provided=True,
        comment="",
        excluded=False,
        expected_revision=grade.revision,
        actor=instructor,
    )
    from config.exceptions import ConflictError

    with pytest.raises(ConflictError, match="no longer current"):
        export_mod.retry_export(quiz=quiz, batch_id=batch.pk, actor=instructor)


# --- API surface ---------------------------------------------------------------


def test_export_api_list_detail_and_csv(
    client: Client,
    course: Course,
    quiz: Quiz,
    instructor: User,
    ta: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    _released_quiz(quiz, instructor, [learner])
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.job is not None
    _run_job_body(batch.job.pk)
    base = _exports_url(course, quiz)

    client.force_login(instructor)
    listing = client.get(base)
    assert listing.status_code == 200
    assert listing.json()[0]["id"] == batch.pk
    assert listing.json()[0]["status"] == "succeeded"

    detail = client.get(f"{base}{batch.pk}/")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["items"][0]["status"] == "accepted"
    assert payload["items"][0]["intended_total"] == "10.00"
    assert payload["snapshot_counts"] == {"exported": 1}

    # TA reads batches + CSV and may export under the default all-staff policy.
    client.force_login(ta)
    assert client.get(base).status_code == 200
    assert client.get(f"{base}{batch.pk}/").status_code == 200
    assert client.post(base).status_code == 202

    csv_resp = client.get(f"{BASE.format(course=course.pk)}/{quiz.pk}/responses.csv")
    assert csv_resp.status_code == 200
    assert csv_resp["Content-Type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(csv_resp.content.decode())))
    assert rows[0][0] == "student_name"
    assert any("Learner One" in row for row in rows[1:])
    assert any(row[9] == "SA" for row in rows[1:])
    # Points + response text land in the row.
    sa_row = next(r for r in rows[1:] if r[9] == "SA")
    assert sa_row[11] == "yes"
    assert sa_row[12] == "10.00"


def test_csv_covers_in_progress_attempts(
    client: Client,
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
) -> None:
    _published_quiz(
        quiz,
        [{"title": "Essay", "points": "10", "question_type": "essay"}],
    )
    user, _e = learner
    client.force_login(user)
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    leaf = quiz.questions.get(question_type="essay")
    client.put(
        f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/responses/{leaf.pk}/",
        data=json.dumps({"payload": {"text": "partial"}}),
        content_type="application/json",
    )
    client.force_login(instructor)
    resp = client.get(f"{BASE.format(course=course.pk)}/{quiz.pk}/responses.csv")
    assert resp.status_code == 200
    rows = list(csv.reader(io.StringIO(resp.content.decode())))
    essay_row = next(r for r in rows[1:] if r[9] == "Essay")
    assert essay_row[2] == "in_progress"
    assert essay_row[11] == "partial"
    assert essay_row[14] == "ungraded"


def test_restricted_reconcile_retry_deny_ta(
    client: Client,
    course: Course,
    quiz: Quiz,
    instructor: User,
    ta: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    _released_quiz(quiz, instructor, [learner])
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    base = _exports_url(course, quiz)
    course.grade_export_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["grade_export_policy"])
    client.force_login(ta)
    assert client.post(f"{base}{batch.pk}/reconcile/").status_code == 403
    assert client.post(f"{base}{batch.pk}/retry/").status_code == 403
    # Instructor can reach both endpoints (reconcile is a no-op here).
    client.force_login(instructor)
    assert client.post(f"{base}{batch.pk}/reconcile/").status_code == 200
    assert client.post(f"{base}{batch.pk}/retry/").status_code == 409


def test_export_batch_with_no_submitted_attempts(
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
    lms_connection: LmsConnection,
    recorder: _Recorder,
) -> None:
    """A released quiz whose roster never attempted still produces an
    accounted batch: every enrollment is snapshot no_attempt, zero items,
    and no remote writes ever happen."""
    _published_quiz(
        quiz,
        [
            {
                "title": "SA",
                "points": "10",
                "question_type": "short_answer",
                "expected": {"accepted": ["yes"], "lowercase": True},
            }
        ],
    )
    grading.release_quiz(quiz=quiz, actor=instructor)
    batch = export_mod.start_export(quiz=quiz, actor=instructor)
    assert batch.items.count() == 0
    rows = batch.snapshot["students"]
    assert {r["disposition"] for r in rows} == {"no_attempt"}
    job = batch.job
    assert job is not None
    assert _run_job_body(job.pk) is True
    job.refresh_from_db()
    assert export_mod.export_batch_status(batch) == "succeeded"
    assert recorder.calls == []


def test_csv_escapes_formula_leading_cells(
    client: Client,
    course: Course,
    quiz: Quiz,
    instructor: User,
    members: None,
    learner: Any,
) -> None:
    _published_quiz(
        quiz,
        [{"title": "Essay", "points": "10", "question_type": "essay"}],
    )
    user, _e = learner
    client.force_login(user)
    client.post(f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/")
    leaf = quiz.questions.get(question_type="essay")
    client.put(
        f"{LEARNER.format(course=course.pk)}/{quiz.pk}/attempt/responses/{leaf.pk}/",
        data=json.dumps({"payload": {"text": '=HYPERLINK("http://evil")'}}),
        content_type="application/json",
    )
    client.force_login(instructor)
    resp = client.get(f"{BASE.format(course=course.pk)}/{quiz.pk}/responses.csv")
    assert resp.status_code == 200
    rows = list(csv.reader(io.StringIO(resp.content.decode())))
    essay_row = next(r for r in rows[1:] if r[9] == "Essay")
    assert essay_row[11] == '\'=HYPERLINK("http://evil")'
