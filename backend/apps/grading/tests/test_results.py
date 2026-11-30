"""P06-02 save tests: CAS revisions, atomic audit, status flow, concurrency."""

import json
import threading
from decimal import Decimal
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import GradingResult, GradingResultEntry
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)
from config.exceptions import ConflictError

RESULTS_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/results/"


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
def version(instructor: User, course: Course, assignment: Assignment) -> SubmissionVersion:
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://lms")
    student = Student.objects.create(connection=conn, provider_user_id="u1", name="Sam Student")
    enrollment = Enrollment.objects.create(course=course, student=student)
    submission = Submission.objects.create(
        assignment=assignment,
        enrollment=enrollment,
        state=Submission.State.SUBMITTED,
    )
    return SubmissionVersion.objects.create(
        submission=submission, attempt=1, provider_submission_id="sub-1"
    )


def _publish(assignment: Assignment, instructor: User, leaf: Question) -> None:
    """Publish a valid outline: leaf needs points + >=1 rubric item."""
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Part", points=Decimal("2.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)


def _create(version: SubmissionVersion, leaf: Question, actor: User, **kw: Any) -> GradingResult:
    return services.create_result(version=version, question=leaf, actor=actor, **kw)


# --- create / update / CAS ---


def test_create_result_persists_score_and_audit(
    version: SubmissionVersion, leaf: Question, instructor: User, assignment: Assignment
) -> None:
    _publish(assignment, instructor, leaf)
    entry = leaf.rubric_entries.get()
    result = _create(version, leaf, instructor, selected_item_ids=[entry.pk], adjustment="0.50")
    assert result.revision == 1
    assert result.score == Decimal("2.50")
    assert result.status == "graded" and result.graded_at is not None
    assert result.first_grader == instructor and result.last_grader == instructor
    audit = GradingResultEntry.objects.get(result=result)
    assert audit.revision == 1 and audit.before is None
    assert audit.after is not None
    assert audit.after["score"] == "2.50" and audit.after["status"] == "graded"
    assignment.refresh_from_db()
    assert assignment.grading_started_at is not None


def test_create_requires_published_outline(
    version: SubmissionVersion, leaf: Question, instructor: User
) -> None:
    with pytest.raises(ConflictError):
        _create(version, leaf, instructor)
    assert not GradingResult.objects.exists()


def test_duplicate_create_conflicts(
    version: SubmissionVersion, leaf: Question, instructor: User, assignment: Assignment
) -> None:
    _publish(assignment, instructor, leaf)
    _create(version, leaf, instructor)
    with pytest.raises(ConflictError):
        _create(version, leaf, instructor)
    assert GradingResult.objects.count() == 1


def test_update_cas_and_audit_chain(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    ta: User,
    assignment: Assignment,
) -> None:
    _publish(assignment, instructor, leaf)
    result = _create(version, leaf, instructor)
    updated = services.update_result(
        result=result, actor=ta, expected_revision=1, comment="mostly right"
    )
    assert updated.revision == 2 and updated.comment == "mostly right"
    assert updated.last_grader == ta and updated.first_grader == instructor
    entries = list(GradingResultEntry.objects.filter(result=result).order_by("revision"))
    assert [e.revision for e in entries] == [1, 2]
    assert entries[1].before is not None and entries[1].after is not None
    assert entries[1].before["revision"] == 1
    assert entries[1].after["revision"] == 2


def test_stale_revision_conflicts_without_writes(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    ta: User,
    assignment: Assignment,
) -> None:
    _publish(assignment, instructor, leaf)
    result = _create(version, leaf, instructor)
    services.update_result(result=result, actor=instructor, expected_revision=1)
    with pytest.raises(ConflictError) as excinfo:
        services.update_result(result=result, actor=ta, expected_revision=1, comment="stale")
    assert excinfo.value.payload is not None
    assert excinfo.value.payload["result"]["revision"] == 2
    result.refresh_from_db()
    assert result.revision == 2 and result.comment == ""
    assert GradingResultEntry.objects.filter(result=result).count() == 2


def test_different_questions_save_independently(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    ta: User,
    assignment: Assignment,
) -> None:
    other = outline_services.create_question(
        assignment=assignment, title="Q2", points=Decimal("0.00")
    )
    # points must sum to LMS max for publish; give Q2 zero-point leaf? Use
    # manual mode instead so no items needed and total stays 10.
    outline_services.update_rubric_config(
        question=other,
        scoring_mode="manual",
        scoring_mode_set=True,
        manual_base=Decimal("0.00"),
        manual_base_set=True,
    )
    _publish(assignment, instructor, leaf)
    r1 = _create(version, leaf, instructor)
    r2 = _create(version, other, ta)
    assert r1.pk != r2.pk and r2.score == Decimal("0.00")


