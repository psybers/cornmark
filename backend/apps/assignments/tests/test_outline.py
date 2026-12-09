"""P04-01 outline tests: service invariants and API authorization."""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.assignments import services
from apps.assignments.models import ConfigurationRevision, Question, RubricEntry
from apps.courses.models import Course, CourseMember
from apps.lms.models import Assignment
from config.exceptions import ConflictError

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


def test_new_questions_inherit_course_rubric_defaults(
    assignment: Assignment, course: Course
) -> None:
    existing = services.create_question(
        assignment=assignment, title="Existing", points=Decimal("5.00")
    )
    Course.objects.filter(pk=course.pk).update(
        rubric_default_scoring_mode="deductive",
        rubric_default_allow_negative=True,
        rubric_default_allow_over_max=True,
    )

    created = services.create_question(assignment=assignment, title="New", points=Decimal("5.00"))

    existing.refresh_from_db()
    assert existing.scoring_mode == "additive"
    assert existing.allow_negative is False
    assert existing.allow_over_max is False
    assert created.scoring_mode == "deductive"
    assert created.allow_negative is True
    assert created.allow_over_max is True
    assert created.rubric_defaults_inherited is True


def test_inherited_rubric_defaults_do_not_block_parenting(
    assignment: Assignment, course: Course
) -> None:
    Course.objects.filter(pk=course.pk).update(
        rubric_default_scoring_mode="manual",
        rubric_default_allow_negative=True,
        rubric_default_allow_over_max=True,
    )
    section = services.create_question(assignment=assignment, title="Section")
    child = services.create_question(
        assignment=assignment, title="Child", points=Decimal("5.00"), parent_id=section.id
    )

    assert child.scoring_mode == "manual"
    assert child.manual_base is None
    assert child.allow_negative is True
    assert child.allow_over_max is True


def test_explicit_rubric_config_still_blocks_parenting(assignment: Assignment) -> None:
    node = services.create_question(assignment=assignment, title="Configured")
    services.update_rubric_config(question=node, allow_negative=True)

    with pytest.raises(exceptions.ValidationError):
        services.create_question(
            assignment=assignment, title="Child", points=Decimal("1.00"), parent_id=node.id
        )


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


def _rubric_item(question: Question) -> None:
    services.create_rubric_entry(
        question=question, kind="item", title="Item", points=Decimal("1.00")
    )


def _valid_outline(assignment: Assignment) -> None:
    for title, points in (("Q1", "6"), ("Q2", "4")):
        q = services.create_question(assignment=assignment, title=title, points=Decimal(points))
        _rubric_item(q)


