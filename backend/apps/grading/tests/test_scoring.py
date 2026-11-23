"""P06-01 scoring tests: Decimal math, bounds, item ownership, result states."""

import json
from decimal import Decimal
from typing import Any

import pytest
from django.db import IntegrityError, transaction
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question, RubricEntry
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import GradingResult, GradingResultEntry, GradingResultItem
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)

BASE = "/api/v1/courses/{course}/assignments/{assignment}/grading/score-preview/"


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


def _item(
    question: Question,
    points: str,
    position: int,
    title: str = "Item",
    kind: str = RubricEntry.Kind.ITEM,
) -> RubricEntry:
    return outline_services.create_rubric_entry(
        question=question,
        kind=kind,
        title=title,
        points=Decimal(points) if kind == RubricEntry.Kind.ITEM else None,
        position=position,
    )


def _preview_url(course: Course, assignment: Assignment) -> str:
    return BASE.format(course=course.pk, assignment=assignment.pk)


def _json(client: Client, url: str, payload: dict[str, Any]) -> Any:
    return client.generic("POST", url, data=json.dumps(payload), content_type="application/json")


# --- additive / deductive mode math (TESTING.md scoring table) ---


def test_additive_empty_selection_scores_zero(leaf: Question) -> None:
    result = services.compute_score(leaf)
    assert result.score == Decimal("0.00")
    assert result.scoring_mode == "additive"


def test_additive_selected_items_sum(leaf: Question) -> None:
    a = _item(leaf, "2.00", 0)
    b = _item(leaf, "3.00", 1)
    result = services.compute_score(leaf, selected_item_ids=[a.pk, b.pk])
    assert result.score == Decimal("5.00")
    assert result.items_total == Decimal("5.00")
    assert result.selected_item_ids == (a.pk, b.pk)


def test_additive_over_max_clamps_by_default(leaf: Question) -> None:
    a = _item(leaf, "7.00", 0)
    b = _item(leaf, "5.00", 1)
    result = services.compute_score(leaf, selected_item_ids=[a.pk, b.pk])
    assert result.score == Decimal("10.00")


def test_additive_over_max_policy_allows_excess(assignment: Assignment) -> None:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    outline_services.update_rubric_config(question=leaf, allow_over_max=True)
    a = _item(leaf, "7.00", 0)
    b = _item(leaf, "5.00", 1)
    result = services.compute_score(leaf, selected_item_ids=[a.pk, b.pk])
    assert result.score == Decimal("12.00")


def test_deductive_empty_selection_scores_max(assignment: Assignment) -> None:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    outline_services.update_rubric_config(
        question=leaf, scoring_mode="deductive", scoring_mode_set=True
    )
    assert services.compute_score(leaf).score == Decimal("10.00")


def test_deductive_penalties_plus_adjustment(assignment: Assignment) -> None:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    outline_services.update_rubric_config(
        question=leaf, scoring_mode="deductive", scoring_mode_set=True
    )
    a = _item(leaf, "-2.00", 0)
    b = _item(leaf, "-1.00", 1)
    result = services.compute_score(leaf, selected_item_ids=[a.pk, b.pk], adjustment="0.50")
    assert result.score == Decimal("7.50")


def test_deductive_over_penalty_clamps_to_zero(assignment: Assignment) -> None:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    outline_services.update_rubric_config(
        question=leaf, scoring_mode="deductive", scoring_mode_set=True
    )
    a = _item(leaf, "-12.00", 0)
    assert services.compute_score(leaf, selected_item_ids=[a.pk]).score == Decimal("0.00")


def test_allow_negative_policy(assignment: Assignment) -> None:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    outline_services.update_rubric_config(
        question=leaf,
        scoring_mode="deductive",
        scoring_mode_set=True,
        allow_negative=True,
    )
    a = _item(leaf, "-12.00", 0)
    assert services.compute_score(leaf, selected_item_ids=[a.pk]).score == Decimal("-2.00")


# --- manual mode ---


def _manual_leaf(assignment: Assignment, base: str = "5.00") -> Question:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    outline_services.update_rubric_config(
        question=leaf,
        scoring_mode="manual",
        scoring_mode_set=True,
        manual_base=Decimal(base),
        manual_base_set=True,
    )
    return leaf


def test_manual_uses_configured_base(assignment: Assignment) -> None:
    leaf = _manual_leaf(assignment, "5.00")
    assert services.compute_score(leaf).score == Decimal("5.00")