# --- status: graded on save ---


def test_edits_preserve_graded_status_and_graded_at(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    ta: User,
    assignment: Assignment,
) -> None:
    _publish(assignment, instructor, leaf)
    result = _create(version, leaf, instructor)
    assert result.status == "graded" and result.graded_at is not None
    graded_at = result.graded_at
    updated = services.update_result(result=result, actor=ta, expected_revision=1, comment="note")
    assert updated.status == "graded" and updated.graded_at == graded_at


# --- partial updates / manual score clearing ---


def test_partial_update_keeps_unset_fields(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    assignment: Assignment,
) -> None:
    _publish(assignment, instructor, leaf)
    entry = leaf.rubric_entries.get()
    result = _create(version, leaf, instructor, selected_item_ids=[entry.pk], comment="v1")
    updated = services.update_result(
        result=result, actor=instructor, expected_revision=1, adjustment="1.00"
    )
    assert updated.adjustment == Decimal("1.00")
    assert updated.comment == "v1"
    assert list(updated.selected_items.values_list("pk", flat=True)) == [entry.pk]


def test_manual_score_explicit_null_clears_override(
    version: SubmissionVersion, instructor: User, assignment: Assignment
) -> None:
    """``manual_score=None`` is distinct from an absent field: it clears
    a stored override back to the leaf's configured manual base, while
    omitting the field preserves it."""
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    outline_services.update_rubric_config(
        question=leaf,
        scoring_mode="manual",
        scoring_mode_set=True,
        manual_base=Decimal("5.00"),
        manual_base_set=True,
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)

    result = services.create_result(
        version=version, question=leaf, actor=instructor, manual_score="3.00"
    )
    assert result.score == Decimal("3.00")

    kept = services.update_result(
        result=result, actor=instructor, expected_revision=result.revision, comment="note"
    )
    assert kept.manual_score == Decimal("3.00")
    assert kept.score == Decimal("3.00")

    cleared = services.update_result(
        result=kept, actor=instructor, expected_revision=kept.revision, manual_score=None
    )
    assert cleared.manual_score is None
    assert cleared.score == Decimal("5.00")


