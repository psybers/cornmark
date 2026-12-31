"""P06-03 tests: version eligibility, replacement acknowledgment, exclusion, progress."""

import json
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import GradingResult
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from config.exceptions import ConflictError

PROGRESS_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/progress/"
ACK_URL = (
    "/api/v1/courses/{course}/assignments/{assignment}"
    "/submissions/{submission}/acknowledge-attempt/"
)
EXCLUSION_URL = (
    "/api/v1/courses/{course}/assignments/{assignment}/submissions/{submission}/exclusion/"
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
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-a1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def leaf(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )


@pytest.fixture
def published(assignment: Assignment, leaf: Question, instructor: User) -> Question:
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Part", points=Decimal("2.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    return leaf


_counter = {"n": 0}


def _submission(
    assignment: Assignment, course: Course, instructor: User, *, state: str, **kw: Any
) -> Submission:
    _counter["n"] += 1
    conn = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url=f"fake://lms/{_counter['n']}"
    )
    student = Student.objects.create(
        connection=conn,
        provider_user_id=f"u{_counter['n']}",
        name=f"Student {_counter['n']}",
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    return Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=state, **kw
    )


def _version(submission: Submission, attempt: int = 1, **kw: Any) -> SubmissionVersion:
    return SubmissionVersion.objects.create(
        submission=submission,
        attempt=attempt,
        provider_submission_id=f"sub-{submission.pk}-{attempt}",
        **kw,
    )


# --- save eligibility --------------------------------------------------------


