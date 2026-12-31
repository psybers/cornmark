"""P08-01 tests: submission/question status matrix + advisory next-ungraded."""

import threading
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from django.db import connection as db_connection
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import GradingClaim, GradingResult
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)

MATRIX_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/matrix/"
NEXT_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/next-ungraded/"
CLAIM_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/claims/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="mi@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="mt@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="mo@example.com", password="pw")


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
        external_assignment_id="ext-m1",
        name="Exam 1",
        points_possible=Decimal("20"),
    )


@pytest.fixture
def leaf_a(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Part A", points=Decimal("10.00")
    )


@pytest.fixture
def leaf_b(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Part B", points=Decimal("10.00")
    )


@pytest.fixture
def published(assignment: Assignment, leaf_a: Question, leaf_b: Question, instructor: User) -> None:
    for leaf in (leaf_a, leaf_b):
        outline_services.create_rubric_entry(
            question=leaf, kind="item", title="Core", points=Decimal("5.00")
        )
    outline_services.publish_outline(assignment=assignment, actor=instructor)


_counter = {"n": 0}


def _submission(
    assignment: Assignment,
    course: Course,
    instructor: User,
    *,
    name: str,
    state: str = Submission.State.SUBMITTED,
    **kw: Any,
) -> tuple[Submission, SubmissionVersion]:
    _counter["n"] += 1
    conn = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url=f"fake://mx/{_counter['n']}"
    )
    student = Student.objects.create(
        connection=conn, provider_user_id=f"mu{_counter['n']}", name=name
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    sub = Submission.objects.create(assignment=assignment, enrollment=enrollment, state=state, **kw)
    version = SubmissionVersion.objects.create(
        submission=sub, attempt=1, provider_submission_id=f"m-{sub.pk}"
    )
    return sub, version


def _result(
    version: SubmissionVersion, question: Question, actor: User, status: str, **kwargs: Any
) -> GradingResult:
    # The service always persists ``graded``; tests exercising draft cells
    # downgrade the row directly to cover legacy/migrated data.
    result = services.create_result(version=version, question=question, actor=actor, **kwargs)
    if status != GradingResult.Status.GRADED:
        GradingResult.objects.filter(pk=result.pk).update(status=status, graded_at=None)
        result.refresh_from_db()
    return result


def _url(course: Course, assignment: Assignment) -> str:
    return MATRIX_URL.format(course=course.pk, assignment=assignment.pk)


def _next(course: Course, assignment: Assignment) -> str:
    return NEXT_URL.format(course=course.pk, assignment=assignment.pk)


def _claim(course: Course, assignment: Assignment) -> str:
    return CLAIM_URL.format(course=course.pk, assignment=assignment.pk)


# --- matrix -----------------------------------------------------------------


def test_matrix_rows_cells_and_order(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _submission(assignment, course, instructor, name="Zed Last")
    _amy, v_amy = _submission(assignment, course, instructor, name="Amy First")
    _mid, v_mid = _submission(assignment, course, instructor, name="Mid One")
    _result(
        v_amy,
        leaf_a,
        instructor,
        GradingResult.Status.GRADED,
        selected_item_ids=[leaf_a.rubric_entries.get().pk],
        adjustment="0.25",
    )
    _result(v_mid, leaf_a, instructor, GradingResult.Status.DRAFT)

    resp = client.get(_url(course, assignment))
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 50
    assert [q["title"] for q in body["questions"]] == ["Part A", "Part B"]
    rows = body["results"]
    assert [r["student_name"] for r in rows] == ["Amy First", "Mid One", "Zed Last"]
    amy, mid, zed = rows
    assert amy["cells"][str(leaf_a.pk)] == "graded"
    assert amy["cells"][str(leaf_b.pk)] == "ungraded"
    assert amy["cell_scores"] == {str(leaf_a.pk): "5.25"}
    assert amy["first_ungraded_question_id"] == leaf_b.pk
    assert mid["cells"][str(leaf_a.pk)] == "draft"
    assert mid["cell_scores"] == {}
    assert zed["cells"] == {str(leaf_a.pk): "ungraded", str(leaf_b.pk): "ungraded"}
    assert zed["cell_scores"] == {}
    assert all(r["gradable"] for r in rows)
    assert body["summary"]["eligible"] == 3
    assert body["results"][0]["student_name_is_person"] is True
    assert body["summary"]["leaf_question_count"] == 2


def test_matrix_aggregates_unexpired_soft_claimants_by_question(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
) -> None:
    instructor.first_name = "Ada"
    instructor.last_name = "Instructor"
    instructor.save(update_fields=["first_name", "last_name"])
    ta.first_name = "Tessa"
    ta.last_name = "Assistant"
    ta.save(update_fields=["first_name", "last_name"])
    client.force_login(instructor)
    _amy, v_amy = _submission(assignment, course, instructor, name="Amy First")
    _zed, v_zed = _submission(assignment, course, instructor, name="Zed Last")
    now = timezone.now()
    GradingClaim.objects.create(
        user=ta, version=v_amy, question=leaf_a, expires_at=now + timedelta(minutes=5)
    )
    GradingClaim.objects.create(
        user=instructor, version=v_amy, question=leaf_a, expires_at=now + timedelta(minutes=4)
    )
    GradingClaim.objects.create(
        user=ta, version=v_amy, question=leaf_b, expires_at=now - timedelta(seconds=1)
    )
    GradingClaim.objects.create(
        user=ta, version=v_zed, question=leaf_a, expires_at=now + timedelta(minutes=5)
    )

    resp = client.get(f"{_url(course, assignment)}?page_size=1")
    assert resp.status_code == 200
    body = resp.json()
    # Pagination does not narrow question-level coordination metadata, and a
    # second claim by the same grader on another row does not duplicate them.
    assert body["active_claimant_names"] == {
        str(leaf_a.pk): ["Ada Instructor", "Tessa Assistant"],
    }
    assert all("active_claimant_names" not in row for row in body["results"])


def test_matrix_omits_claimants_once_question_is_fully_graded(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _amy, v_amy = _submission(assignment, course, instructor, name="Amy First")
    _zed, v_zed = _submission(assignment, course, instructor, name="Zed Last")
    services.create_result(version=v_amy, question=leaf_a, actor=instructor)
    services.create_result(version=v_zed, question=leaf_a, actor=instructor)
    expires = timezone.now() + services.GRADING_CLAIM_TTL
    GradingClaim.objects.create(user=ta, version=v_amy, question=leaf_a, expires_at=expires)
    GradingClaim.objects.create(user=ta, version=v_amy, question=leaf_b, expires_at=expires)

    resp = client.get(_url(course, assignment))
    assert resp.status_code == 200
    assert resp.json()["active_claimant_names"] == {str(leaf_b.pk): [ta.email]}


def test_matrix_search_matches_visible_labels_across_pages(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _submission(assignment, course, instructor, name="Alpha Visible")
    _submission(assignment, course, instructor, name="Beta Target")
    _submission(assignment, course, instructor, name="Gamma Visible")
    _submission(assignment, course, instructor, name="TEST USER")

    resp = client.get(f"{_url(course, assignment)}?search=beta&page_size=1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    assert [r["student_name"] for r in body["results"]] == ["Beta Target"]
    assert body["summary"]["eligible"] == 4

    formatted = client.get(
        _url(course, assignment), {"search": "Target, Beta", "sort": "last_first_asc"}
    ).json()
    assert formatted["count"] == 1
    assert [r["student_name"] for r in formatted["results"]] == ["Beta Target"]

    uppercase = client.get(
        _url(course, assignment), {"search": "USER, TEST", "sort": "last_first_asc"}
    ).json()
    assert uppercase["count"] == 1
    assert [r["student_name"] for r in uppercase["results"]] == ["TEST USER"]

    empty = client.get(f"{_url(course, assignment)}?search=not-present").json()
    assert empty["count"] == 0
    assert empty["results"] == []


def test_matrix_search_respects_anonymous_visible_labels(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    submission, _version = _submission(assignment, course, instructor, name="Hidden Identity")
    assert submission.enrollment is not None
    anon_id = submission.enrollment.anon_id

    real_name = client.get(f"{_url(course, assignment)}?search=Hidden").json()
    assert real_name["count"] == 0
    anonymous = client.get(f"{_url(course, assignment)}?search={anon_id.lower()}").json()
    assert anonymous["count"] == 1
    assert anonymous["results"][0]["student_name"] == anon_id
    assert anonymous["results"][0]["student_name_is_person"] is False

    anon_parts = anon_id.split(" ", 1)
    reordered = client.get(
        _url(course, assignment),
        {"search": f"{anon_parts[1]}, {anon_parts[0]}", "sort": "last_first_asc"},
    ).json()
    assert reordered["count"] == 0


def test_matrix_student_sort_direction(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _submission(assignment, course, instructor, name="Zed Last")
    _submission(assignment, course, instructor, name="Amy First")
    _submission(assignment, course, instructor, name="Mid One")

    asc = client.get(f"{_url(course, assignment)}?sort=first_last_asc").json()
    assert [r["student_name"] for r in asc["results"]] == ["Amy First", "Mid One", "Zed Last"]
    desc = client.get(f"{_url(course, assignment)}?sort=first_last_desc").json()
    assert [r["student_name"] for r in desc["results"]] == ["Zed Last", "Mid One", "Amy First"]


def test_matrix_student_sort_name_formats(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    for name in ("Charlie Alpha", "Alpha Zulu", "Zulu Alpha", "Beta, Delta"):
        _submission(assignment, course, instructor, name=name)

    expected = {
        "first_last_asc": ["Alpha Zulu", "Charlie Alpha", "Beta, Delta", "Zulu Alpha"],
        "first_last_desc": ["Zulu Alpha", "Beta, Delta", "Charlie Alpha", "Alpha Zulu"],
        "last_first_asc": ["Charlie Alpha", "Zulu Alpha", "Beta, Delta", "Alpha Zulu"],
        "last_first_desc": ["Alpha Zulu", "Beta, Delta", "Zulu Alpha", "Charlie Alpha"],
    }
    for sort, names in expected.items():
        body = client.get(f"{_url(course, assignment)}?sort={sort}").json()
        assert [r["student_name"] for r in body["results"]] == names

    legacy = client.get(f"{_url(course, assignment)}?sort=name_desc").json()
    assert [r["student_name"] for r in legacy["results"]] == expected["first_last_desc"]


def test_matrix_question_score_sort_orders_before_pagination(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _low, v_low = _submission(assignment, course, instructor, name="Low Score")
    _high, v_high = _submission(assignment, course, instructor, name="High Score")
    _mid, v_mid = _submission(assignment, course, instructor, name="Mid Score")
    _zero, v_zero = _submission(assignment, course, instructor, name="Zero Score")
    _submission(assignment, course, instructor, name="No Score")
    _result(v_zero, leaf_a, instructor, GradingResult.Status.GRADED)
    _result(v_low, leaf_a, instructor, GradingResult.Status.GRADED, adjustment="2.00")
    _result(v_high, leaf_a, instructor, GradingResult.Status.GRADED, adjustment="8.00")
    _result(v_mid, leaf_a, instructor, GradingResult.Status.GRADED, adjustment="5.00")

    ascending = client.get(f"{_url(course, assignment)}?sort=question_{leaf_a.pk}_asc").json()
    assert [r["student_name"] for r in ascending["results"]] == [
        "Zero Score",
        "Low Score",
        "Mid Score",
        "High Score",
        "No Score",
    ]

    descending = client.get(
        f"{_url(course, assignment)}?sort=question_{leaf_a.pk}_desc&page_size=2"
    ).json()
    assert [r["student_name"] for r in descending["results"]] == ["High Score", "Mid Score"]
    second_page = client.get(
        f"{_url(course, assignment)}?sort=question_{leaf_a.pk}_desc&page_size=2&page=2"
    ).json()
    assert [r["student_name"] for r in second_page["results"]] == ["Low Score", "Zero Score"]
    third_page = client.get(
        f"{_url(course, assignment)}?sort=question_{leaf_a.pk}_desc&page_size=2&page=3"
    ).json()
    assert [r["student_name"] for r in third_page["results"]] == ["No Score"]


def test_matrix_status_sort_uses_visible_completion_fraction(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _done, v_done = _submission(assignment, course, instructor, name="Complete")
    _half, v_half = _submission(assignment, course, instructor, name="Half Done")
    _submission(assignment, course, instructor, name="Fresh")
    _submission(assignment, course, instructor, name="Missing", state=Submission.State.MISSING)
    _result(v_done, leaf_a, instructor, GradingResult.Status.GRADED)
    _result(v_done, leaf_b, instructor, GradingResult.Status.GRADED)
    _result(v_half, leaf_a, instructor, GradingResult.Status.GRADED)

    ascending = client.get(f"{_url(course, assignment)}?sort=status_asc").json()
    assert [r["student_name"] for r in ascending["results"]] == [
        "Fresh",
        "Half Done",
        "Complete",
        "Missing",
    ]
    descending = client.get(f"{_url(course, assignment)}?sort=status_desc").json()
    assert [r["student_name"] for r in descending["results"]] == [
        "Complete",
        "Half Done",
        "Fresh",
        "Missing",
    ]


def test_matrix_rejects_unknown_question_sort(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    assert client.get(f"{_url(course, assignment)}?sort=question_999999_asc").status_code == 400
    assert client.get(f"{_url(course, assignment)}?sort=question_1").status_code == 400


def test_matrix_supports_answer_groups_flag(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    """Answer grouping is uploaded-scan exams only (PLAN.md §3); the
    matrix advertises support so the UI can hide the entry point."""
    client.force_login(instructor)
    for mode in ("lms_submissions", "student_uploads"):
        Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode=mode)
        resp = client.get(_url(course, assignment))
        assert resp.status_code == 200
        assert resp.json()["supports_answer_groups"] is False
    Assignment.objects.filter(pk=assignment.pk).update(ingestion_mode="uploaded_scans")
    resp = client.get(_url(course, assignment))
    assert resp.json()["supports_answer_groups"] is True


def test_matrix_question_columns_follow_outline_tree_order(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    """Columns match outline pre-order, not a flat position sort.

    ``position`` is only unique within a sibling group: a nested leaf
    at position 0 must not jump ahead of a top-level leaf at position 1.
    """
    p1 = outline_services.create_question(assignment=assignment, title="Part 1", points=None)
    outline_services.create_question(
        assignment=assignment,
        title="P1-a",
        points=Decimal("5.00"),
        parent_id=p1.pk,
    )
    outline_services.create_question(assignment=assignment, title="Middle", points=Decimal("5.00"))
    p2 = outline_services.create_question(assignment=assignment, title="Part 2", points=None)
    outline_services.create_question(
        assignment=assignment,
        title="P2-a",
        points=Decimal("5.00"),
        parent_id=p2.pk,
    )

    client.force_login(instructor)
    body = client.get(_url(course, assignment)).json()
    assert [q["title"] for q in body["questions"]] == ["P1-a", "Middle", "P2-a"]


def test_matrix_ineligible_states(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _submission(assignment, course, instructor, name="Missing", state=Submission.State.MISSING)
    excluded_sub, v_excluded = _submission(assignment, course, instructor, name="Excluded")
    _result(v_excluded, leaf_a, instructor, GradingResult.Status.GRADED)
    services.set_submission_exclusion(
        submission=excluded_sub, actor=instructor, excluded=True, reason="duplicate"
    )
    _submission(assignment, course, instructor, name="Failed", import_error="download failed")
    # Single-candidate pending replacement has no acknowledged attempt.
    _submission(
        assignment,
        course,
        instructor,
        name="Pending",
        pending_replacement=True,
    )

    resp = client.get(_url(course, assignment))
    body = resp.json()
    rows = {r["student_name"]: r for r in body["results"]}
    assert rows["Missing"]["gradable"] is False
    assert rows["Missing"]["ungradable_reason"] == "missing"
    assert rows["Missing"]["cells"] == {}
    assert rows["Excluded"]["gradable"] is False
    assert rows["Excluded"]["ungradable_reason"] == "excluded"
    # Preserved results still show as historical cells and scores.
    assert rows["Excluded"]["cells"][str(leaf_a.pk)] == "graded"
    assert rows["Excluded"]["cell_scores"][str(leaf_a.pk)] == "0.00"
    assert rows["Failed"]["import_error"] == "download failed"
    assert rows["Failed"]["gradable"] is True
    assert rows["Pending"]["gradable"] is False
    assert rows["Pending"]["ungradable_reason"] == "pending_replacement"
    assert body["summary"]["missing"] == 1
    assert body["summary"]["excluded"] == 1
    assert body["summary"]["import_failed"] == 1
    assert body["summary"]["pending_replacement"] == 1
    assert body["summary"]["eligible"] == 1  # only "Failed"


def test_matrix_state_filters(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _submission(assignment, course, instructor, name="Ok")
    _submission(assignment, course, instructor, name="Gone", state=Submission.State.MISSING)
    _submission(
        assignment,
        course,
        instructor,
        name="Out",
        state=Submission.State.EXCLUDED,
        excluded_reason="duplicate",
    )
    _submission(assignment, course, instructor, name="Bad", import_error="boom")

    for state, expected in [
        ("missing", ["Gone"]),
        ("excluded", ["Out"]),
        ("import_failed", ["Bad"]),
        ("submitted", ["Ok", "Bad"]),
        ("all", ["Bad", "Gone", "Ok", "Out"]),
    ]:
        resp = client.get(f"{_url(course, assignment)}?state={state}")
        assert resp.status_code == 200
        body = resp.json()
        names = sorted(r["student_name"] for r in body["results"])
        assert names == sorted(expected), state
        # Summary always describes the full assignment population:
        # Ok + Bad are gradable; Gone missing; Out excluded; Bad import-failed.
        assert body["summary"]["eligible"] == 2
        assert body["summary"]["missing"] == 1
        assert body["summary"]["excluded"] == 1
        assert body["summary"]["import_failed"] == 1


def test_matrix_result_filters(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _s1, v1 = _submission(assignment, course, instructor, name="Done")
    _result(v1, leaf_a, instructor, GradingResult.Status.GRADED)
    _result(v1, leaf_b, instructor, GradingResult.Status.GRADED)
    _s2, v2 = _submission(assignment, course, instructor, name="Drafty")
    _result(v2, leaf_a, instructor, GradingResult.Status.DRAFT)
    _submission(assignment, course, instructor, name="Fresh")

    for result_status, expected in [
        ("complete", ["Done"]),
        ("graded", ["Done"]),
        ("draft", ["Drafty"]),
        ("ungraded", ["Drafty", "Fresh"]),
        ("all", ["Done", "Drafty", "Fresh"]),
    ]:
        resp = client.get(f"{_url(course, assignment)}?result_status={result_status}")
        assert resp.status_code == 200, result_status
        names = sorted(r["student_name"] for r in resp.json()["results"])
        assert names == sorted(expected), result_status


def test_matrix_pagination(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    for i in range(3):
        _submission(assignment, course, instructor, name=f"P{i}")

    resp = client.get(f"{_url(course, assignment)}?page=1&page_size=2")
    body = resp.json()
    assert body["count"] == 3
    assert body["page_size"] == 2
    assert len(body["results"]) == 2
    resp2 = client.get(f"{_url(course, assignment)}?page=2&page_size=2")
    assert len(resp2.json()["results"]) == 1
    # Out-of-range page returns an empty slice, not an error.
    resp3 = client.get(f"{_url(course, assignment)}?page=9&page_size=2")
    assert resp3.json()["results"] == []
    assert resp3.json()["count"] == 3


def test_matrix_validation_and_authz(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    ta: User,
    outsider: User,
    members: None,
) -> None:
    client.force_login(instructor)
    assert client.get(f"{_url(course, assignment)}?state=bogus").status_code == 400
    assert client.get(f"{_url(course, assignment)}?result_status=bogus").status_code == 400
    assert client.get(f"{_url(course, assignment)}?sort=bogus").status_code == 400
    assert client.get(f"{_url(course, assignment)}?search={'x' * 101}").status_code == 400
    assert client.get(f"{_url(course, assignment)}?page=0").status_code == 400
    assert client.get(f"{_url(course, assignment)}?page_size=500").status_code == 400

    client.force_login(ta)
    assert client.get(_url(course, assignment)).status_code == 200
    client.force_login(outsider)
    assert client.get(_url(course, assignment)).status_code == 404


# --- next-ungraded ----------------------------------------------------------


def test_next_ungraded_question_scoped(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _result(v1, leaf_a, instructor, GradingResult.Status.GRADED)

    resp = client.get(f"{_next(course, assignment)}?question_id={leaf_a.pk}")
    body = resp.json()
    assert body["exhausted"] is False
    assert body["student_name"] == "Bob"
    assert body["question_id"] == leaf_a.pk
    assert body["version_id"] == v2.pk
    assert body["position"] == 2
    assert body["total"] == 2

    # Grade Bob's leaf A too -> exhaustion is explicit.
    _result(v2, leaf_a, instructor, GradingResult.Status.GRADED)
    resp = client.get(f"{_next(course, assignment)}?question_id={leaf_a.pk}")
    body = resp.json()
    assert body["exhausted"] is True
    assert body["total"] == 2
    assert "version_id" not in body


def test_next_ungraded_first_entry_picks_first_ungraded_leaf(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _s1, v1 = _submission(assignment, course, instructor, name="Cara")
    _result(v1, leaf_a, instructor, GradingResult.Status.GRADED)

    resp = client.get(_next(course, assignment))
    body = resp.json()
    assert body["exhausted"] is False
    assert body["student_name"] == "Cara"
    assert body["question_id"] == leaf_b.pk
    assert body["question_title"] == "Part B"


def test_next_ungraded_skips_ineligible_and_matches_queue_order(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _s1, _v1 = _submission(
        assignment, course, instructor, name="Aaron", state=Submission.State.MISSING
    )
    _submission(assignment, course, instructor, name="Zoe")
    _submission(assignment, course, instructor, name="Mia", state=Submission.State.EXCLUDED)

    resp = client.get(_next(course, assignment))
    body = resp.json()
    assert body["student_name"] == "Zoe"
    assert body["total"] == 1  # only Zoe is gradable


def test_next_ungraded_invalid_question(
    client: Client,
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
) -> None:
    client.force_login(instructor)
    outline_services.create_question(assignment=assignment, title="Leaf", points=Decimal("5.00"))
    parent = outline_services.create_question(assignment=assignment, title="Parent", points=None)
    assert client.get(f"{_next(course, assignment)}?question_id={parent.pk}").status_code == 400
    # An unpointed leaf is not a scored question either.
    unpointed = outline_services.create_question(
        assignment=assignment, title="Unscored", points=None
    )
    assert client.get(f"{_next(course, assignment)}?question_id={unpointed.pk}").status_code == 400
    assert client.get(f"{_next(course, assignment)}?question_id=999999").status_code == 400
    assert client.get(f"{_next(course, assignment)}?question_id=abc").status_code == 400


# --- result history (P08-03) -------------------------------------------------


def test_result_history_endpoint(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    ta: User,
    outsider: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _s, v = _submission(assignment, course, instructor, name="Hist")
    result = _result(v, leaf_a, instructor, GradingResult.Status.DRAFT)
    services.update_result(result=result, actor=ta, expected_revision=1, comment="ta follow-up")

    url = (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}"
        f"/grading/results/{result.pk}/history/"
    )
    resp = client.get(url)
    assert resp.status_code == 200
    entries = resp.json()
    assert [e["revision"] for e in entries] == [1, 2]
    assert entries[0]["actor_email"] == instructor.email
    assert entries[0]["before"] is None
    assert entries[0]["after"]["comment"] == ""
    assert entries[1]["actor_email"] == ta.email
    assert entries[1]["before"]["comment"] == ""
    assert entries[1]["after"]["comment"] == "ta follow-up"

    client.force_login(ta)
    assert client.get(url).status_code == 200
    client.force_login(outsider)
    assert client.get(url).status_code == 404


# --- soft grading claims ----------------------------------------------------


def test_grading_claim_create_and_renew(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _submission_obj, version = _submission(assignment, course, instructor, name="Anna")

    resp = client.post(
        _claim(course, assignment),
        {"submission_version_id": version.pk, "question_id": leaf_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["submission_version_id"] == version.pk
    assert body["question_id"] == leaf_a.pk
    first_expiry = body["expires_at"]
    assert GradingClaim.objects.count() == 1

    resp = client.post(
        _claim(course, assignment),
        {"submission_version_id": version.pk, "question_id": leaf_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert GradingClaim.objects.count() == 1
    assert resp.json()["expires_at"] >= first_expiry

    # Soft claims do not lock the cell: another member may explicitly open
    # and claim the same version/question while the first claim is active.
    client.force_login(ta)
    resp = client.post(
        _claim(course, assignment),
        {"submission_version_id": version.pk, "question_id": leaf_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert GradingClaim.objects.count() == 2


def test_final_result_save_releases_claims_for_completed_question(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    expires = timezone.now() + services.GRADING_CLAIM_TTL
    GradingClaim.objects.create(user=instructor, version=v1, question=leaf_a, expires_at=expires)
    GradingClaim.objects.create(user=ta, version=v2, question=leaf_a, expires_at=expires)
    GradingClaim.objects.create(user=ta, version=v1, question=leaf_b, expires_at=expires)

    services.create_result(version=v1, question=leaf_a, actor=instructor)
    assert GradingClaim.objects.filter(question=leaf_a).count() == 2

    services.create_result(version=v2, question=leaf_a, actor=instructor)
    assert GradingClaim.objects.filter(question=leaf_a).count() == 0
    assert GradingClaim.objects.filter(question=leaf_b).count() == 1


def test_legacy_draft_update_releases_claims_when_it_completes_question(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    result = services.create_result(version=v1, question=leaf_a, actor=instructor)
    services.create_result(version=v2, question=leaf_a, actor=instructor)
    GradingResult.objects.filter(pk=result.pk).update(
        status=GradingResult.Status.DRAFT, graded_at=None
    )
    GradingClaim.objects.create(
        user=instructor,
        version=v1,
        question=leaf_a,
        expires_at=timezone.now() + services.GRADING_CLAIM_TTL,
    )

    services.update_result(result=result, actor=instructor, expected_revision=1)

    assert not GradingClaim.objects.filter(question=leaf_a).exists()


def test_grading_claim_returns_no_content_once_question_is_complete(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    result = services.create_result(version=v1, question=leaf_a, actor=instructor)
    services.create_result(version=v2, question=leaf_a, actor=instructor)

    resp = client.post(
        _claim(course, assignment),
        {"submission_version_id": v1.pk, "question_id": leaf_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 204
    assert GradingClaim.objects.count() == 0

    GradingResult.objects.filter(pk=result.pk).update(
        status=GradingResult.Status.DRAFT, graded_at=None
    )
    resp = client.post(
        _claim(course, assignment),
        {"submission_version_id": v1.pk, "question_id": leaf_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 200
    assert GradingClaim.objects.count() == 1


def test_grading_claim_rejects_ineligible_and_foreign_members(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    outsider: User,
    members: None,
    published: None,
) -> None:
    _submission_obj, missing = _submission(
        assignment, course, instructor, name="Anna", state=Submission.State.MISSING
    )
    client.force_login(instructor)
    resp = client.post(
        _claim(course, assignment),
        {"submission_version_id": missing.pk, "question_id": leaf_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 409
    assert GradingClaim.objects.count() == 0

    client.force_login(outsider)
    resp = client.post(
        _claim(course, assignment),
        {"submission_version_id": missing.pk, "question_id": leaf_a.pk},
        content_type="application/json",
    )
    assert resp.status_code == 404


def test_grading_claim_rejects_cross_course_inputs(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _submission_obj, version = _submission(assignment, course, instructor, name="Anna")
    other_course = Course.objects.create(name="Other")
    other_assignment = Assignment.objects.create(
        course=other_course,
        external_assignment_id="ext-other",
        name="Other assignment",
        points_possible=Decimal("10"),
    )
    other_question = outline_services.create_question(
        assignment=other_assignment, title="Other", points=Decimal("10.00")
    )
    _other_submission, other_version = _submission(
        other_assignment, other_course, instructor, name="Robin"
    )

    client.force_login(instructor)
    for payload in (
        {"submission_version_id": version.pk, "question_id": other_question.pk},
        {"submission_version_id": other_version.pk, "question_id": leaf_a.pk},
    ):
        resp = client.post(_claim(course, assignment), payload, content_type="application/json")
        assert resp.status_code == 404
    assert GradingClaim.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_first_grading_claims_share_one_row(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    """Simultaneous first renewals race on the unique cell but both succeed."""
    _submission_obj, version = _submission(assignment, course, instructor, name="Anna")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            services.acquire_grading_claim(
                version=SubmissionVersion.objects.get(pk=version.pk),
                question=Question.objects.get(pk=leaf_a.pk),
                actor=User.objects.get(pk=instructor.pk),
            )
            outcomes.append("ok")
        except Exception as exc:
            outcomes.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert all(not thread.is_alive() for thread in threads)
    assert sorted(outcomes) == ["ok", "ok"]
    assert (
        GradingClaim.objects.filter(user=instructor, version=version, question=leaf_a).count() == 1
    )


def test_next_ungraded_skips_other_active_claims_but_not_own_or_expired(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    claim = GradingClaim.objects.create(
        user=ta,
        version=v1,
        question=leaf_a,
        expires_at=timezone.now() + services.GRADING_CLAIM_TTL,
    )

    client.force_login(instructor)
    resp = client.get(f"{_next(course, assignment)}?question_id={leaf_a.pk}")
    body = resp.json()
    assert body["exhausted"] is False
    assert body["version_id"] == v2.pk
    assert body["claimed_ungraded_count"] == 1

    # The claimant may still navigate to their own claimed cell; their claims
    # never block their own work.
    client.force_login(ta)
    resp = client.get(f"{_next(course, assignment)}?question_id={leaf_a.pk}")
    body = resp.json()
    assert body["version_id"] == v1.pk
    assert body["claimed_ungraded_count"] == 0

    # Expired leases no longer affect distribution.
    claim.expires_at = timezone.now() - services.GRADING_CLAIM_TTL
    claim.save(update_fields=["expires_at"])
    client.force_login(instructor)
    resp = client.get(f"{_next(course, assignment)}?question_id={leaf_a.pk}")
    body = resp.json()
    assert body["version_id"] == v1.pk
    assert body["claimed_ungraded_count"] == 0


def test_next_ungraded_prefers_own_active_claim_over_new_unclaimed_work(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    for user in (instructor, ta):
        GradingClaim.objects.create(
            user=user,
            version=v2,
            question=leaf_a,
            expires_at=timezone.now() + services.GRADING_CLAIM_TTL,
        )

    client.force_login(instructor)
    resp = client.get(_next(course, assignment))
    body = resp.json()
    assert body["exhausted"] is False
    assert body["version_id"] == v2.pk
    assert body["question_id"] == leaf_a.pk

    # Workspace navigation still means "after the current cell": the current
    # unfinished claim must not pre-empt ordinary forward movement.
    resp = client.get(
        f"{_next(course, assignment)}?question_id={leaf_a.pk}&after_version_id={v2.pk}"
    )
    assert resp.json()["version_id"] == v1.pk


def test_workspace_next_keeps_forward_order_despite_older_own_claims(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _s3, v3 = _submission(assignment, course, instructor, name="Cara")
    for version in (v1, v2):
        GradingClaim.objects.create(
            user=instructor,
            version=version,
            question=leaf_a,
            expires_at=timezone.now() + services.GRADING_CLAIM_TTL,
        )

    client.force_login(instructor)
    resp = client.get(
        f"{_next(course, assignment)}?question_id={leaf_a.pk}&after_version_id={v2.pk}"
    )
    assert resp.json()["version_id"] == v3.pk

    # Once forward work is exhausted, ordinary cyclic wrap can resume the
    # oldest unfinished cell the requester claimed.
    resp = client.get(
        f"{_next(course, assignment)}?question_id={leaf_a.pk}&after_version_id={v3.pk}"
    )
    assert resp.json()["version_id"] == v1.pk


def test_workspace_next_wraps_to_jointly_claimed_current_cell_when_alone(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    for user in (instructor, ta):
        GradingClaim.objects.create(
            user=user,
            version=v1,
            question=leaf_a,
            expires_at=timezone.now() + services.GRADING_CLAIM_TTL,
        )

    client.force_login(instructor)
    resp = client.get(
        f"{_next(course, assignment)}?question_id={leaf_a.pk}&after_version_id={v1.pk}"
    )
    body = resp.json()
    assert body["exhausted"] is False
    assert body["version_id"] == v1.pk


def test_next_ungraded_reports_when_only_claimed_ungraded_work_remains(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    GradingClaim.objects.create(
        user=ta,
        version=v1,
        question=leaf_a,
        expires_at=timezone.now() + services.GRADING_CLAIM_TTL,
    )

    client.force_login(instructor)
    resp = client.get(f"{_next(course, assignment)}?question_id={leaf_a.pk}")
    body = resp.json()
    assert body["exhausted"] is True
    assert body["claimed_ungraded_count"] == 1
    assert "version_id" not in body


def test_next_ungraded_after_version_starts_after_current_and_wraps(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    client.force_login(instructor)
    _s1, v1 = _submission(assignment, course, instructor, name="Anna")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _s3, v3 = _submission(assignment, course, instructor, name="Cara")
    _result(v2, leaf_a, instructor, GradingResult.Status.GRADED)

    resp = client.get(
        f"{_next(course, assignment)}?question_id={leaf_a.pk}&after_version_id={v1.pk}"
    )
    body = resp.json()
    assert body["version_id"] == v3.pk
    assert body["position"] == 3

    # Bob is graded, so after Cara the cyclic search wraps to Anna.
    resp = client.get(
        f"{_next(course, assignment)}?question_id={leaf_a.pk}&after_version_id={v3.pk}"
    )
    assert resp.json()["version_id"] == v1.pk

    assert client.get(f"{_next(course, assignment)}?after_version_id=not-an-int").status_code == 400