def test_manual_zero_is_a_valid_score(assignment: Assignment) -> None:
    leaf = _manual_leaf(assignment, "0.00")
    result = services.compute_score(leaf)
    assert result.score == Decimal("0.00")


def test_manual_score_overrides_base(assignment: Assignment) -> None:
    leaf = _manual_leaf(assignment, "5.00")
    result = services.compute_score(leaf, manual_score="3.25", adjustment="0.25")
    assert result.score == Decimal("3.50")


def test_manual_score_bounds(assignment: Assignment) -> None:
    leaf = _manual_leaf(assignment, "5.00")
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, manual_score="-1.00")
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, manual_score="11.00")
    outline_services.update_rubric_config(
        question=leaf,
        allow_negative=True,
        allow_over_max=True,
    )
    assert services.compute_score(leaf, manual_score="-1.00").score == Decimal("-1.00")
    assert services.compute_score(leaf, manual_score="12.00").score == Decimal("12.00")


def test_manual_rejects_item_selection(assignment: Assignment) -> None:
    leaf = _manual_leaf(assignment)
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, selected_item_ids=[999])


def test_manual_requires_base_or_score(assignment: Assignment) -> None:
    leaf = outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )
    # The config service forbids base-less manual mode; simulate a corrupt
    # row directly — scoring must still fail loudly rather than guess.
    Question.objects.filter(pk=leaf.pk).update(scoring_mode="manual")
    leaf.refresh_from_db()
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf)


# --- input validation ---


@pytest.mark.parametrize("bad", ["1.235", "abc", "nan", "inf", "1E+30", 1.5, True])
def test_rejects_malformed_or_overprecise_adjustment(leaf: Question, bad: Any) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, adjustment=bad)


def test_rejects_overprecise_manual_score(assignment: Assignment) -> None:
    leaf = _manual_leaf(assignment)
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, manual_score="1.235")


def test_round_score_half_up() -> None:
    assert services._round_score(Decimal("1.235")) == Decimal("1.24")
    assert services._round_score(Decimal("1.225")) == Decimal("1.23")
    assert services._round_score(Decimal("2.675")) == Decimal("2.68")


# --- item ownership / kind / mode consistency ---


def test_rejects_unknown_and_foreign_items(leaf: Question, assignment: Assignment) -> None:
    other = outline_services.create_question(
        assignment=assignment, title="Q2", points=Decimal("5.00")
    )
    foreign = _item(other, "1.00", 0)
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, selected_item_ids=[999999])
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, selected_item_ids=[foreign.pk])


def test_rejects_group_selection(leaf: Question) -> None:
    group = _item(leaf, "0", 0, title="Group", kind=RubricEntry.Kind.GROUP)
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, selected_item_ids=[group.pk])


def test_rejects_sign_mode_mismatch_on_stored_rows(leaf: Question) -> None:
    # Rubric config forbids this at write time; scoring must still refuse
    # a corrupt row rather than trust it.
    bad = RubricEntry.objects.create(
        question=leaf,
        kind=RubricEntry.Kind.ITEM,
        title="Bad",
        points=Decimal("-1.00"),
        position=99,
    )
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, selected_item_ids=[bad.pk])


def test_rejects_manual_score_on_rubric_modes(leaf: Question) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(leaf, manual_score="1.00")


def test_rejects_non_leaf_and_unpointed(assignment: Assignment) -> None:
    parent = outline_services.create_question(assignment=assignment, title="P")
    outline_services.create_question(
        assignment=assignment, title="Child", points=Decimal("4.00"), parent_id=parent.pk
    )
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(parent)
    unpointed = outline_services.create_question(assignment=assignment, title="U")
    with pytest.raises(exceptions.ValidationError):
        services.compute_score(unpointed)


# --- result states and persistence shape (P06-01 models) ---