def test_save_rejected_for_missing_and_excluded(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    missing = _submission(assignment, course, instructor, state=Submission.State.MISSING)
    v_missing = _version(missing)
    excluded = _submission(assignment, course, instructor, state=Submission.State.EXCLUDED)
    v_excluded = _version(excluded)
    with pytest.raises(ConflictError, match="excluded"):
        services.create_result(version=v_excluded, question=leaf, actor=instructor)
    with pytest.raises(ConflictError, match="submitted"):
        services.create_result(version=v_missing, question=leaf, actor=instructor)
    assert not GradingResult.objects.exists()


def test_save_rejected_for_superseded_and_excused(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    old = _version(sub, attempt=1, superseded=True)
    excused_sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    excused = _version(excused_sub, excused=True)
    active = _version(sub, attempt=2)
    for v in (old, excused):
        with pytest.raises(ConflictError):
            services.create_result(version=v, question=leaf, actor=instructor)
    # The newest non-superseded attempt is active and gradable.
    result = services.create_result(version=active, question=leaf, actor=instructor)
    assert result.version_id == active.pk


def test_pending_replacement_blocks_new_version_only(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    old = _version(sub, attempt=1)
    new = _version(sub, attempt=2)
    sub.pending_replacement = True
    sub.save(update_fields=["pending_replacement"])

    # Old acknowledged attempt stays gradable.
    r_old = services.create_result(version=old, question=leaf, actor=instructor)
    assert r_old.version_id == old.pk
    # New pending attempt is not.
    with pytest.raises(ConflictError, match="acknowledgment"):
        services.create_result(version=new, question=leaf, actor=instructor)

    # Acknowledge: new becomes active, old results preserved but frozen.
    services.acknowledge_attempt(submission=sub, actor=instructor)
    sub.refresh_from_db()
    assert sub.pending_replacement is False
    assert sub.attempt_acknowledged_by == instructor
    assert sub.attempt_acknowledged_at is not None
    r_new = services.create_result(version=new, question=leaf, actor=instructor)
    assert r_new.version_id == new.pk
    # Old version's result is preserved as history but no longer writable.
    old_result = GradingResult.objects.get(version=old)
    assert old_result.pk == r_old.pk
    with pytest.raises(ConflictError):
        services.update_result(
            result=old_result, actor=instructor, expected_revision=1, comment="late"
        )
    old_result.refresh_from_db()
    assert old_result.comment == ""


def test_pending_replacement_with_superseded_history_blocks_only_candidate(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    """Sync flags pending_replacement on total version count, so a
    submission with one non-superseded version plus superseded history
    reaches this state. The lone candidate is still pending work and
    must not be gradable until acknowledged."""
    sub = _submission(
        assignment,
        course,
        instructor,
        state=Submission.State.SUBMITTED,
        pending_replacement=True,
    )
    _version(sub, attempt=1, superseded=True)
    only = _version(sub, attempt=2)

    assert services.active_version(sub) is None
    with pytest.raises(ConflictError, match="acknowledgment"):
        services.create_result(version=only, question=leaf, actor=instructor)

    services.acknowledge_attempt(submission=sub, actor=instructor)
    sub.refresh_from_db()
    assert sub.pending_replacement is False
    r = services.create_result(version=only, question=leaf, actor=instructor)
    assert r.version_id == only.pk


def test_acknowledge_requires_pending(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    _version(sub)
    with pytest.raises(ConflictError):
        services.acknowledge_attempt(submission=sub, actor=instructor)


# --- exclusion ---------------------------------------------------------------


def test_exclusion_requires_reason_and_gates_saves(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    v = _version(sub)
    with pytest.raises(exceptions.ValidationError):
        services.set_submission_exclusion(
            submission=sub, actor=instructor, excluded=True, reason="  "
        )
    services.set_submission_exclusion(
        submission=sub, actor=instructor, excluded=True, reason="Duplicate scan"
    )
    sub.refresh_from_db()
    assert sub.state == Submission.State.EXCLUDED
    assert sub.excluded_reason == "Duplicate scan"
    assert sub.excluded_by == instructor and sub.excluded_at is not None
    with pytest.raises(ConflictError, match="excluded"):
        services.create_result(version=v, question=leaf, actor=instructor)

    # Reinstate recomputes state from versions.
    services.set_submission_exclusion(submission=sub, actor=instructor, excluded=False)
    sub.refresh_from_db()
    assert sub.state == Submission.State.SUBMITTED
    assert sub.excluded_reason == "" and sub.excluded_by is None
    services.create_result(version=v, question=leaf, actor=instructor)


def test_reinstate_missing_when_no_work(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    sub = _submission(assignment, course, instructor, state=Submission.State.EXCLUDED)
    services.set_submission_exclusion(submission=sub, actor=instructor, excluded=False)
    sub.refresh_from_db()
    assert sub.state == Submission.State.MISSING


# --- progress ----------------------------------------------------------------


def _progress(assignment: Assignment) -> dict[str, Any]:
    return services.grading_progress(assignment=assignment)


def test_progress_empty_is_not_100(assignment: Assignment, published: Question) -> None:
    p = _progress(assignment)
    assert p["total_cells"] == 0 and p["percent_graded"] is None
    assert p["eligible_version_count"] == 0
    assert "refreshed_at" in p


def test_progress_counts_states_and_cells(
    leaf: Question,
    instructor: User,
    assignment: Assignment,
    course: Course,
    published: Question,
) -> None:
    # Eligible: one submitted version with a graded result (1 leaf =>
    # 1 cell per eligible version).
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    v = _version(sub)
    services.create_result(version=v, question=leaf, actor=instructor)

    _submission(assignment, course, instructor, state=Submission.State.MISSING)
    _submission(assignment, course, instructor, state=Submission.State.EXCLUDED)
    failed = _submission(
        assignment, course, instructor, state=Submission.State.SUBMITTED, import_error="boom"
    )
    _version(failed)
    pending = _submission(
        assignment, course, instructor, state=Submission.State.SUBMITTED, pending_replacement=True
    )
    _version(pending, attempt=1)
    _version(pending, attempt=2)

    p = _progress(assignment)
    # Eligible versions: sub + failed + pending-old = 3 (all have an
    # acknowledged active version).
    assert p["eligible_version_count"] == 3
    assert p["leaf_question_count"] == 1
    assert p["total_cells"] == 3
    assert p["graded_count"] == 1 and p["draft_count"] == 0 and p["ungraded_count"] == 2
    assert p["percent_graded"] == "33.33"
    assert p["submissions"]["missing"] == 1
    assert p["submissions"]["excluded"] == 1
    assert p["submissions"]["import_failed"] == 1
    assert p["submissions"]["pending_replacement"] == 1
    q = p["per_question"][0]
    assert q["question_id"] == leaf.pk and q["graded"] == 1 and q["draft"] == 0
    # First/last grader metadata (issue #38): the creating grader appears.
    assert q["first_grader_emails"] == ["instructor@example.com"]
    assert q["last_grader_emails"] == ["instructor@example.com"]


def test_progress_reports_first_and_last_graders(
    leaf: Question,
    instructor: User,
    ta: User,
    assignment: Assignment,
    course: Course,
    published: Question,
) -> None:
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    v = _version(sub)
    # Instructor creates; TA edits — first/last grader diverge.
    result = services.create_result(version=v, question=leaf, actor=instructor)
    services.update_result(result=result, actor=ta, expected_revision=1, comment="ta pass")
    p = _progress(assignment)
    q = p["per_question"][0]
    assert q["first_grader_emails"] == ["instructor@example.com"]
    assert q["last_grader_emails"] == ["ta@example.com"]


def test_progress_pending_new_version_not_counted(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    _version(sub, attempt=1)
    _version(sub, attempt=2)
    sub.pending_replacement = True
    sub.save(update_fields=["pending_replacement"])
    p = _progress(assignment)
    # One eligible version (the acknowledged attempt 1), not two.
    assert p["eligible_version_count"] == 1
    assert p["total_cells"] == 1


def test_progress_excludes_excused_versions(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    gradable = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    _version(gradable)
    excused_sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    _version(excused_sub, excused=True)
    p = _progress(assignment)
    # Only the non-excused active version counts toward the denominator.
    assert p["eligible_version_count"] == 1
    assert p["total_cells"] == 1
    assert p["submissions"]["eligible"] == 1


# --- API ---------------------------------------------------------------------


def _json(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    return client.generic(
        method,
        url,
        data=json.dumps(payload) if payload is not None else None,
        content_type="application/json",
    )


def test_api_progress_and_mutations(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    published: Question,
    members: None,
) -> None:
    client.force_login(instructor)
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    _version(sub, attempt=1)
    _version(sub, attempt=2)
    sub.pending_replacement = True
    sub.save(update_fields=["pending_replacement"])

    progress = client.get(PROGRESS_URL.format(course=course.pk, assignment=assignment.pk))
    assert progress.status_code == 200
    body = progress.json()
    assert body["eligible_version_count"] == 1
    assert body["per_question"][0]["applicable"] == 1
    assert body["submissions"]["pending_replacement"] == 1

    ack = _json(
        client,
        "POST",
        ACK_URL.format(course=course.pk, assignment=assignment.pk, submission=sub.pk),
    )
    assert ack.status_code == 200
    assert ack.json()["pending_replacement"] is False

    # Exclusion requires a reason.
    excl = _json(
        client,
        "POST",
        EXCLUSION_URL.format(course=course.pk, assignment=assignment.pk, submission=sub.pk),
        {"reason": ""},
    )
    assert excl.status_code == 400
    excl = _json(
        client,
        "POST",
        EXCLUSION_URL.format(course=course.pk, assignment=assignment.pk, submission=sub.pk),
        {"reason": "Duplicate enrollment"},
    )
    assert excl.status_code == 200
    assert excl.json()["state"] == "excluded"
    assert excl.json()["excluded_reason"] == "Duplicate enrollment"

    reinstate = _json(
        client,
        "DELETE",
        EXCLUSION_URL.format(course=course.pk, assignment=assignment.pk, submission=sub.pk),
    )
    assert reinstate.status_code == 200
    assert reinstate.json()["state"] == "submitted"


def test_api_eligibility_mutations_instructor_only(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    ta: User,
    outsider: User,
    published: Question,
    members: None,
) -> None:
    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    _version(sub)
    sub.pending_replacement = True
    sub.save(update_fields=["pending_replacement"])

    client.force_login(ta)
    assert (
        _json(
            client,
            "POST",
            ACK_URL.format(course=course.pk, assignment=assignment.pk, submission=sub.pk),
        ).status_code
        == 403
    )
    assert (
        _json(
            client,
            "POST",
            EXCLUSION_URL.format(course=course.pk, assignment=assignment.pk, submission=sub.pk),
            {"reason": "x"},
        ).status_code
        == 403
    )
    # TA may still read progress.
    assert (
        client.get(PROGRESS_URL.format(course=course.pk, assignment=assignment.pk)).status_code
        == 200
    )

    client.force_login(User.objects.get(email="outsider@example.com"))
    assert (
        client.get(PROGRESS_URL.format(course=course.pk, assignment=assignment.pk)).status_code
        == 404
    )


# --- eligibility/save serialization (PostgreSQL, independent connections) ---


@pytest.mark.django_db(transaction=True)
def test_save_locks_submission_row_before_eligibility(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    """The save must row-lock the submission before checking eligibility
    so acknowledge/exclude cannot commit between check and write."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    v = _version(sub)
    with CaptureQueriesContext(connection) as ctx:
        services.create_result(version=v, question=leaf, actor=instructor)
    sql = "\n".join(q["sql"] for q in ctx.captured_queries)
    assert '"lms_submission"' in sql and "FOR UPDATE" in sql


@pytest.mark.django_db(transaction=True)
def test_save_races_exclusion_serializes(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    """Save vs exclusion on independent connections.

    Exclusion always succeeds; the save either wins the submission lock
    (commits while still eligible, then exclusion applies — result
    predates excluded_at) or loses it (409, no result). The forbidden
    interleaving — a result committed after the exclusion — cannot
    occur because both serialize on the submission row.
    """
    import threading

    from django.db import connection

    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    v = _version(sub)
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def saver() -> None:
        try:
            barrier.wait(timeout=10)
            services.create_result(version=v, question=leaf, actor=instructor)
            outcomes["save"] = "ok"
        except ConflictError:
            outcomes["save"] = "conflict"
        finally:
            connection.close()

    def excluder() -> None:
        try:
            barrier.wait(timeout=10)
            services.set_submission_exclusion(
                submission=sub, actor=instructor, excluded=True, reason="Duplicate"
            )
            outcomes["exclusion"] = "ok"
        except Exception as exc:
            outcomes["exclusion"] = f"err:{exc}"
        finally:
            connection.close()

    threads = [threading.Thread(target=saver), threading.Thread(target=excluder)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert outcomes["exclusion"] == "ok"
    assert outcomes["save"] in {"ok", "conflict"}
    sub.refresh_from_db()
    assert sub.state == Submission.State.EXCLUDED
    result = GradingResult.objects.filter(version=v, question=leaf).first()
    if outcomes["save"] == "ok":
        # Save won the lock: its result predates the exclusion commit.
        assert result is not None
        assert sub.excluded_at is not None
        assert result.created_at <= sub.excluded_at
    else:
        assert result is None
        assert not GradingResult.objects.filter(version=v).exists()


@pytest.mark.django_db(transaction=True)
def test_save_races_acknowledgment_serializes(
    leaf: Question, instructor: User, assignment: Assignment, course: Course, published: Question
) -> None:
    """Save on the pending new version vs acknowledgment.

    If acknowledgment commits first, the new version becomes active and
    the save succeeds; if the save's eligibility check runs first, the
    version is still pending and the save 409s. Either order is valid;
    a result must never land on a version that was ineligible at commit.
    """
    import threading

    from django.db import connection

    sub = _submission(assignment, course, instructor, state=Submission.State.SUBMITTED)
    _version(sub, attempt=1)
    new_v = _version(sub, attempt=2)
    sub.pending_replacement = True
    sub.save(update_fields=["pending_replacement"])
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def saver() -> None:
        try:
            barrier.wait(timeout=10)
            services.create_result(version=new_v, question=leaf, actor=instructor)
            outcomes["save"] = "ok"
        except ConflictError:
            outcomes["save"] = "conflict"
        finally:
            connection.close()

    def acknowledger() -> None:
        try:
            barrier.wait(timeout=10)
            services.acknowledge_attempt(submission=sub, actor=instructor)
            outcomes["ack"] = "ok"
        except Exception as exc:
            outcomes["ack"] = f"err:{exc}"
        finally:
            connection.close()

    threads = [threading.Thread(target=saver), threading.Thread(target=acknowledger)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert outcomes["ack"] == "ok"
    assert outcomes["save"] in {"ok", "conflict"}
    result = GradingResult.objects.filter(version=new_v, question=leaf).first()
    if outcomes["save"] == "ok":
        # Save committed only after acknowledgment made it active, so the
        # acknowledgment timestamp precedes the result's creation.
        sub.refresh_from_db()
        assert sub.pending_replacement is False
        assert result is not None
        assert sub.attempt_acknowledged_at is not None
        assert sub.attempt_acknowledged_at <= result.created_at
    else:
        assert result is None
