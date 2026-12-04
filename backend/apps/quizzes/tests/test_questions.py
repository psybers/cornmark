"""P26-01 quiz question-tree tests: CRUD, nesting, per-type config, publish."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment
from apps.quizzes import services
from apps.quizzes.models import Quiz, QuizQuestion
from config.exceptions import ConflictError

BASE = "/api/v1/courses/{course}/quizzes"


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def course(db: None) -> Course:
    return Course.objects.create(name="Bio 101")


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-q1",
        name="Quiz 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def quiz(course: Course, assignment: Assignment) -> Quiz:
    return services.create_quiz(course=course, assignment=assignment)


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="instructor@example.com", password="pw")


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


def _leaf(quiz: Quiz, title: str = "Q", points: Any = "5", **kwargs: Any) -> QuizQuestion:
    return services.create_question(
        quiz=quiz,
        title=title,
        points=points,
        question_type=kwargs.pop("question_type", QuizQuestion.Type.SHORT_ANSWER),
        expected=kwargs.pop("expected", {"accepted": ["mitochondria"]}),
        **kwargs,
    )


def _questions_url(course: Course, quiz: Quiz) -> str:
    return f"{BASE.format(course=course.pk)}/{quiz.pk}/questions/"


def _question_url(course: Course, quiz: Quiz, question: QuizQuestion) -> str:
    return f"{_questions_url(course, quiz)}{question.pk}/"


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


# --- creation and tree structure ---


def test_create_group_and_nested_leaves(quiz: Quiz) -> None:
    group = services.create_question(quiz=quiz, title="Section A")
    assert group.question_type is None and group.points is None
    child = _leaf(quiz, title="Inner", parent_id=group.id, points="4")
    assert child.parent_id == group.id
    top = _leaf(quiz, title="Top", points="6")
    doc = services.questions_document(quiz)
    # Depth-first flat order: group, its child, then the top-level leaf.
    assert [d["id"] for d in doc] == [group.id, child.id, top.id]
    assert [d["depth"] for d in doc] == [0, 1, 0]
    assert doc[1]["kind"] == "leaf" and doc[0]["kind"] == "group"


def test_create_rejects_parent_under_leaf(quiz: Quiz) -> None:
    leaf = _leaf(quiz)
    with pytest.raises(exceptions.ValidationError):
        services.create_question(quiz=quiz, title="Sub", parent_id=leaf.id)


def test_create_rejects_group_with_leaf_fields(quiz: Quiz) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_question(quiz=quiz, title="Bad", points="5")
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="Bad2",
            points="5",
            question_type=QuizQuestion.Type.ESSAY,
            options=[{"text": "A"}, {"text": "B"}],
        )


def test_positions_dense_and_reorder(quiz: Quiz) -> None:
    _leaf(quiz, title="A", points="4")
    b = _leaf(quiz, title="B", points="3")
    _leaf(quiz, title="C", points="3")
    services.update_question(quiz=quiz, question=b, position=0, position_set=True)
    doc = services.questions_document(quiz)
    assert [d["title"] for d in doc] == ["B", "A", "C"]
    assert [d["position"] for d in doc] == [0, 1, 2]


def test_reparent_moves_subtree_and_blocks_cycles(quiz: Quiz) -> None:
    group = services.create_question(quiz=quiz, title="Group")
    parent_group = services.create_question(quiz=quiz, title="Outer")
    child = _leaf(quiz, title="Kid", parent_id=group.id, points="4")
    # Reparent the whole group under another group.
    services.update_question(quiz=quiz, question=group, parent_id=parent_group.id, parent_set=True)
    group.refresh_from_db()
    assert group.parent_id == parent_group.id
    child.refresh_from_db()
    assert child.parent_id == group.id
    # Cannot nest a group under its own descendant: make 'child' a group first.
    services.update_question(
        quiz=quiz,
        question=child,
        question_type=None,
        question_type_set=True,
        points=None,
        points_set=False,
    )
    with pytest.raises(exceptions.ValidationError):
        services.update_question(
            quiz=quiz, question=parent_group, parent_id=child.id, parent_set=True
        )


def test_leaf_to_group_conversion_clears_fields(quiz: Quiz) -> None:
    leaf = _leaf(quiz, points="5")
    services.update_question(quiz=quiz, question=leaf, question_type=None, question_type_set=True)
    leaf.refresh_from_db()
    assert leaf.question_type is None and leaf.points is None and leaf.expected is None
    # It is now an empty group — a publish blocker until it gets children.


def test_group_to_leaf_requires_full_payload(quiz: Quiz) -> None:
    group = services.create_question(quiz=quiz, title="G")
    with pytest.raises(exceptions.ValidationError):
        services.update_question(
            quiz=quiz,
            question=group,
            question_type=QuizQuestion.Type.ESSAY,
            question_type_set=True,
        )
    services.update_question(
        quiz=quiz,
        question=group,
        question_type=QuizQuestion.Type.ESSAY,
        question_type_set=True,
        points="5",
        points_set=True,
    )
    group.refresh_from_db()
    assert group.question_type == QuizQuestion.Type.ESSAY
    assert group.points == Decimal("5.00")


# --- per-type expected-answer validation ---


def test_short_answer_expected_normalization(quiz: Quiz) -> None:
    q = services.create_question(
        quiz=quiz,
        title="SA",
        points="5",
        question_type=QuizQuestion.Type.SHORT_ANSWER,
        expected={
            "accepted": ["Mitochondria", "mito"],
            "strip_spaces": True,
            "lowercase": True,
            "regex": "^mito(chon)?dria$",
        },
    )
    assert q.expected == {
        "accepted": ["^mitochondria$", "^mito$", "^mito(chon)?dria$"],
        "strip_spaces": True,
        "lowercase": True,
        "regex_enabled": True,
    }


def test_short_answer_regex_enabled_anchors_patterns(quiz: Quiz) -> None:
    q = services.create_question(
        quiz=quiz,
        title="SA regex",
        points="5",
        question_type=QuizQuestion.Type.SHORT_ANSWER,
        expected={
            "accepted": ["foo", "^bar$", "baz|qux", r"\d{3}-\d{4}"],
            "regex_enabled": True,
        },
    )
    assert q.expected == {
        "accepted": ["^foo$", "^bar$", "^(?:baz|qux)$", r"^\d{3}-\d{4}$"],
        "strip_spaces": False,
        "lowercase": False,
        "regex_enabled": True,
    }


def test_short_answer_rejects_empty_expected_and_bad_regex(quiz: Quiz) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="SA",
            points="5",
            question_type=QuizQuestion.Type.SHORT_ANSWER,
            expected={},
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="SA",
            points="5",
            question_type=QuizQuestion.Type.SHORT_ANSWER,
            expected={"regex": "x" * 600},  # over length bound
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="SA",
            points="5",
            question_type=QuizQuestion.Type.SHORT_ANSWER,
            expected={"regex": "([unclosed"},
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="SA",
            points="5",
            question_type=QuizQuestion.Type.SHORT_ANSWER,
            expected={"accepted": [], "regex_enabled": True},
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="SA",
            points="5",
            question_type=QuizQuestion.Type.SHORT_ANSWER,
            expected={"accepted": ["([unclosed"], "regex_enabled": True},
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="SA",
            points="5",
            question_type=QuizQuestion.Type.SHORT_ANSWER,
            expected={"accepted": ["a"], "regex_enabled": True, "regex": "b"},
        )


def test_short_answer_regex_rejects_nested_quantifiers(quiz: Quiz) -> None:
    for expected in (
        {"accepted": ["(a+)+$"], "regex_enabled": True},
        {"accepted": ["ok", r"(\d*)*"], "regex_enabled": True},
        {"regex": "(a+)*$"},
    ):
        with pytest.raises(exceptions.ValidationError):
            services.create_question(
                quiz=quiz,
                title="SA",
                points="5",
                question_type=QuizQuestion.Type.SHORT_ANSWER,
                expected=expected,
            )
    q = services.create_question(
        quiz=quiz,
        title="SA ok",
        points="5",
        question_type=QuizQuestion.Type.SHORT_ANSWER,
        expected={"accepted": ["(ab|cd)+", "colou?r"], "regex_enabled": True},
    )
    assert q.expected == {
        "accepted": ["^(ab|cd)+$", "^colou?r$"],
        "strip_spaces": False,
        "lowercase": False,
        "regex_enabled": True,
    }


def test_numeric_expected(quiz: Quiz) -> None:
    q = services.create_question(
        quiz=quiz,
        title="N",
        points="5",
        question_type=QuizQuestion.Type.NUMERIC,
        expected={"value": "42.5", "tolerance": "0.5"},
    )
    assert q.expected == {"value": "42.5", "tolerance": "0.5"}
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="N2",
            points="5",
            question_type=QuizQuestion.Type.NUMERIC,
            expected={"value": "abc"},
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="N3",
            points="5",
            question_type=QuizQuestion.Type.NUMERIC,
            expected={"value": "1", "tolerance": "-0.1"},
        )


def test_true_false_requires_key(quiz: Quiz) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="TF",
            points="5",
            question_type=QuizQuestion.Type.TRUE_FALSE,
        )
    q = services.create_question(
        quiz=quiz,
        title="TF",
        points="5",
        question_type=QuizQuestion.Type.TRUE_FALSE,
        expected={"answer": True},
    )
    assert q.expected == {"answer": True}


def test_essay_and_file_upload_are_manual_only(quiz: Quiz) -> None:
    for qtype in (QuizQuestion.Type.ESSAY, QuizQuestion.Type.FILE_UPLOAD):
        q = services.create_question(quiz=quiz, title=qtype, points="5", question_type=qtype)
        assert q.expected is None
        with pytest.raises(exceptions.ValidationError):
            services.create_question(
                quiz=quiz,
                title=qtype + "x",
                points="5",
                question_type=qtype,
                expected={"anything": 1},
            )


def test_file_upload_allowed_file_types_default_and_subset(quiz: Quiz) -> None:
    q = services.create_question(
        quiz=quiz, title="Upload", points="5", question_type=QuizQuestion.Type.FILE_UPLOAD
    )
    assert q.allowed_file_types == sorted(services.FILE_UPLOAD_TYPE_CATALOG)

    q2 = services.create_question(
        quiz=quiz,
        title="Upload2",
        points="5",
        question_type=QuizQuestion.Type.FILE_UPLOAD,
        allowed_file_types=["pdf", "png", "pdf"],
    )
    assert q2.allowed_file_types == ["pdf", "png"]


def test_file_upload_allowed_file_types_rejects_invalid(quiz: Quiz) -> None:
    for bad in (["exe"], [], ["pdf", 3], "pdf"):
        with pytest.raises(exceptions.ValidationError):
            services.create_question(
                quiz=quiz,
                title="X",
                points="5",
                question_type=QuizQuestion.Type.FILE_UPLOAD,
                allowed_file_types=bad,
            )
    # Non-file types and groups cannot carry the field.
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="Essay",
            points="5",
            question_type=QuizQuestion.Type.ESSAY,
            allowed_file_types=["pdf"],
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(quiz=quiz, title="Group", allowed_file_types=["pdf"])


def test_file_upload_allowed_file_types_update(quiz: Quiz) -> None:
    q = services.create_question(
        quiz=quiz,
        title="Upload",
        points="5",
        question_type=QuizQuestion.Type.FILE_UPLOAD,
        allowed_file_types=["pdf"],
    )
    # Unrelated leaf edit carries the restriction over.
    services.update_question(quiz=quiz, question=q, title="Renamed", title_set=True)
    q.refresh_from_db()
    assert q.allowed_file_types == ["pdf"]
    # Explicit narrowing/widening.
    services.update_question(
        quiz=quiz,
        question=q,
        allowed_file_types=["csv", "pdf"],
        allowed_file_types_set=True,
    )
    q.refresh_from_db()
    assert q.allowed_file_types == ["csv", "pdf"]
    # null resets to the full catalog.
    services.update_question(
        quiz=quiz, question=q, allowed_file_types=None, allowed_file_types_set=True
    )
    q.refresh_from_db()
    assert q.allowed_file_types == sorted(services.FILE_UPLOAD_TYPE_CATALOG)
    # Type change away clears the field.
    services.update_question(
        quiz=quiz,
        question=q,
        question_type=QuizQuestion.Type.ESSAY,
        question_type_set=True,
    )
    q.refresh_from_db()
    assert q.question_type == QuizQuestion.Type.ESSAY
    assert q.allowed_file_types is None


def test_multiple_choice_modes_and_correct_counts(quiz: Quiz) -> None:
    opts_single = [
        {"text": "A", "is_correct": True},
        {"text": "B", "is_correct": False},
    ]
    q = services.create_question(
        quiz=quiz,
        title="MC1",
        points="5",
        question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
        selection_mode=QuizQuestion.SelectionMode.SINGLE,
        options=opts_single,
    )
    assert len(q.options.all()) == 2
    assert q.options.get(is_correct=True).text == "A"
    # Select-one with two correct options is rejected.
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="MC2",
            points="5",
            question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
            selection_mode=QuizQuestion.SelectionMode.SINGLE,
            options=[
                {"text": "A", "is_correct": True},
                {"text": "B", "is_correct": True},
            ],
        )
    # Select-many needs at least one correct.
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="MC3",
            points="5",
            question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
            selection_mode=QuizQuestion.SelectionMode.MULTI,
            options=[{"text": "A"}, {"text": "B"}],
        )
    # Missing selection_mode rejected; expected rejected (key lives on options).
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="MC4",
            points="5",
            question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
            options=opts_single,
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="MC5",
            points="5",
            question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
            selection_mode=QuizQuestion.SelectionMode.SINGLE,
            options=opts_single,
            expected={"answer": "A"},
        )


def test_randomize_options_multiple_choice_only(quiz: Quiz) -> None:
    mc = services.create_question(
        quiz=quiz,
        title="MC",
        points="5",
        question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
        selection_mode=QuizQuestion.SelectionMode.SINGLE,
        randomize_options=True,
        options=[{"text": "A", "is_correct": True}, {"text": "B"}],
    )
    assert mc.randomize_options is True
    node = next(n for n in services.questions_document(quiz) if n["id"] == mc.id)
    assert node["randomize_options"] is True

    # Non-MC leaves and groups reject the flag.
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="Essay",
            points="5",
            question_type=QuizQuestion.Type.ESSAY,
            randomize_options=True,
        )
    with pytest.raises(exceptions.ValidationError):
        services.create_question(quiz=quiz, title="Group", randomize_options=True)

    # Toggling off via update; a type change away from MC clears it.
    services.update_question(
        quiz=quiz,
        question=mc,
        randomize_options=False,
        randomize_options_set=True,
    )
    mc.refresh_from_db()
    assert mc.randomize_options is False
    services.update_question(
        quiz=quiz,
        question=mc,
        randomize_options=True,
        randomize_options_set=True,
    )
    services.update_question(
        quiz=quiz,
        question=mc,
        question_type=QuizQuestion.Type.ESSAY,
        question_type_set=True,
    )
    mc.refresh_from_db()
    assert mc.question_type == QuizQuestion.Type.ESSAY
    assert mc.randomize_options is False


def test_ordering_and_matching_items(quiz: Quiz) -> None:
    ordering = services.create_question(
        quiz=quiz,
        title="Ord",
        points="5",
        question_type=QuizQuestion.Type.ORDERING,
        options=[{"text": "First"}, {"text": "Second"}, {"text": "Third"}],
    )
    assert [o.text for o in ordering.options.all()] == ["First", "Second", "Third"]
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="Ord2",
            points="5",
            question_type=QuizQuestion.Type.ORDERING,
            options=[{"text": "A", "is_correct": True}, {"text": "B"}],
        )
    matching = services.create_question(
        quiz=quiz,
        title="Match",
        points="5",
        question_type=QuizQuestion.Type.MATCHING,
        match_items=[
            {"left": "Mitochondria", "right": "Powerhouse"},
            {"left": "Nucleus", "right": "Control center"},
        ],
    )
    assert matching.match_items.count() == 2
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="Match2",
            points="5",
            question_type=QuizQuestion.Type.MATCHING,
            match_items=[
                {"left": "A", "right": "X"},
                {"left": "A", "right": "Y"},  # duplicate left
            ],
        )


def test_points_validation(quiz: Quiz) -> None:
    with pytest.raises(exceptions.ValidationError):
        _leaf(quiz, points="5.001")
    with pytest.raises(exceptions.ValidationError):
        _leaf(quiz, points="-1")
    with pytest.raises(exceptions.ValidationError):
        _leaf(quiz, points=None)


def test_expected_revision_conflict(quiz: Quiz) -> None:
    q = _leaf(quiz, title="A", points="4")
    quiz.refresh_from_db()
    rev = quiz.revision
    services.update_question(
        quiz=quiz, question=q, title="B", title_set=True, expected_revision=rev
    )
    with pytest.raises(ConflictError):
        services.update_question(
            quiz=quiz, question=q, title="C", title_set=True, expected_revision=rev
        )


# --- delete ---


def test_delete_leaf_and_subtree_guard(quiz: Quiz) -> None:
    group = services.create_question(quiz=quiz, title="G")
    _leaf(quiz, title="Kid", parent_id=group.id, points="4")
    leaf = _leaf(quiz, title="Solo", points="6")
    with pytest.raises(exceptions.ValidationError):
        services.delete_question(quiz=quiz, question=group)
    removed = services.delete_question(quiz=quiz, question=group, confirm_subtree=True)
    assert removed == 2
    assert not QuizQuestion.objects.filter(quiz=quiz, title="Kid").exists()
    services.delete_question(quiz=quiz, question=leaf)
    assert services.questions_document(quiz) == []


def test_group_with_children_cannot_become_leaf(quiz: Quiz) -> None:
    group = services.create_question(quiz=quiz, title="G")
    _leaf(quiz, title="Kid", parent_id=group.id, points="4")
    with pytest.raises(exceptions.ValidationError):
        services.update_question(
            quiz=quiz,
            question=group,
            question_type=QuizQuestion.Type.ESSAY,
            question_type_set=True,
            points="4",
            points_set=True,
        )
    # Title-only edits on the group still work.
    services.update_question(quiz=quiz, question=group, title="G2", title_set=True)


def test_type_conversion_clears_or_requires_items(quiz: Quiz) -> None:
    # MC -> essay clears option rows without a group detour.
    mc = services.create_question(
        quiz=quiz,
        title="MC",
        points="5",
        question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
        selection_mode=QuizQuestion.SelectionMode.SINGLE,
        options=[{"text": "A", "is_correct": True}, {"text": "B"}],
    )
    services.update_question(
        quiz=quiz,
        question=mc,
        question_type=QuizQuestion.Type.ESSAY,
        question_type_set=True,
    )
    mc.refresh_from_db()
    assert mc.question_type == QuizQuestion.Type.ESSAY
    assert mc.selection_mode is None and mc.expected is None
    assert mc.options.count() == 0

    # Matching -> MC needs a fresh option list (match items clear).
    matching = services.create_question(
        quiz=quiz,
        title="M",
        points="5",
        question_type=QuizQuestion.Type.MATCHING,
        match_items=[
            {"left": "A", "right": "X"},
            {"left": "B", "right": "Y"},
        ],
    )
    with pytest.raises(exceptions.ValidationError):
        services.update_question(
            quiz=quiz,
            question=matching,
            question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
            question_type_set=True,
            selection_mode=QuizQuestion.SelectionMode.SINGLE,
            selection_mode_set=True,
        )
    services.update_question(
        quiz=quiz,
        question=matching,
        question_type=QuizQuestion.Type.MULTIPLE_CHOICE,
        question_type_set=True,
        selection_mode=QuizQuestion.SelectionMode.SINGLE,
        selection_mode_set=True,
        options=[{"text": "A", "is_correct": True}, {"text": "B"}],
        options_set=True,
    )
    matching.refresh_from_db()
    assert matching.match_items.count() == 0
    assert matching.options.count() == 2


def test_publish_rejects_unreachable_cycle(quiz: Quiz) -> None:
    _publishable_quiz(quiz)
    # Craft corrupt state directly: two nodes parented into a cycle.
    a = QuizQuestion.objects.create(
        quiz=quiz,
        title="A",
        position=50,
        parent=None,
        question_type=QuizQuestion.Type.ESSAY,
        points=Decimal("1"),
    )
    b = QuizQuestion.objects.create(
        quiz=quiz,
        title="B",
        position=0,
        parent=a,
        question_type=None,
    )
    a.parent = b
    a.save(update_fields=["parent"])
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_quiz(quiz=quiz)
    assert "not reachable" in str(exc.value)


def test_publish_rejects_leaf_fields_on_group(quiz: Quiz) -> None:
    group = services.create_question(quiz=quiz, title="G")
    _leaf(quiz, title="Kid", parent_id=group.id, points="10")
    # Craft the corrupt state directly (the API now refuses this edit).
    group.question_type = QuizQuestion.Type.ESSAY
    group.points = Decimal("10")
    group.save(update_fields=["question_type", "points"])
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_quiz(quiz=quiz)
    assert "cannot carry leaf fields" in str(exc.value)


def test_publish_rechecks_persisted_leaf_state(quiz: Quiz) -> None:
    # A TF leaf whose stored key is not a boolean must block publish.
    QuizQuestion.objects.create(
        quiz=quiz,
        title="TF",
        points=Decimal("10"),
        question_type=QuizQuestion.Type.TRUE_FALSE,
        expected={"answer": "yes"},
    )
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_quiz(quiz=quiz)
    assert "true or false" in str(exc.value)


def test_points_extreme_value_is_validation_error(quiz: Quiz) -> None:
    with pytest.raises(exceptions.ValidationError):
        _leaf(quiz, points="1e26")


def test_short_answer_flags_must_be_booleans(quiz: Quiz) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            quiz=quiz,
            title="SA",
            points="5",
            question_type=QuizQuestion.Type.SHORT_ANSWER,
            expected={"accepted": ["a"], "lowercase": "false"},
        )


def test_delete_renumbers_siblings(quiz: Quiz) -> None:
    a = _leaf(quiz, title="A", points="3")
    b = _leaf(quiz, title="B", points="3")
    c = _leaf(quiz, title="C", points="4")
    services.delete_question(quiz=quiz, question=b)
    doc = services.questions_document(quiz)
    assert [d["title"] for d in doc] == ["A", "C"]
    assert [d["position"] for d in doc] == [0, 1]
    a.refresh_from_db()
    c.refresh_from_db()
    assert a.position == 0 and c.position == 1


# --- publish lifecycle ---


def _publishable_quiz(quiz: Quiz) -> QuizQuestion:
    """One 10-point short-answer leaf matching assignment.points_possible."""
    return _leaf(quiz, title="Only", points="10")


def test_publish_blockers_reported_together(quiz: Quiz) -> None:
    services.create_question(quiz=quiz, title="Empty group")
    _leaf(quiz, title="A", points="4")
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_quiz(quiz=quiz)
    detail = str(exc.value)
    assert "Empty group" in detail or "empty group" in detail
    assert "10.00" in detail or "does not equal" in detail


def test_publish_allows_manual_grading_types(quiz: Quiz) -> None:
    # Short answer without expected config is manual-graded — publishable.
    _leaf(quiz, title="SA", points="10", expected=None)
    published = services.publish_quiz(quiz=quiz)
    assert published.state == Quiz.State.PUBLISHED


def test_publish_requires_true_false_key(quiz: Quiz) -> None:
    # A TF leaf cannot exist without a key (write-time rule), so craft
    # the invalid state directly to prove publish re-checks it.
    QuizQuestion.objects.create(
        quiz=quiz,
        title="TF",
        points=Decimal("10"),
        question_type=QuizQuestion.Type.TRUE_FALSE,
        expected=None,
    )
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_quiz(quiz=quiz)
    assert "expected answer" in str(exc.value)


def test_publish_and_unpublish_lock_tree(quiz: Quiz) -> None:
    _publishable_quiz(quiz)
    services.publish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    assert quiz.state == Quiz.State.PUBLISHED
    # Published tree is locked.
    with pytest.raises(ConflictError):
        services.create_question(
            quiz=quiz, title="Late", points="1", question_type=QuizQuestion.Type.ESSAY
        )
    # Double publish conflicts; unpublish restores editing.
    with pytest.raises(ConflictError):
        services.publish_quiz(quiz=quiz)
    services.unpublish_quiz(quiz=quiz)
    quiz.refresh_from_db()
    assert quiz.state == Quiz.State.DRAFT
    services.create_question(
        quiz=quiz, title="Late", points="1", question_type=QuizQuestion.Type.ESSAY
    )


def test_publish_success_with_matching_total(quiz: Quiz) -> None:
    group = services.create_question(quiz=quiz, title="Section")
    _leaf(quiz, title="A", points="4", parent_id=group.id)
    _leaf(quiz, title="B", points="6")
    published = services.publish_quiz(quiz=quiz)
    assert published.state == Quiz.State.PUBLISHED
    assert published.revision >= 1


# --- API ---


def test_questions_api_requires_membership(course: Course, quiz: Quiz) -> None:
    outsider = User.objects.create_user(email="out@example.com", password="pw")
    url = _questions_url(course, quiz)
    assert _client(outsider).get(url).status_code == 404
    assert _client(outsider).post(url, {}, content_type="application/json").status_code == 404


def test_questions_api_crud_and_document(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    url = _questions_url(course, quiz)
    empty = client.get(url).json()
    assert empty["questions"] == [] and empty["revision"] == quiz.revision

    resp = client.post(
        url,
        {
            "title": "Section",
            "expected_revision": quiz.revision,
        },
        content_type="application/json",
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["revision"] == quiz.revision + 1
    group_id = body["questions"][0]["id"]
    assert body["questions"][0]["kind"] == "group"

    resp = client.post(
        url,
        {
            "title": "Inner MC",
            "parent_id": group_id,
            "points": "10",
            "question_type": "multiple_choice",
            "selection_mode": "single",
            "options": [
                {"text": "Right", "is_correct": True},
                {"text": "Wrong", "is_correct": False},
            ],
            "expected_revision": body["revision"],
        },
        content_type="application/json",
    )
    assert resp.status_code == 201
    doc = resp.json()
    leaf = doc["questions"][1]
    assert leaf["depth"] == 1 and leaf["parent_id"] == group_id
    assert leaf["options"][0]["is_correct"] is True
    assert leaf["points"] == "10.00"

    # Stale revision conflicts.
    resp = client.patch(
        _question_url(course, quiz, QuizQuestion.objects.get(title="Inner MC")),
        {"title": "Renamed", "expected_revision": 0},
        content_type="application/json",
    )
    assert resp.status_code == 409

    # Publish through the API.
    resp = client.post(
        f"{BASE.format(course=course.pk)}/{quiz.pk}/publish/",
        {"expected_revision": doc["revision"]},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["state"] == "published"

    # Tree locked while published.
    resp = client.post(
        url,
        {"title": "Nope", "question_type": "essay", "points": "1"},
        content_type="application/json",
    )
    assert resp.status_code == 409


def test_questions_api_allowed_file_types(
    course: Course, members: None, instructor: User, quiz: Quiz
) -> None:
    client = _client(instructor)
    url = _questions_url(course, quiz)
    resp = client.post(
        url,
        {
            "title": "Upload",
            "points": "10",
            "question_type": "file_upload",
            "allowed_file_types": ["pdf", "png"],
        },
        content_type="application/json",
    )
    assert resp.status_code == 201
    node = resp.json()["questions"][0]
    assert node["allowed_file_types"] == ["pdf", "png"]
    question = QuizQuestion.objects.get(quiz=quiz)

    # PATCH narrows further; an unsupported token is rejected.
    bad = client.patch(
        _question_url(course, quiz, question),
        {"allowed_file_types": ["pdf", "exe"]},
        content_type="application/json",
    )
    assert bad.status_code == 400
    rev = resp.json()["revision"]
    ok = client.patch(
        _question_url(course, quiz, question),
        {"allowed_file_types": ["pdf"], "expected_revision": rev},
        content_type="application/json",
    )
    assert ok.status_code == 200
    assert ok.json()["questions"][0]["allowed_file_types"] == ["pdf"]


def test_questions_api_delete(course: Course, members: None, instructor: User, quiz: Quiz) -> None:
    client = _client(instructor)
    url = _questions_url(course, quiz)
    resp = client.post(
        url,
        {"title": "Solo", "question_type": "essay", "points": "10"},
        content_type="application/json",
    )
    assert resp.status_code == 201
    node = QuizQuestion.objects.get(quiz=quiz)
    rev = resp.json()["revision"]
    resp = client.delete(
        f"{_question_url(course, quiz, node)}?expected_revision={rev}",
    )
    assert resp.status_code == 200
    assert resp.json()["questions"] == []
    assert not QuizQuestion.objects.filter(pk=node.pk).exists()