def test_selection_replacement(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    assignment: Assignment,
) -> None:
    entry = outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Part", points=Decimal("2.00")
    )
    extra = outline_services.create_rubric_entry(
        question=leaf, kind="item", title="More", points=Decimal("1.00"), position=1
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    result = _create(version, leaf, instructor, selected_item_ids=[entry.pk])
    updated = services.update_result(
        result=result,
        actor=instructor,
        expected_revision=1,
        selected_item_ids=[extra.pk],
    )
    assert updated.score == Decimal("1.00")
    assert list(updated.selected_items.values_list("pk", flat=True)) == [extra.pk]


def test_first_save_locks_publication(
    version: SubmissionVersion, leaf: Question, instructor: User, assignment: Assignment
) -> None:
    _publish(assignment, instructor, leaf)
    _create(version, leaf, instructor)
    with pytest.raises(ConflictError):
        outline_services.unpublish_outline(assignment=assignment)
    with pytest.raises(ConflictError):
        outline_services.publish_outline(assignment=assignment, actor=instructor)


def test_failed_save_rolls_back_everything(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    assignment: Assignment,
) -> None:
    _publish(assignment, instructor, leaf)
    with pytest.raises(exceptions.ValidationError):
        _create(version, leaf, instructor, selected_item_ids=[424242])
    assert not GradingResult.objects.exists()
    assert not GradingResultEntry.objects.exists()
    assignment.refresh_from_db()
    # No result was persisted, so the marker stays unset.
    assert assignment.grading_started_at is None


# --- PostgreSQL concurrency proofs (independent connections) ---


@pytest.mark.django_db(transaction=True)
def test_concurrent_same_revision_writes_one_conflicts(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    assignment: Assignment,
) -> None:
    _publish(assignment, instructor, leaf)
    result = _create(version, leaf, instructor)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def writer(comment: str) -> None:
        try:
            barrier.wait(timeout=10)
            services.update_result(
                result=result,
                actor=instructor,
                expected_revision=1,
                comment=comment,
            )
            outcomes.append("ok")
        except ConflictError:
            outcomes.append("conflict")
        finally:
            connection.close()

    threads = [threading.Thread(target=writer, args=(f"w{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(outcomes) == ["conflict", "ok"]
    result.refresh_from_db()
    assert result.revision == 2
    assert GradingResultEntry.objects.filter(result=result).count() == 2


@pytest.mark.django_db(transaction=True)
def test_concurrent_first_create_one_wins(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    assignment: Assignment,
) -> None:
    _publish(assignment, instructor, leaf)
    # Simulate the race window: both callers pass the existence check
    # before either commits. The unique constraint + atomic block decide.
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def creator() -> None:
        try:
            barrier.wait(timeout=10)
            services.create_result(version=version, question=leaf, actor=instructor)
            outcomes.append("ok")
        except ConflictError:
            outcomes.append("conflict")
        finally:
            connection.close()

    threads = [threading.Thread(target=creator) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(outcomes) == ["conflict", "ok"]
    assert GradingResult.objects.filter(version=version, question=leaf).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_different_questions_both_succeed(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    assignment: Assignment,
    ta: User,
) -> None:
    other = outline_services.create_question(
        assignment=assignment, title="Q2", points=Decimal("0.00")
    )
    outline_services.update_rubric_config(
        question=other,
        scoring_mode="manual",
        scoring_mode_set=True,
        manual_base=Decimal("0.00"),
        manual_base_set=True,
    )
    _publish(assignment, instructor, leaf)
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def creator(q: Question, actor: User) -> None:
        try:
            barrier.wait(timeout=10)
            services.create_result(version=version, question=q, actor=actor)
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(f"err:{exc}")
        finally:
            connection.close()

    threads = [
        threading.Thread(target=creator, args=(leaf, instructor)),
        threading.Thread(target=creator, args=(other, ta)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert outcomes == ["ok", "ok"]
    assert GradingResult.objects.filter(version=version).count() == 2


# --- API ---


def _url(course: Course, assignment: Assignment) -> str:
    return RESULTS_URL.format(course=course.pk, assignment=assignment.pk)


def _json(client: Client, method: str, url: str, payload: dict[str, Any]) -> Any:
    return client.generic(method, url, data=json.dumps(payload), content_type="application/json")


@pytest.fixture
def published(assignment: Assignment, leaf: Question, instructor: User) -> Question:
    _publish(assignment, instructor, leaf)
    return leaf


def test_api_create_and_patch(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    published: Question,
    members: None,
) -> None:
    client.force_login(User.objects.get(email="instructor@example.com"))
    entry = published.rubric_entries.get()
    resp = _json(
        client,
        "POST",
        _url(course, assignment),
        {
            "expected_revision": 0,
            "submission_version_id": version.pk,
            "question_id": published.pk,
            "selected_item_ids": [entry.pk],
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["score"] == "2.00" and body["status"] == "graded"
    assert body["graded_at"] is not None
    assert body["revision"] == 1 and isinstance(body["score"], str)
    result_id = body["id"]

    patch = _json(
        client,
        "PATCH",
        f"{_url(course, assignment)}{result_id}/",
        {
            "expected_revision": 1,
            "adjustment": "0.50",
        },
    )
    assert patch.status_code == 200
    assert patch.json()["revision"] == 2
    assert patch.json()["status"] == "graded" and patch.json()["score"] == "2.50"


def test_api_stale_revision_409(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    published: Question,
    members: None,
) -> None:
    client.force_login(User.objects.get(email="instructor@example.com"))
    resp = _json(
        client,
        "POST",
        _url(course, assignment),
        {
            "expected_revision": 0,
            "submission_version_id": version.pk,
            "question_id": published.pk,
        },
    )
    rid = resp.json()["id"]
    _json(client, "PATCH", f"{_url(course, assignment)}{rid}/", {"expected_revision": 1})
    stale = _json(
        client,
        "PATCH",
        f"{_url(course, assignment)}{rid}/",
        {
            "expected_revision": 1,
            "comment": "stale",
        },
    )
    assert stale.status_code == 409
    # PLAN.md: the conflict returns the current authorized result/revision.
    body = stale.json()
    assert body["code"] == "conflict"
    assert body["result"]["id"] == rid
    assert body["result"]["revision"] == 2
    assert body["result"]["comment"] == ""


def test_api_authz_and_validation(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    published: Question,
    members: None,
    outsider: User,
) -> None:
    # TA member can grade.
    client.force_login(User.objects.get(email="ta@example.com"))
    resp = _json(
        client,
        "POST",
        _url(course, assignment),
        {
            "expected_revision": 0,
            "submission_version_id": version.pk,
            "question_id": published.pk,
        },
    )
    assert resp.status_code == 201

    client.force_login(User.objects.get(email="outsider@example.com"))
    assert (
        _json(
            client,
            "POST",
            _url(course, assignment),
            {
                "expected_revision": 0,
                "submission_version_id": version.pk,
                "question_id": published.pk,
            },
        ).status_code
        == 404
    )

    client.force_login(User.objects.get(email="instructor@example.com"))
    # Unknown field rejected (incl. client score).
    assert (
        _json(
            client,
            "POST",
            _url(course, assignment),
            {
                "expected_revision": 0,
                "submission_version_id": version.pk,
                "question_id": published.pk,
                "score": "9.99",
            },
        ).status_code
        == 400
    )
    # expected_revision must be 0 on create.
    assert (
        _json(
            client,
            "POST",
            _url(course, assignment),
            {
                "expected_revision": 5,
                "submission_version_id": version.pk,
                "question_id": published.pk,
            },
        ).status_code
        == 400
    )
    # Duplicate create → 409 carrying the current result.
    dup = _json(
        client,
        "POST",
        _url(course, assignment),
        {
            "expected_revision": 0,
            "submission_version_id": version.pk,
            "question_id": published.pk,
        },
    )
    assert dup.status_code == 409
    assert dup.json()["result"]["revision"] == 1


@pytest.mark.django_db(transaction=True)
def test_first_save_races_unpublish_serializes(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    assignment: Assignment,
) -> None:
    """First save vs unpublish on independent connections (TESTING.md).

    Both operations take the same assignment row lock, so exactly one
    wins: either the save commits and unpublish sees grading_started_at
    (409), or unpublish commits and the save sees no published outline
    (409). The final state must be consistent — never a saved result on
    an unpublished outline.
    """
    from apps.assignments.models import OutlinePublication

    _publish(assignment, instructor, leaf)
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def saver() -> None:
        try:
            barrier.wait(timeout=10)
            services.create_result(version=version, question=leaf, actor=instructor)
            outcomes["save"] = "ok"
        except ConflictError:
            outcomes["save"] = "conflict"
        finally:
            connection.close()

    def unpublisher() -> None:
        try:
            barrier.wait(timeout=10)
            outline_services.unpublish_outline(assignment=assignment)
            outcomes["unpublish"] = "ok"
        except ConflictError:
            outcomes["unpublish"] = "conflict"
        finally:
            connection.close()

    threads = [
        threading.Thread(target=saver),
        threading.Thread(target=unpublisher),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(outcomes.values()) == ["conflict", "ok"]
    published = OutlinePublication.objects.filter(assignment=assignment).exists()
    saved = GradingResult.objects.filter(version=version, question=leaf).exists()
    assignment.refresh_from_db()
    if outcomes["save"] == "ok":
        # Save won: result persisted, publication intact, marker set.
        assert published and saved
        assert assignment.grading_started_at is not None
        assert (
            GradingResultEntry.objects.filter(
                result__version=version, result__question=leaf
            ).count()
            == 1
        )
    else:
        # Unpublish won: no result, no publication, marker unset.
        assert not published and not saved
        assert assignment.grading_started_at is None
        assert not GradingResultEntry.objects.exists()


def test_rubric_amendments_do_not_change_saved_scores(
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    assignment: Assignment,
) -> None:
    """ADR 0066: post-grading rubric amendments are score-neutral —
    adding entries and renaming/reordering cannot alter a saved result."""
    _publish(assignment, instructor, leaf)
    entry = leaf.rubric_entries.get()
    result = _create(version, leaf, instructor, selected_item_ids=[entry.pk])
    score = result.score
    grading_revision = Assignment.objects.get(pk=assignment.pk).grading_revision

    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Late item", points=Decimal("1.00")
    )
    outline_services.update_rubric_entry(
        entry=entry, title="Renamed", description="clarified", position=0, position_set=True
    )

    result.refresh_from_db()
    assert result.score == score
    assert list(result.selected_items.values_list("pk", flat=True)) == [entry.pk]
    assert Assignment.objects.get(pk=assignment.pk).grading_revision == grading_revision