def test_publish_rejects_incomplete_and_mismatched(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    url = _publish_url(course, assignment)

    # Empty outline: no leaves at all.
    resp = client.post(url)
    assert resp.status_code == 400
    assert "no leaf questions" in resp.json()["field_errors"]["detail"][0]

    # A single 5-point leaf mismatches the 10-point LMS maximum.
    q5 = services.create_question(assignment=assignment, title="Q", points=Decimal("5"))
    _rubric_item(q5)
    resp = client.post(url)
    assert resp.status_code == 400
    assert "does not match" in resp.json()["field_errors"]["detail"][0]

    # An unpointed leaf adds its own blocker alongside the mismatch.
    no_pts = services.create_question(assignment=assignment, title="NoPts")
    _rubric_item(no_pts)
    resp = client.post(url)
    assert resp.status_code == 400
    detail = resp.json()["field_errors"]["detail"][0]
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


# --- P05-03: publication readiness + immutable revisions ---


def test_publish_requires_rubric_readiness_per_leaf(
    assignment: Assignment, instructor: User
) -> None:
    """Every leaf needs >=1 rubric item or manual mode (Phase 5 gate:
    incomplete leaves fail)."""
    pointed = services.create_question(
        assignment=assignment, title="Pointed", points=Decimal("10.00")
    )
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_outline(assignment=assignment, actor=instructor)
    assert "no rubric items" in str(exc.value.detail)

    # A group alone does not satisfy readiness — groups only organize.
    services.create_rubric_entry(question=pointed, kind="group", title="G")
    with pytest.raises(exceptions.ValidationError):
        services.publish_outline(assignment=assignment, actor=instructor)

    # An item makes the leaf ready.
    services.create_rubric_entry(question=pointed, kind="item", title="I", points=Decimal("1.00"))
    services.publish_outline(assignment=assignment, actor=instructor)


def test_publish_manual_leaf_needs_no_items(assignment: Assignment, instructor: User) -> None:
    q = services.create_question(assignment=assignment, title="M", points=Decimal("10.00"))
    services.update_rubric_config(
        question=q,
        scoring_mode="manual",
        scoring_mode_set=True,
        manual_base="5.00",
        manual_base_set=True,
    )
    services.publish_outline(assignment=assignment, actor=instructor)


def test_manual_default_leaf_requires_base_before_publish(
    assignment: Assignment, course: Course, instructor: User
) -> None:
    Course.objects.filter(pk=course.pk).update(rubric_default_scoring_mode="manual")
    q = services.create_question(assignment=assignment, title="M", points=Decimal("10.00"))

    assert q.scoring_mode == "manual"
    assert q.manual_base is None
    assert services.rubric_document(q)["ready"] is False
    with pytest.raises(exceptions.ValidationError) as exc:
        services.publish_outline(assignment=assignment, actor=instructor)
    assert "no base score" in str(exc.value.detail)

    services.update_rubric_config(question=q, manual_base="5.00", manual_base_set=True)
    assert services.rubric_document(q)["ready"] is True
    services.publish_outline(assignment=assignment, actor=instructor)


def test_publish_appends_immutable_revisions(assignment: Assignment, instructor: User) -> None:
    q = services.create_question(assignment=assignment, title="Q", points=Decimal("10.00"))
    services.create_rubric_entry(
        question=q, kind="item", title="First item", points=Decimal("1.00")
    )
    services.publish_outline(assignment=assignment, actor=instructor)

    rev1 = ConfigurationRevision.objects.get(assignment=assignment)
    assert rev1.revision == 1
    snap = rev1.snapshot
    leaf = snap["questions"][0]
    assert leaf["id"] == q.id
    assert leaf["scoring_mode"] == "additive"
    assert leaf["entries"][0]["title"] == "First item"
    assert leaf["entries"][0]["points"] == "1.00"

    # Unpublish, edit, republish → revision 2; revision 1 stays intact.
    services.unpublish_outline(assignment=assignment)
    services.update_question(question=q, title="Renamed")
    RubricEntry.objects.filter(question=q).delete()
    services.create_rubric_entry(
        question=q, kind="item", title="Second item", points=Decimal("2.00")
    )
    services.publish_outline(assignment=assignment, actor=instructor)

    revs = list(ConfigurationRevision.objects.filter(assignment=assignment).order_by("revision"))
    assert [r.revision for r in revs] == [1, 2]
    rev1.refresh_from_db()
    assert rev1.snapshot["questions"][0]["title"] == "Q"
    assert rev1.snapshot["questions"][0]["entries"][0]["title"] == "First item"
    assert revs[1].snapshot["questions"][0]["title"] == "Renamed"
    assert revs[1].snapshot["questions"][0]["entries"][0]["title"] == "Second item"

    publication = services.publication_for(assignment)
    assert publication is not None and publication.active_revision_id == revs[1].id


def test_outline_doc_reports_readiness_and_blockers(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    client.force_login(instructor)
    # Q (9) + C (1) = 10 = LMS maximum so the final publish succeeds.
    q = services.create_question(assignment=assignment, title="Q", points=Decimal("9.00"))

    body = client.get(_url(course, assignment)).json()
    node = body["questions"][0]
    assert node["rubric_ready"] is False
    assert any("no rubric items" in b for b in body["summary"]["publish_blockers"])
    assert body["revision"] is None

    # Parent nodes report null readiness.
    parent = services.create_question(assignment=assignment, title="P")
    services.create_question(
        assignment=assignment, title="C", points=Decimal("1.00"), parent_id=parent.id
    )
    _rubric_item(Question.objects.get(title="C"))
    body = client.get(_url(course, assignment)).json()
    by_title = {n["title"]: n for n in body["questions"]}
    assert by_title["P"]["rubric_ready"] is None
    assert by_title["Q"]["rubric_ready"] is False
    assert by_title["C"]["rubric_ready"] is True

    # After publishing, the doc carries the active revision number.
    _rubric_item(q)
    client.post(_publish_url(course, assignment))
    body = client.get(_url(course, assignment)).json()
    assert body["revision"] == 1


def test_outline_doc_reports_answer_group_support(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """Answer grouping is uploaded-scan exams only; the outline doc
    advertises support so grading surfaces can hide the entry point."""
    client.force_login(instructor)
    for mode in ("lms_submissions", "student_uploads"):
        Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode=mode)
        body = client.get(_url(course, assignment)).json()
        assert body["supports_answer_groups"] is False
    Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode="uploaded_scans")
    body = client.get(_url(course, assignment)).json()
    assert body["supports_answer_groups"] is True


def test_grading_started_locks_publish_and_unpublish(
    client: Client, course: Course, assignment: Assignment, instructor: User, members: None
) -> None:
    """PLAN.md: unpublish/edit only before grading begins. P06-02 sets
    ``grading_started_at`` with the first saved result; once set, both
    publish and unpublish are refused (ADR 0029)."""
    _valid_outline(assignment)
    client.force_login(instructor)
    url = _publish_url(course, assignment)
    assert client.post(url).status_code == 200

    # Simulate the P06-02 first-save marker.
    Assignment.objects.filter(pk=assignment.pk).update(grading_started_at=timezone.now())

    # Unpublish → 409; republish → 409; publication stays active.
    assert client.delete(url).status_code == 409
    assert client.post(url).status_code == 409
    body = client.get(_url(course, assignment)).json()
    assert body["published_at"] is not None
    assert body["revision"] == 1

    # Service layer agrees.
    assignment.refresh_from_db()
    with pytest.raises(ConflictError):
        services.unpublish_outline(assignment=assignment)
    with pytest.raises(ConflictError):
        services.publish_outline(assignment=assignment, actor=instructor)
