"""P12-02 grouping API: authz matrix, run lifecycle, config CAS, evidence."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grouping import services
from apps.grouping.models import (
    AnswerGroup,
    AnswerGroupMember,
    AnswerGroupRun,
    AnswerRecognition,
    AnswerStatus,
    GroupOrigin,
    RunStatus,
)
from apps.jobs.models import Job
from apps.jobs.services import create_job
from apps.lms.models import Assignment, LmsConnection


@pytest.fixture
def connection(db: None) -> LmsConnection:
    owner = User.objects.create_user(email="owner-api@example.com", password="pw")
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(name="Bio 101", lms_connection=connection)


@pytest.fixture
def other_course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(name="Other 102", lms_connection=connection)


@pytest.fixture
def assignment(db: None, course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-api1",
        name="Exam 1",
        points_possible=Decimal("10"),
        ingestion_mode="uploaded_scans",
    )


@pytest.fixture
def question(db: None, assignment: Assignment) -> Question:
    return Question.objects.create(
        assignment=assignment, title="Question 1", points=Decimal("5"), position=0
    )


@pytest.fixture
def instructor(db: None, course: Course) -> User:
    user = User.objects.create_user(email="instructor-api@example.com", password="pw")
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.INSTRUCTOR)
    return user


@pytest.fixture
def ta(db: None, course: Course) -> User:
    user = User.objects.create_user(email="ta-api@example.com", password="pw")
    CourseMember.objects.create(course=course, user=user, role=CourseMember.Role.TA)
    return user


@pytest.fixture
def outsider(db: None, other_course: Course) -> User:
    user = User.objects.create_user(email="outsider-api@example.com", password="pw")
    CourseMember.objects.create(course=other_course, user=user, role=CourseMember.Role.INSTRUCTOR)
    return user


def _config_url(course: Course, assignment: Assignment, question: Question) -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-questions/{question.pk}/config/"
    )


def _runs_url(course: Course, assignment: Assignment, question: Question) -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-questions/{question.pk}/runs/"
    )


def _run_url(course: Course, assignment: Assignment, run: AnswerGroupRun, suffix: str = "") -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-group-runs/{run.pk}/{suffix}"
    )


def _make_run(assignment: Assignment, question: Question, **kwargs: Any) -> AnswerGroupRun:
    defaults: dict[str, Any] = {
        "assignment": assignment,
        "question": question,
        "status": RunStatus.SUCCEEDED,
        "pins": {
            "answer_kind": "short_answer",
            "options": [],
            "allow_multiple": False,
            "case_policy": "fold",
            "recognizer": "rapidocr",
            "config_revision": 0,
            "template_revision_id": None,
            "region": None,
            "region_error": "no_template_revision",
        },
        "total_answers": 0,
        "processed_answers": 0,
    }
    defaults.update(kwargs)
    return AnswerGroupRun.objects.create(**defaults)


# --- authz matrix ---------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["instructor", "ta"])
def test_config_and_run_reads_allow_instructor_and_ta(
    client: Client,
    role: str,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    ta: User,
) -> None:
    user = instructor if role == "instructor" else ta
    client.force_login(user)
    assert client.get(_config_url(course, assignment, question)).status_code == 200
    assert client.get(_runs_url(course, assignment, question)).status_code == 200
    run = _make_run(assignment, question)
    for suffix in ("", "groups/", "answers/"):
        assert client.get(_run_url(course, assignment, run, suffix)).status_code == 200


@pytest.mark.django_db
def test_endpoints_reject_other_course_and_unauthenticated(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    outsider: User,
) -> None:
    run = _make_run(assignment, question)
    urls = [
        _config_url(course, assignment, question),
        _runs_url(course, assignment, question),
        _run_url(course, assignment, run),
        _run_url(course, assignment, run, "groups/"),
        _run_url(course, assignment, run, "answers/"),
        _run_url(course, assignment, run, "cancel/"),
        _run_url(course, assignment, run, "retry/"),
    ]
    client.force_login(outsider)
    for url in urls:
        for method in ("get", "post", "put"):
            response = getattr(client, method)(url)
            # GETs are reads; POST/PUT are mutations — all must 404/405/403, never data.
            assert response.status_code in (403, 404, 405), (method, url, response.status_code)
    client.logout()
    for url in urls[:5]:
        assert client.get(url).status_code == 401


@pytest.mark.django_db
def test_non_member_student_gets_404(
    client: Client, course: Course, assignment: Assignment, question: Question
) -> None:
    student_user = User.objects.create_user(email="student-api@example.com", password="pw")
    client.force_login(student_user)
    assert client.get(_config_url(course, assignment, question)).status_code == 404


# --- configuration -----------------------------------------------------------------


@pytest.mark.django_db
def test_config_get_defaults_then_put_cas(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    client.force_login(instructor)
    url = _config_url(course, assignment, question)
    body = client.get(url).json()
    assert body["configured"] is False
    assert body["revision"] == 0
    assert body["answer_kind"] == "short_answer"

    # First write must observe revision 0.
    resp = client.put(
        url,
        data={"expected_revision": 1, "answer_kind": "multiple_choice"},
        content_type="application/json",
    )
    assert resp.status_code == 409

    resp = client.put(
        url,
        data={
            "expected_revision": 0,
            "answer_kind": "multiple_choice",
            "options": ["A", "B", "C", "D"],
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["configured"] is True
    assert body["answer_kind"] == "multiple_choice"
    assert body["options"] == ["A", "B", "C", "D"]
    revision = body["revision"]
    assert revision >= 1

    # Stale revision → 409 conflict.
    resp = client.put(
        url,
        data={"expected_revision": 0, "case_policy": "preserve"},
        content_type="application/json",
    )
    assert resp.status_code == 409

    # Correct revision updates and bumps.
    resp = client.put(
        url,
        data={"expected_revision": revision, "case_policy": "preserve"},
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["case_policy"] == "preserve"
    assert resp.json()["revision"] == revision + 1


@pytest.mark.django_db
def test_config_put_validates_fields(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    client.force_login(instructor)
    url = _config_url(course, assignment, question)
    # Missing CAS revision → 400.
    assert (
        client.put(
            url, data={"answer_kind": "short_answer"}, content_type="application/json"
        ).status_code
        == 400
    )
    # MC without options → 400.
    assert (
        client.put(
            url,
            data={"expected_revision": 0, "answer_kind": "multiple_choice", "options": []},
            content_type="application/json",
        ).status_code
        == 400
    )
    # Unknown kind → 400.
    assert (
        client.put(
            url,
            data={"expected_revision": 0, "answer_kind": "essay"},
            content_type="application/json",
        ).status_code
        == 400
    )


@pytest.mark.django_db
def test_config_update_marks_runs_stale(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    run = _make_run(assignment, question, stale=False)
    client.force_login(instructor)
    url = _config_url(course, assignment, question)
    resp = client.put(
        url,
        data={
            "expected_revision": 0,
            "answer_kind": "multiple_choice",
            "options": ["A", "B"],
        },
        content_type="application/json",
    )
    assert resp.status_code == 200
    run.refresh_from_db()
    assert run.stale is True
    # Detail surfaces live staleness reasons.
    detail = client.get(_run_url(course, assignment, run)).json()
    assert "config" in detail["stale_reasons"]


# --- run lifecycle ------------------------------------------------------------------


@pytest.mark.django_db
def test_create_run_via_api_and_list(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    instructor.first_name = "Ivy"
    instructor.last_name = "Instructor"
    instructor.save(update_fields=["first_name", "last_name"])
    client.force_login(instructor)
    # Empty answer universe → run completes immediately, still 201.
    resp = client.post(_runs_url(course, assignment, question))
    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["status"] == "succeeded"
    assert body["total_answers"] == 0
    assert body["question_id"] == question.pk
    assert body["requested_by_name"] == "Ivy Instructor"
    assert body["requested_by_email"] == "instructor-api@example.com"

    listing = client.get(_runs_url(course, assignment, question)).json()
    assert len(listing["results"]) == 1
    assert listing["results"][0]["id"] == body["id"]

    detail = client.get(_run_url(course, assignment, AnswerGroupRun.objects.get(pk=body["id"])))
    assert detail.status_code == 200
    assert detail.json()["stale_reasons"] == []


@pytest.mark.django_db
def test_create_run_rejects_canvas_assignment(
    client: Client, course: Course, question: Question, instructor: User
) -> None:
    canvas_assignment = Assignment.objects.create(
        course=course,
        external_assignment_id="ext-canvas",
        name="Canvas exam",
        points_possible=Decimal("10"),
    )
    # Reuse the same question? Questions belong to the other assignment —
    # create one for the canvas assignment.
    q = Question.objects.create(
        assignment=canvas_assignment, title="Q", points=Decimal("5"), position=0
    )
    client.force_login(instructor)
    url = _runs_url(course, canvas_assignment, q)
    assert client.post(url).status_code == 400


@pytest.mark.django_db
def test_cancel_run_marks_cancelled_and_cancels_job(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    job, _ = create_job(kind=services.KIND_GROUPING_RUN, actor=instructor, course=course)
    run = _make_run(assignment, question, status=RunStatus.RUNNING, job=job, total_answers=3)
    client.force_login(instructor)
    resp = client.post(_run_url(course, assignment, run, "cancel/"))
    assert resp.status_code == 200, resp.content
    assert resp.json()["status"] == "cancelled"
    run.refresh_from_db()
    job.refresh_from_db()
    assert run.status == RunStatus.CANCELLED
    assert job.status == Job.Status.CANCELLED
    # Terminal runs conflict on second cancel.
    assert client.post(_run_url(course, assignment, run, "cancel/")).status_code == 409


@pytest.mark.django_db
def test_cancel_run_preserves_sibling_runs_on_shared_job(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    """Jobs dedup per course+kind: one job can carry several runs.

    Cancelling one run must not cancel the shared job — that would
    abandon every sibling run's pending items via the jobs framework.
    """
    job, _ = create_job(kind=services.KIND_GROUPING_RUN, actor=instructor, course=course)
    run = _make_run(assignment, question, status=RunStatus.RUNNING, job=job, total_answers=2)
    sibling = _make_run(assignment, question, status=RunStatus.RUNNING, job=job, total_answers=2)
    client.force_login(instructor)
    resp = client.post(_run_url(course, assignment, run, "cancel/"))
    assert resp.status_code == 200, resp.content
    run.refresh_from_db()
    sibling.refresh_from_db()
    job.refresh_from_db()
    assert run.status == RunStatus.CANCELLED
    assert sibling.status == RunStatus.RUNNING
    assert job.status in Job.ACTIVE_STATUSES
    # Once the sibling also reaches a terminal state the job can be
    # cancelled normally (covered by the exclusive-job test above).


@pytest.mark.django_db
def test_ta_can_cancel_and_retry_runs(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    ta: User,
) -> None:
    """Run lifecycle mutations share the same instructor/TA analysis roles."""
    job, _ = create_job(kind=services.KIND_GROUPING_RUN, actor=ta, course=course)
    run = _make_run(assignment, question, status=RunStatus.RUNNING, job=job, total_answers=1)
    failed = _make_run(assignment, question, status=RunStatus.FAILED)
    client.force_login(ta)

    resp = client.post(_run_url(course, assignment, run, "cancel/"))
    assert resp.status_code == 200, resp.content
    run.refresh_from_db()
    assert run.status == RunStatus.CANCELLED

    resp = client.post(_run_url(course, assignment, failed, "retry/"))
    assert resp.status_code == 201, resp.content
    assert resp.json()["id"] != failed.pk
    failed.refresh_from_db()
    assert failed.status == RunStatus.FAILED


@pytest.mark.django_db
def test_retry_failed_run_creates_new_run(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    old = _make_run(assignment, question, status=RunStatus.FAILED, error="boom")
    client.force_login(instructor)
    resp = client.post(_run_url(course, assignment, old, "retry/"))
    assert resp.status_code == 201, resp.content
    new_id = resp.json()["id"]
    assert new_id != old.pk
    old.refresh_from_db()
    assert old.status == RunStatus.FAILED  # prior run preserved untouched
    # Non-terminal runs cannot be "retried".
    active = _make_run(assignment, question, status=RunStatus.QUEUED)
    assert client.post(_run_url(course, assignment, active, "retry/")).status_code == 409


# --- groups / answers / crops --------------------------------------------------------


@pytest.mark.django_db
def test_groups_and_answers_endpoints(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
) -> None:
    run = _make_run(assignment, question)
    group = AnswerGroup.objects.create(
        run=run, origin=GroupOrigin.MACHINE, machine_key="k1", position=0
    )
    AnswerGroup.objects.create(run=run, origin=GroupOrigin.MANUAL, label="Hand grouped", position=1)
    # Membership requires a submission version; build the minimal chain.
    from apps.lms.models import Enrollment, Student, Submission, SubmissionVersion

    student = Student.objects.create(
        connection=connection, provider_user_id="u1", name="Ada Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        provider_submission_id="p1",
    )
    AnswerGroupMember.objects.create(
        run=run,
        group=group,
        submission_version=version,
        version_checksum="c" * 64,
        origin=GroupOrigin.MACHINE,
    )
    rec = AnswerRecognition.objects.create(
        run=run,
        submission_version=version,
        question=question,
        status=AnswerStatus.GROUPED,
        raw_text="0.5",
        normalized_text="0.5",
        comparison_key="1/2",
        confidence=0.9,
        crop_object_key="answer-crops/x.png",
    )
    client.force_login(instructor)

    groups = client.get(_run_url(course, assignment, run, "groups/")).json()["results"]
    assert len(groups) == 2
    machine = next(g for g in groups if g["origin"] == "machine")
    assert machine["members"][0]["submission_version_id"] == version.pk
    assert machine["members"][0]["student_name"] == "Ada Student"
    assert machine["members"][0]["submission_id"] == submission.pk

    answers = client.get(_run_url(course, assignment, run, "answers/")).json()["results"]
    assert len(answers) == 1
    answer = answers[0]
    assert answer["id"] == rec.pk
    assert answer["status"] == "grouped"
    assert answer["raw_text"] == "0.5"
    assert answer["has_crop"] is True
    assert answer["group_id"] == group.pk
    assert answer["student_name"] == "Ada Student"

    # Status filter.
    filtered = client.get(_run_url(course, assignment, run, "answers/") + "?status=blank").json()[
        "results"
    ]
    assert filtered == []
    bad = client.get(_run_url(course, assignment, run, "answers/") + "?status=bogus")
    assert bad.status_code == 400


@pytest.mark.django_db
def test_answer_crop_requires_crop_and_stays_private(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    outsider: User,
    connection: LmsConnection,
    tmp_path: Any,
    settings: Any,
) -> None:
    settings.PRIVATE_FILE_ROOT = tmp_path / "private"
    from apps.lms.models import Enrollment, Student, Submission, SubmissionVersion
    from apps.storage import default_store

    run = _make_run(assignment, question)
    student = Student.objects.create(
        connection=connection, provider_user_id="u2", name="Bo Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        provider_submission_id="p2",
    )
    png = b"\x89PNG\r\n\x1a\n" + b"fake"
    default_store.put("answer-crops/test.png", png)
    AnswerRecognition.objects.create(
        run=run,
        submission_version=version,
        question=question,
        status=AnswerStatus.UNGROUPED,
        crop_object_key="answer-crops/test.png",
    )
    no_crop_version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=2,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        provider_submission_id="p3",
    )
    AnswerRecognition.objects.create(
        run=run,
        submission_version=no_crop_version,
        question=question,
        status=AnswerStatus.BLANK,
    )
    client.force_login(instructor)
    url = _run_url(course, assignment, run, f"answers/{version.pk}/crop/")
    resp = client.get(url)
    assert resp.status_code == 200
    assert resp.content == png
    assert resp["Content-Type"] == "image/png"
    # No stored crop → 404.
    missing = _run_url(course, assignment, run, f"answers/{no_crop_version.pk}/crop/")
    assert client.get(missing).status_code == 404
    # Crop reads follow the same authz: unauthenticated 401, non-member 404.
    crop_url = _run_url(course, assignment, run, f"answers/{version.pk}/crop/")
    client.logout()
    assert client.get(crop_url).status_code == 401
    client.force_login(outsider)
    assert client.get(crop_url).status_code == 404


@pytest.mark.django_db
def test_answer_crop_ink_enhance_variant(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    connection: LmsConnection,
    tmp_path: Any,
    settings: Any,
) -> None:
    """?ink=enhance serves the stored ink variant, falls back to plain,
    and rejects unknown ink values."""
    settings.PRIVATE_FILE_ROOT = tmp_path / "private"
    from apps.lms.models import Enrollment, Student, Submission, SubmissionVersion
    from apps.storage import default_store

    run = _make_run(assignment, question)
    student = Student.objects.create(
        connection=connection, provider_user_id="u3", name="Cy Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        provider_submission_id="p4",
    )
    plain = b"\x89PNG\r\n\x1a\n" + b"plain"
    ink = b"\x89PNG\r\n\x1a\n" + b"ink"
    default_store.put("answer-crops/plain.png", plain)
    default_store.put("answer-crops/withink.png", plain)
    default_store.put("answer-crops/withink.ink.png", ink)
    AnswerRecognition.objects.create(
        run=run,
        submission_version=version,
        question=question,
        status=AnswerStatus.UNGROUPED,
        crop_object_key="answer-crops/withink.png",
    )
    legacy_version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=2,
        source_type=SubmissionVersion.SourceType.UPLOADED_EXAM,
        provider_submission_id="p5",
    )
    AnswerRecognition.objects.create(
        run=run,
        submission_version=legacy_version,
        question=question,
        status=AnswerStatus.UNGROUPED,
        crop_object_key="answer-crops/plain.png",
    )
    client.force_login(instructor)

    url = _run_url(course, assignment, run, f"answers/{version.pk}/crop/")
    assert client.get(url).content == plain
    enhanced = client.get(url + "?ink=enhance")
    assert enhanced.status_code == 200
    assert enhanced.content == ink
    assert client.get(url + "?ink=bogus").status_code == 400

    # Runs processed before enhanced crops were stored fall back to plain.
    legacy = _run_url(course, assignment, run, f"answers/{legacy_version.pk}/crop/")
    fallback = client.get(legacy + "?ink=enhance")
    assert fallback.status_code == 200
    assert fallback.content == plain


# --- MC option mark-regions (ADR 0050) -------------------------------------------


def _region_preview_url(course: Course, assignment: Assignment, question: Question) -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-questions/{question.pk}/region-preview/"
    )


def _detect_url(course: Course, assignment: Assignment, question: Question) -> str:
    return (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/answer-questions/{question.pk}/detect-option-regions/"
    )


_REGIONS = [{"rect": [round(0.1 * i, 6), 0.2, 0.08, 0.08]} for i in range(4)]


@pytest.mark.django_db
def test_config_put_get_option_regions(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    client.force_login(instructor)
    url = _config_url(course, assignment, question)
    resp = client.put(
        url,
        data={
            "expected_revision": 0,
            "answer_kind": "multiple_choice",
            "options": ["A", "B", "C", "D"],
            "option_regions": _REGIONS,
        },
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["option_regions"] == _REGIONS
    # GET reflects the saved regions.
    assert client.get(url).json()["option_regions"] == _REGIONS


@pytest.mark.django_db
def test_config_put_option_regions_validation(
    client: Client, course: Course, assignment: Assignment, question: Question, instructor: User
) -> None:
    client.force_login(instructor)
    url = _config_url(course, assignment, question)
    # Region count must match options.
    resp = client.put(
        url,
        data={
            "expected_revision": 0,
            "answer_kind": "multiple_choice",
            "options": ["A", "B"],
            "option_regions": _REGIONS,
        },
        content_type="application/json",
    )
    assert resp.status_code == 400
    # Malformed rect → 400.
    resp = client.put(
        url,
        data={
            "expected_revision": 0,
            "answer_kind": "multiple_choice",
            "options": ["A", "B"],
            "option_regions": [{"rect": [0.0, 0.0, 0.1]}],
        },
        content_type="application/json",
    )
    assert resp.status_code == 400


@pytest.mark.django_db
def test_region_preview_and_detect_endpoints(
    client: Client,
    course: Course,
    assignment: Assignment,
    question: Question,
    instructor: User,
    outsider: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preview serves the template region PNG; detect returns suggestions."""
    preview_url = _region_preview_url(course, assignment, question)
    detect_url = _detect_url(course, assignment, question)

    # Outsiders get 404 on both.
    client.force_login(outsider)
    assert client.get(preview_url).status_code == 404
    assert client.post(detect_url).status_code == 404

    client.force_login(instructor)
    # No template region marked → 400 from the service layer.
    assert client.get(preview_url).status_code == 400
    assert client.post(detect_url).status_code == 400

    monkeypatch.setattr(services, "question_region_png", lambda **kw: (None, {}, b"\x89PNG-fake"))
    resp = client.get(preview_url)
    assert resp.status_code == 200
    assert resp["Content-Type"] == "image/png"

    monkeypatch.setattr(
        services,
        "detect_option_suggestions",
        lambda **kw: {
            "regions": [{"rect": r["rect"]} for r in _REGIONS],
            "options": ["A", "B", "C", "D"],
            "detected_options": 4,
        },
    )
    resp = client.post(detect_url)
    assert resp.status_code == 200
    assert resp.json() == {
        "regions": [{"rect": r["rect"]} for r in _REGIONS],
        "options": ["A", "B", "C", "D"],
        "detected_options": 4,
    }