@pytest.fixture
def version(instructor: User, course: Course, assignment: Assignment) -> SubmissionVersion:
    connection = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url="fake://lms"
    )
    student = Student.objects.create(
        connection=connection, provider_user_id="u1", name="Sam Student"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    submission = Submission.objects.create(assignment=assignment, enrollment=enrollment)
    return SubmissionVersion.objects.create(
        submission=submission, attempt=1, provider_submission_id="sub-1"
    )


def test_graded_zero_is_distinct_from_draft(version: SubmissionVersion, leaf: Question) -> None:
    other_leaf = outline_services.create_question(
        assignment=leaf.assignment, title="Q2", points=Decimal("5.00")
    )
    graded = GradingResult.objects.create(
        version=version,
        question=leaf,
        status=GradingResult.Status.GRADED,
        score=Decimal("0.00"),
        graded_at=leaf.created_at,
    )
    draft = GradingResult.objects.create(
        version=version,
        question=other_leaf,
        status=GradingResult.Status.DRAFT,
        score=Decimal("0.00"),
    )
    # Same numeric score on sibling leaves, different states — the state
    # field, not the score value, carries the graded/draft distinction.
    assert graded.status == "graded" and graded.score == Decimal("0.00")
    assert draft.status == "draft" and draft.score == Decimal("0.00")


def test_result_unique_per_version_question(
    version: SubmissionVersion, leaf: Question, assignment: Assignment
) -> None:
    other_leaf = outline_services.create_question(
        assignment=assignment, title="Q2", points=Decimal("5.00")
    )
    GradingResult.objects.create(version=version, question=leaf, score=Decimal("1.00"))
    with pytest.raises(IntegrityError), transaction.atomic():
        GradingResult.objects.create(version=version, question=leaf, score=Decimal("2.00"))
    # A different question on the same version is independent.
    GradingResult.objects.create(version=version, question=other_leaf, score=Decimal("2.00"))
    assert GradingResult.objects.filter(version=version).count() == 2


def test_result_item_and_entry_models(version: SubmissionVersion, leaf: Question) -> None:
    entry = _item(leaf, "2.00", 0)
    result = GradingResult.objects.create(version=version, question=leaf, score=Decimal("2.00"))
    GradingResultItem.objects.create(result=result, entry=entry)
    assert list(result.selected_items.all()) == [entry]
    audit = GradingResultEntry.objects.create(
        result=result,
        actor=None,
        revision=0,
        before=None,
        after={"score": "2.00", "status": "graded"},
    )
    assert audit.result_id == result.pk and audit.revision == 0


# --- API: score preview ---


def test_api_preview_returns_decimal_strings(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    members: None,
) -> None:
    a = _item(leaf, "2.00", 0)
    client.force_login(User.objects.get(email="instructor@example.com"))
    resp = _json(
        client,
        _preview_url(course, assignment),
        {"question_id": leaf.pk, "selected_item_ids": [a.pk], "adjustment": "0.50"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"score": "2.50", "max_points": "10.00", "scoring_mode": "additive"}
    assert isinstance(body["score"], str)


def test_api_preview_ta_member_allowed(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    members: None,
) -> None:
    client.force_login(User.objects.get(email="ta@example.com"))
    resp = _json(client, _preview_url(course, assignment), {"question_id": leaf.pk})
    assert resp.status_code == 200
    assert resp.json()["score"] == "0.00"


def test_api_preview_authz(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    members: None,
    outsider: User,
) -> None:
    client.force_login(User.objects.get(email="outsider@example.com"))
    assert (
        _json(client, _preview_url(course, assignment), {"question_id": leaf.pk}).status_code == 404
    )
    anon = Client()
    assert (
        _json(anon, _preview_url(course, assignment), {"question_id": leaf.pk}).status_code == 401
    )


def test_api_preview_validation_errors(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    members: None,
) -> None:
    client.force_login(User.objects.get(email="instructor@example.com"))
    url = _preview_url(course, assignment)
    # >2dp input rejected, not rounded
    resp = _json(client, url, {"question_id": leaf.pk, "adjustment": "0.001"})
    assert resp.status_code == 400
    # Client-supplied scores and other unknown fields are rejected, not ignored
    resp = _json(client, url, {"question_id": leaf.pk, "score": "999.99"})
    assert resp.status_code == 400
    assert "score" in resp.json()["field_errors"]
    # Unknown item id
    resp = _json(client, url, {"question_id": leaf.pk, "selected_item_ids": [424242]})
    assert resp.status_code == 400
    # Question outside this assignment → 404
    other_course = Course.objects.create(name="Other")
    other_assignment = Assignment.objects.create(
        course=other_course,
        external_assignment_id="x",
        name="X",
        points_possible=Decimal("1"),
    )
    foreign_leaf = outline_services.create_question(
        assignment=other_assignment, title="F", points=Decimal("1.00")
    )
    resp = _json(client, url, {"question_id": foreign_leaf.pk})
    assert resp.status_code == 404
