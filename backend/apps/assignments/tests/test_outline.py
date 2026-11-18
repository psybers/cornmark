"""P04-01 outline tests: service invariants and API authorization."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment

BASE = "/api/v1/courses/{course}/assignments/{assignment}/outline"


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
        external_assignment_id="ext-a1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def other_assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-a2",
        name="Exam 2",
        points_possible=Decimal("5"),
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
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


def _url(course: Course, assignment: Assignment) -> str:
    return BASE.format(course=course.pk, assignment=assignment.pk) + "/"


def _tree(assignment: Assignment) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    return services.outline_document(assignment)


def _kids(nodes: list[dict[str, Any]], parent_id: int | None) -> list[dict[str, Any]]:
    return [n for n in nodes if n["parent_id"] == parent_id]


# --- service: tree structure, positions, derived totals ---


def test_create_nested_outline_derives_parent_totals(
    assignment: Assignment,
) -> None:
    section = services.create_question(assignment=assignment, title="Section A")
    q1 = services.create_question(
        assignment=assignment, title="Q1", points=Decimal("4.00"), parent_id=section.id
    )
    q2 = services.create_question(
        assignment=assignment, title="Q2", points=Decimal("6.50"), parent_id=section.id
    )
    services.create_question(assignment=assignment, title="Q3", points=Decimal("3.00"))

    tree, summary = _tree(assignment)
    assert summary["leaf_total"] == "13.50"
    assert summary["leaf_count"] == 3
    assert summary["question_count"] == 4
    assert summary["points_possible"] == "10.00"
    assert summary["points_match"] is False

    assert len(tree) == 4
    parent = next(n for n in tree if n["id"] == section.id)
    assert parent["points"] is None
    assert parent["total_points"] == "10.50"
    assert parent["descendant_count"] == 2
    assert parent["depth"] == 0
    assert [c["id"] for c in _kids(tree, section.id)] == [q1.id, q2.id]
    assert all(c["depth"] == 1 for c in _kids(tree, section.id))
    leaf = next(n for n in tree if n["title"] == "Q3")
    assert leaf["total_points"] == "3.00"
    assert leaf["descendant_count"] == 0


def test_child_under_points_parent_rejected(assignment: Assignment) -> None:
    node = services.create_question(assignment=assignment, title="Was leaf", points=Decimal("5.00"))
    with pytest.raises(exceptions.ValidationError):
        services.create_question(assignment=assignment, title="Child", parent_id=node.id)
    # Clearing points explicitly allows nesting; nothing is discarded.
    services.update_question(question=node, points=None, points_set=True)
    services.create_question(
        assignment=assignment, title="Child", points=Decimal("2.00"), parent_id=node.id
    )
    node.refresh_from_db()
    assert node.points is None
    _, summary = _tree(assignment)
    assert summary["leaf_total"] == "2.00"


def test_positions_dense_and_insert_order(assignment: Assignment) -> None:
    services.create_question(assignment=assignment, title="A")
    services.create_question(assignment=assignment, title="B")
    c = services.create_question(assignment=assignment, title="C", position=1)

    tree, _ = _tree(assignment)
    assert [n["title"] for n in tree] == ["A", "C", "B"]
    assert [n["position"] for n in tree] == [0, 1, 2]

    # Delete the middle node; remaining positions renumber densely.
    services.delete_question(question=c)
    tree, _ = _tree(assignment)
    assert [(n["title"], n["position"]) for n in tree] == [("A", 0), ("B", 1)]


def test_reparent_moves_subtree_and_renumbers(assignment: Assignment) -> None:
    p1 = services.create_question(assignment=assignment, title="P1")
    p2 = services.create_question(assignment=assignment, title="P2")
    child = services.create_question(assignment=assignment, title="Child", parent_id=p1.id)
    grandchild = services.create_question(
        assignment=assignment, title="Grandchild", points=Decimal("1"), parent_id=child.id
    )
    services.create_question(
        assignment=assignment, title="LeafP2", points=Decimal("4"), parent_id=p2.id
    )

    services.update_question(question=child, parent_id=p2.id, parent_set=True)

    tree, summary = _tree(assignment)
    assert summary["leaf_total"] == "5.00"
    moved = next(n for n in tree if n["id"] == child.id)
    assert moved["parent_id"] == p2.id
    assert [g["id"] for g in _kids(tree, child.id)] == [grandchild.id]
    # P1 is now childless but remains a node.
    assert _kids(tree, p1.id) == []


def test_reparent_rejects_cycle_and_self(assignment: Assignment) -> None:
    parent = services.create_question(assignment=assignment, title="Parent")
    child = services.create_question(assignment=assignment, title="Child", parent_id=parent.id)
    grandchild = services.create_question(
        assignment=assignment, title="Grandchild", parent_id=child.id
    )

    with pytest.raises(exceptions.ValidationError):
        services.update_question(question=parent, parent_id=grandchild.id, parent_set=True)
    with pytest.raises(exceptions.ValidationError):
        services.update_question(question=parent, parent_id=parent.id, parent_set=True)
    with pytest.raises(exceptions.ValidationError):
        services.update_question(question=parent, parent_id=child.id, parent_set=True)


def test_cross_assignment_parent_rejected(
    assignment: Assignment, other_assignment: Assignment
) -> None:
    foreign = services.create_question(assignment=other_assignment, title="Foreign")
    with pytest.raises(exceptions.ValidationError):
        services.create_question(assignment=assignment, title="Orphan", parent_id=foreign.id)
    node = services.create_question(assignment=assignment, title="Local")
    with pytest.raises(exceptions.ValidationError):
        services.update_question(question=node, parent_id=foreign.id, parent_set=True)


def test_points_validation(assignment: Assignment) -> None:
    for bad in ("-1", "1.235", "abc", "NaN", "Infinity", "1000000"):
        with pytest.raises(exceptions.ValidationError):
            services.create_question(assignment=assignment, title="Bad", points=bad)
    # Two decimals and zero are valid.
    services.create_question(assignment=assignment, title="Ok", points="0.01")
    services.create_question(assignment=assignment, title="Zero", points="0")


def test_points_rejected_on_parent(assignment: Assignment) -> None:
    parent = services.create_question(assignment=assignment, title="Parent")
    services.create_question(
        assignment=assignment, title="Child", points=Decimal("1"), parent_id=parent.id
    )
    with pytest.raises(exceptions.ValidationError):
        services.update_question(question=parent, points=Decimal("5"), points_set=True)
    # Clearing (null) on a parent is a no-op, not an error.
    services.update_question(question=parent, points=None, points_set=True)


def test_reparent_under_points_parent_rejected(assignment: Assignment) -> None:
    holder = services.create_question(assignment=assignment, title="Holder", points=Decimal("5"))
    node = services.create_question(assignment=assignment, title="Node")
    with pytest.raises(exceptions.ValidationError):
        services.update_question(question=node, parent_id=holder.id, parent_set=True)


def test_delete_requires_subtree_confirmation(assignment: Assignment) -> None:
    parent = services.create_question(assignment=assignment, title="Parent")
    services.create_question(
        assignment=assignment, title="Child", points=Decimal("1"), parent_id=parent.id
    )
    with pytest.raises(exceptions.ValidationError) as exc:
        services.delete_question(question=parent)
    assert "1 descendant" in str(exc.value.detail)

    count = services.delete_question(question=parent, confirm_subtree=True)
    assert count == 1
    assert Question.objects.filter(assignment=assignment).count() == 0


def test_delete_leaf_and_partial_points(assignment: Assignment) -> None:
    node = services.create_question(assignment=assignment, title="Leaf", points=Decimal("2.50"))
    services.delete_question(question=node)
    tree, summary = _tree(assignment)
    assert tree == []
    assert summary["leaf_total"] == "0.00"
    assert summary["points_match"] is False


# --- API: authorization and contract ---


def test_outline_requires_login(client: Client, course: Course, assignment: Assignment) -> None:
    assert client.get(_url(course, assignment)).status_code in (401, 403)


def test_outline_member_read_instructor_write(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    client.force_login(ta)
    assert client.get(_url(course, assignment)).status_code == 200
    resp = client.post(
        f"{_url(course, assignment)}questions/",
        data={"title": "Q", "points": "1.00"},
        content_type="application/json",
    )
    assert resp.status_code == 403

    client.force_login(instructor)
    resp = client.post(
        f"{_url(course, assignment)}questions/",
        data={"title": "Q1", "points": "1.00"},
        content_type="application/json",
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["summary"]["leaf_total"] == "1.00"
    assert body["questions"][0]["title"] == "Q1"


def test_outline_non_member_gets_404(
    client: Client, course: Course, assignment: Assignment, outsider: User
) -> None:
    client.force_login(outsider)
    assert client.get(_url(course, assignment)).status_code == 404
    assert (
        client.post(
            f"{_url(course, assignment)}questions/",
            data={"title": "Q"},
            content_type="application/json",
        ).status_code
        == 404
    )


def test_api_full_crud_flow(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    questions_url = f"{_url(course, assignment)}questions/"

    parent = client.post(
        questions_url, data={"title": "Section"}, content_type="application/json"
    ).json()["questions"][0]
    created = client.post(
        questions_url,
        data={"title": "Child", "points": "10.00", "parent_id": parent["id"]},
        content_type="application/json",
    ).json()["questions"]
    child = next(n for n in created if n["parent_id"] == parent["id"])
    assert child["depth"] == 1

    # Subtree delete guard while the child is still nested.
    resp = client.delete(f"{_url(course, assignment)}questions/{parent['id']}/")
    assert resp.status_code == 400

    # Reparent to top level; Section becomes childless.
    resp = client.patch(
        f"{_url(course, assignment)}questions/{child['id']}/",
        data={"parent_id": None},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert resp.json()["summary"]["points_match"] is True

    resp = client.delete(f"{_url(course, assignment)}questions/{parent['id']}/")
    assert resp.status_code == 200
    remaining = resp.json()["questions"]
    assert [n["title"] for n in remaining] == ["Child"]
    assert remaining[0]["points"] == "10.00"

    # Confirmed subtree delete removes descendants too.
    p2 = next(
        n
        for n in client.post(
            questions_url, data={"title": "Section 2"}, content_type="application/json"
        ).json()["questions"]
        if n["title"] == "Section 2"
    )
    client.post(
        questions_url,
        data={"title": "Nested", "parent_id": p2["id"]},
        content_type="application/json",
    )
    resp = client.delete(f"{_url(course, assignment)}questions/{p2['id']}/?confirm_subtree=true")
    assert resp.status_code == 200
    assert [n["title"] for n in resp.json()["questions"]] == ["Child"]


def test_api_question_scoped_to_assignment(
    client: Client,
    course: Course,
    assignment: Assignment,
    other_assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    node = services.create_question(assignment=assignment, title="Mine")
    client.force_login(instructor)

    # Question id exists but not under other_assignment → 404.
    other_base = _url(course, other_assignment)
    resp = client.patch(
        f"{other_base}questions/{node.id}/",
        data={"title": "Hijack"},
        content_type="application/json",
    )
    assert resp.status_code == 404

    # Question from another course is equally invisible.
    other_course = Course.objects.create(name="Other")
    CourseMember.objects.create(
        course=other_course, user=instructor, role=CourseMember.Role.INSTRUCTOR
    )
    foreign = services.create_question(
        assignment=Assignment.objects.create(
            course=other_course,
            external_assignment_id="x",
            name="X",
            points_possible=Decimal("1"),
        ),
        title="Foreign",
    )
    resp = client.patch(
        f"{_url(course, assignment)}questions/{foreign.id}/",
        data={"title": "Hijack"},
        content_type="application/json",
    )
    assert resp.status_code == 404


def test_api_invalid_points_rejected(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    resp = client.post(
        f"{_url(course, assignment)}questions/",
        data={"title": "Q", "points": "1.234"},
        content_type="application/json",
    )
    assert resp.status_code == 400


# --- publish guard (P04-GATE unblock, ADR 0026) ---


def _publish_url(course: Course, assignment: Assignment) -> str:
    return _url(course, assignment) + "publish/"


def _valid_outline(assignment: Assignment) -> None:
    services.create_question(assignment=assignment, title="Q1", points=Decimal("6"))
    services.create_question(assignment=assignment, title="Q2", points=Decimal("4"))


def test_publish_rejects_incomplete_and_mismatched(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    url = _publish_url(course, assignment)

    # Empty outline: no leaves at all.
    resp = client.post(url)
    assert resp.status_code == 400
    assert "no leaf questions" in resp.json()["field_errors"]["detail"]

    # A single 5-point leaf mismatches the 10-point LMS maximum.
    services.create_question(assignment=assignment, title="Q", points=Decimal("5"))
    resp = client.post(url)
    assert resp.status_code == 400
    assert "does not match" in resp.json()["field_errors"]["detail"]

    # An unpointed leaf adds its own blocker alongside the mismatch.
    services.create_question(assignment=assignment, title="NoPts")
    resp = client.post(url)
    assert resp.status_code == 400
    detail = resp.json()["field_errors"]["detail"]
    assert "no points" in detail
    assert "does not match" in detail

    # Completing the outline to exactly 10 points publishes.
    services.update_question(
        question=Question.objects.get(title="NoPts"),
        points=Decimal("5"),
        points_set=True,
    )
    resp = client.post(url)
    assert resp.status_code == 200
    body = resp.json()
    assert body["published_at"] is not None
    assert body["published_by_email"] == instructor.email

    # Re-publishing is allowed and refreshes the record.
    assert client.post(url).status_code == 200


def test_publish_rejects_zero_total(assignment: Assignment, instructor: User) -> None:
    services.create_question(assignment=assignment, title="Zero", points=Decimal("0"))
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_outline(assignment=assignment, actor=instructor)
    assert "positive-point" in str(exc.value.detail)


def test_published_outline_locks_mutations_until_unpublish(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    _valid_outline(assignment)
    client.force_login(instructor)
    base = _url(course, assignment)
    assert client.post(_publish_url(course, assignment)).status_code == 200

    node = Question.objects.get(title="Q1")
    # Every outline mutation is rejected while published.
    assert (
        client.post(
            f"{base}questions/",
            data={"title": "Late", "points": "1"},
            content_type="application/json",
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"{base}questions/{node.id}/",
            data={"title": "Renamed"},
            content_type="application/json",
        ).status_code
        == 409
    )
    assert client.delete(f"{base}questions/{node.id}/").status_code == 409

    # Unpublish restores editing; the outline doc reports null publication.
    resp = client.delete(_publish_url(course, assignment))
    assert resp.status_code == 200
    assert resp.json()["published_at"] is None
    assert (
        client.post(
            f"{base}questions/",
            data={"title": "Late", "points": "1"},
            content_type="application/json",
        ).status_code
        == 201
    )


def test_publish_requires_instructor(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    outsider: User,
    members: None,
) -> None:
    _valid_outline(assignment)
    url = _publish_url(course, assignment)

    client.force_login(ta)
    assert client.post(url).status_code == 403
    assert client.delete(url).status_code == 403

    client.force_login(outsider)
    assert client.post(url).status_code == 404
    assert client.delete(url).status_code == 404

    # Members can still read the (unpublished) outline state.
    client.force_login(ta)
    body = client.get(_url(course, assignment)).json()
    assert body["published_at"] is None
    assert body["published_by_email"] is None
