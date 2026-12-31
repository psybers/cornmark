"""P09-01 tests: authoritative review totals, statistics, and CSV."""

import csv
import io
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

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

REVIEW_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/review/"
EXPORT_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/review/export/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="ri@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="rt@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="ro@example.com", password="pw")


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
        external_assignment_id="ext-r1",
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
        owner=instructor, provider="fake", base_url=f"fake://rv/{_counter['n']}"
    )
    student = Student.objects.create(
        connection=conn, provider_user_id=f"ru{_counter['n']}", name=name
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    sub = Submission.objects.create(assignment=assignment, enrollment=enrollment, state=state, **kw)
    version = SubmissionVersion.objects.create(
        submission=sub, attempt=1, provider_submission_id=f"r-{sub.pk}"
    )
    return sub, version


def _grade(
    version: SubmissionVersion,
    question: Question,
    actor: User,
    *,
    adjustment: str,
) -> GradingResult:
    """Score = 0 base + adjustment (no items selected)."""
    return services.create_result(
        version=version,
        question=question,
        actor=actor,
        adjustment=adjustment,
    )


def _review_url(course: Course, assignment: Assignment) -> str:
    return REVIEW_URL.format(course=course.pk, assignment=assignment.pk)


def _export_url(course: Course, assignment: Assignment) -> str:
    return EXPORT_URL.format(course=course.pk, assignment=assignment.pk)


# --- dataset math ------------------------------------------------------------


def test_review_totals_match_independent_calculation(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    # Amy: A=8, B=6 -> 14.00 complete. Bob: A=10, B=2 -> 12.00 complete.
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf_a, instructor, adjustment="8.00")
    _grade(v1, leaf_b, instructor, adjustment="6.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf_a, instructor, adjustment="10.00")
    _grade(v2, leaf_b, instructor, adjustment="2.00")
    # Cid: only leaf A graded -> incomplete, never contributes a total.
    _s3, v3 = _submission(assignment, course, instructor, name="Cid")
    _grade(v3, leaf_a, instructor, adjustment="9.00")
    # Missing roster row + excluded row stay out of the statistics.
    _submission(assignment, course, instructor, name="Dee", state=Submission.State.MISSING)
    _submission(assignment, course, instructor, name="Eve", state=Submission.State.EXCLUDED)

    data = services.review_dataset(assignment=assignment)

    # Independent expectations over totals [12.00, 14.00].
    assert data["counts"] == {
        "eligible": 3,
        "incomplete": 1,
        "missing": 1,
        "excluded": 1,
        "import_failed": 0,
        "pending_replacement": 0,
    }
    assert data["complete_count"] == 2
    totals = data["totals"]
    assert totals["count"] == 2
    assert totals["mean"] == "13.00"  # (12+14)/2
    assert totals["median"] == "13.00"
    assert totals["stddev"] == "1.00"  # population: sqrt(((12-13)^2+(14-13)^2)/2)
    assert totals["min"] == "12.00"
    assert totals["max"] == "14.00"

    by_name = {s["student_name"]: s for s in data["students"]}
    assert by_name["Amy"]["total"] == "14.00"
    assert by_name["Bob"]["total"] == "12.00"
    assert by_name["Cid"]["state"] == "incomplete"
    assert by_name["Cid"]["total"] is None  # missing work is not zeroed
    assert by_name["Cid"]["scores"][str(leaf_a.pk)] == "9.00"
    # Name-link targets: complete rows have no ungraded question; Cid's
    # first ungraded leaf is B (A already graded).
    assert by_name["Amy"]["version_id"] == v1.pk
    assert by_name["Amy"]["first_ungraded_question_id"] is None
    assert by_name["Cid"]["version_id"] == v3.pk
    assert by_name["Cid"]["first_ungraded_question_id"] == leaf_b.pk

    # Per-question stats use each leaf's own complete applicable
    # population. Leaf A is graded for all three eligible submissions, so
    # Cid's 9.00 contributes even though Cid is incomplete overall. Leaf B
    # is not fully graded, so its partial distribution stays hidden while
    # its denominator remains visible.
    qa = next(q for q in data["per_question"] if q["question_id"] == leaf_a.pk)
    assert qa["graded"] == 3
    assert qa["applicable"] == 3
    assert qa["complete"] is True
    assert qa["count"] == 3
    assert qa["mean"] == "9.00"  # (8+10+9)/3
    assert qa["min"] == "8.00"
    assert qa["max"] == "10.00"
    qb = next(q for q in data["per_question"] if q["question_id"] == leaf_b.pk)
    assert qb["graded"] == 2
    assert qb["applicable"] == 3
    assert qb["complete"] is False
    assert qb["count"] == 0
    assert qb["mean"] is None

    # Histogram buckets cover both totals exactly once.
    assert sum(b["count"] for b in data["histogram"]) == 2
    assert data["histogram"][0]["count"] == 1  # 12.00 -> first bucket
    assert data["histogram"][-1]["count"] == 1  # 14.00 -> last bucket


def test_review_empty_assignment_has_null_stats(
    course: Course,
    assignment: Assignment,
    instructor: User,
    members: None,
    published: None,
) -> None:
    data = services.review_dataset(assignment=assignment)
    assert data["complete_count"] == 0
    assert data["totals"]["mean"] is None
    assert data["histogram"] == []


def test_fully_graded_question_has_stats_without_complete_submission(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    """A leaf graded for every eligible applicable submission reports its
    own statistics even while another leaf keeps every submission total
    incomplete."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf_a, instructor, adjustment="7.50")

    data = services.review_dataset(assignment=assignment)

    assert data["complete_count"] == 0
    assert data["totals"]["count"] == 0
    assert data["totals"]["mean"] is None
    assert data["histogram"] == []
    per_q = {q["question_id"]: q for q in data["per_question"]}
    qa = per_q[leaf_a.pk]
    assert qa["graded"] == 1
    assert qa["applicable"] == 1
    assert qa["complete"] is True
    assert qa["count"] == 1
    assert qa["mean"] == "7.50"
    assert qa["median"] == "7.50"
    assert qa["stddev"] == "0.00"
    assert qa["min"] == "7.50"
    assert qa["max"] == "7.50"
    qb = per_q[leaf_b.pk]
    assert qb["graded"] == 0
    assert qb["applicable"] == 1
    assert qb["complete"] is False
    assert qb["count"] == 0
    assert qb["mean"] is None


# --- CSV ---------------------------------------------------------------------


def test_review_csv_matches_dataset_and_escapes_formulas(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="=cmd|'/c calc'!A0")
    _grade(v1, leaf_a, instructor, adjustment="8.00")
    _grade(v1, leaf_b, instructor, adjustment="6.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf_a, instructor, adjustment="10.00")
    _grade(v2, leaf_b, instructor, adjustment="2.00")
    _submission(assignment, course, instructor, name="Dee", state=Submission.State.MISSING)

    data = services.review_dataset(assignment=assignment)
    text = services.review_csv(assignment=assignment, dataset=data)
    rows = list(csv.reader(io.StringIO(text)))

    assert rows[0] == [
        "student_name",
        "state",
        "Part A",
        "Part B",
        "total",
        "earned_total",
        "late_penalty",
    ]
    by_name = {r[0].lstrip("'"): r for r in rows[1:]}
    # Formula-leading student name is escaped with a leading apostrophe.
    assert rows[1][0].startswith("'=")
    amy = by_name["=cmd|'/c calc'!A0"]
    assert amy[1] == "complete"
    assert amy[2:4] == ["8.00", "6.00"]
    assert amy[4] == "14.00"  # same authoritative total as the JSON doc
    bob = by_name["Bob"]
    assert bob[4] == "12.00"
    dee = by_name["Dee"]
    assert dee[1] == "missing"
    assert dee[4] == ""  # not zeroed

    # JSON student totals and CSV totals agree row-for-row.
    json_totals = {s["student_name"]: s["total"] for s in data["students"]}
    for r in rows[1:]:
        name = r[0].lstrip("'")
        if name in json_totals:
            assert r[4] == (json_totals[name] or "")


def test_review_csv_uses_real_names_under_anonymous_grading(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    course.anonymous_grading = True
    course.save(update_fields=["anonymous_grading"])
    sub, v = _submission(assignment, course, instructor, name="Zed Real")
    _grade(v, leaf_a, instructor, adjustment="8.00")
    _grade(v, leaf_b, instructor, adjustment="6.00")

    data = services.review_dataset(assignment=assignment)
    # The staff-facing JSON document stays anonymized.
    assert data["students"][0]["student_name"] == sub.display_name
    assert data["students"][0]["student_name"] != "Zed Real"
    assert data["students"][0]["student_name_is_person"] is False
    # The CSV is a permanent record: real names, never anon ids.
    rows = list(csv.reader(io.StringIO(services.review_csv(assignment=assignment, dataset=data))))
    assert rows[1][0] == "Zed Real"


def test_review_csv_escapes_formula_leading_question_titles(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    leaf_a.title = "=cmd|'/c calc'!A0"
    leaf_a.save(update_fields=["title"])
    leaf_b.title = "@SUM(A1:A9)"
    leaf_b.save(update_fields=["title"])

    data = services.review_dataset(assignment=assignment)
    rows = list(csv.reader(io.StringIO(services.review_csv(assignment=assignment, dataset=data))))

    assert rows[0] == [
        "student_name",
        "state",
        "'=cmd|'/c calc'!A0",
        "'@SUM(A1:A9)",
        "total",
        "earned_total",
        "late_penalty",
    ]


def test_gradebook_csv_layout_and_complete_only(
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf_a, instructor, adjustment="8.00")
    _grade(v1, leaf_b, instructor, adjustment="6.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf_a, instructor, adjustment="10.00")
    _grade(v2, leaf_b, instructor, adjustment="2.00")
    # Incomplete (only A graded), missing, and excluded rows get no
    # Canvas row — they have no total to write.
    _s3, v3 = _submission(assignment, course, instructor, name="Cid")
    _grade(v3, leaf_a, instructor, adjustment="9.00")
    _submission(assignment, course, instructor, name="Dee", state=Submission.State.MISSING)
    _submission(assignment, course, instructor, name="Eve", state=Submission.State.EXCLUDED)

    data = services.review_dataset(assignment=assignment)
    rows = list(
        csv.reader(io.StringIO(services.gradebook_csv(assignment=assignment, dataset=data)))
    )

    # Canvas gradebook layout: identity block, Points Possible row,
    # then one row per complete student.
    assert rows[0] == [
        "Student",
        "ID",
        "SIS User ID",
        "SIS Login ID",
        "Section",
        "Exam 1",
    ]
    assert rows[1] == ["Points Possible", "", "", "", "", "20.00"]
    assert len(rows) == 4  # header + points row + Amy + Bob
    by_name = {r[0]: r for r in rows[2:]}
    assert set(by_name) == {"Amy", "Bob"}
    amy = by_name["Amy"]
    assert amy[1].startswith("ru")  # provider user id -> Canvas ID column
    assert amy[2] == "" and amy[3] == "" and amy[4] == ""
    assert amy[5] == "14.00"
    assert by_name["Bob"][5] == "12.00"


def test_gradebook_csv_endpoint_member_readable(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    ta: User,
    outsider: User,
    members: None,
    published: None,
) -> None:
    _s, v = _submission(assignment, course, instructor, name="Api")
    _grade(v, leaf_a, instructor, adjustment="5.00")
    _grade(v, leaf_b, instructor, adjustment="5.00")
    url = (
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/grading/review/gradebook-export/"
    )

    client.force_login(instructor)
    resp = client.get(url)
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("text/csv")
    assert "attachment" in resp["Content-Disposition"]
    assert "Api" in resp.content.decode()

    client.force_login(ta)
    ta_resp = client.get(url)
    assert ta_resp.status_code == 200
    assert "Api" in ta_resp.content.decode()

    client.force_login(outsider)
    assert client.get(url).status_code == 404


# --- API authorization + payload ------------------------------------------------


def test_review_endpoints_authorized(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf_a: Question,
    leaf_b: Question,
    instructor: User,
    ta: User,
    outsider: User,
    members: None,
    published: None,
) -> None:
    _s, v = _submission(assignment, course, instructor, name="Api")
    _grade(v, leaf_a, instructor, adjustment="5.00")
    _grade(v, leaf_b, instructor, adjustment="5.00")

    client.force_login(instructor)
    resp = client.get(_review_url(course, assignment))
    assert resp.status_code == 200
    body = resp.json()
    assert body["totals"]["mean"] == "10.00"
    assert body["counts"]["eligible"] == 1
    qa = next(q for q in body["per_question"] if q["question_id"] == leaf_a.pk)
    assert qa["graded"] == 1
    assert qa["applicable"] == 1
    assert qa["complete"] is True
    assert qa["count"] == 1

    csv_resp = client.get(_export_url(course, assignment))
    assert csv_resp.status_code == 200
    assert csv_resp["Content-Type"].startswith("text/csv")
    assert "attachment" in csv_resp["Content-Disposition"]
    assert "10.00" in csv_resp.content.decode()

    client.force_login(ta)
    assert client.get(_review_url(course, assignment)).status_code == 200
    assert client.get(_export_url(course, assignment)).status_code == 200

    client.force_login(outsider)
    assert client.get(_review_url(course, assignment)).status_code == 404
    assert client.get(_export_url(course, assignment)).status_code == 404
