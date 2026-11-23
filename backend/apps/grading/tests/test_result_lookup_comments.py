"""P07-02: version result lookup + saved-comment suggestions."""

from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import SavedComment
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)

RESULT_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/versions/{version}/results/"
COMMENTS_URL = (
    "/api/v1/courses/{course}/assignments/{assignment}/grading/questions/{question}/comments/"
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
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Part", points=Decimal("2.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)


def test_version_result_lookup(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    members: None,
) -> None:
    _publish(assignment, instructor, leaf)
    url = RESULT_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk)
    client.force_login(instructor)
    # No result yet -> 404 with the standard error envelope.
    resp = client.get(f"{url}?question_id={leaf.pk}")
    assert resp.status_code == 404
    body = resp.json()
    assert body["code"] == "not_found"
    assert "detail" in body and "request_id" in body
    services.create_result(version=version, question=leaf, actor=instructor, comment="ok")
    resp = client.get(f"{url}?question_id={leaf.pk}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["question_id"] == leaf.pk
    assert body["comment"] == "ok"
    assert body["revision"] == 1
    # Missing question_id -> 400.
    assert client.get(url).status_code == 400


def test_saved_comment_recorded_and_suggested(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    _publish(assignment, instructor, leaf)
    services.create_result(
        version=version, question=leaf, actor=instructor, comment="Show your work."
    )
    row = SavedComment.objects.get()
    assert row.course_id == course.pk
    assert row.question_id == leaf.pk
    assert row.author_id == instructor.pk
    assert row.usage_count == 1

    url = COMMENTS_URL.format(course=course.pk, assignment=assignment.pk, question=leaf.pk)
    client.force_login(ta)
    resp = client.get(url)
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["text"] == "Show your work."
    assert body[0]["usage_count"] == 1
    assert "author_email" not in body[0]

    # Re-saving the same comment on the same version is not a new use:
    # usage_count counts distinct submissions, not saves.
    result = services.result_for_question(version=version, question=leaf)
    assert result is not None
    services.update_result(
        result=result,
        actor=instructor,
        expected_revision=result.revision,
        comment="Show your work.",
    )
    assert SavedComment.objects.count() == 1
    assert SavedComment.objects.get().usage_count == 1


def test_saved_comment_counts_submissions_and_sorts(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    _publish(assignment, instructor, leaf)

    conn = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url="fake://lms-extra"
    )

    def make_version(provider_id: str) -> SubmissionVersion:
        student = Student.objects.create(
            connection=conn, provider_user_id=provider_id, name="Sam Student"
        )
        enrollment = Enrollment.objects.create(course=course, student=student)
        submission = Submission.objects.create(
            assignment=assignment,
            enrollment=enrollment,
            state=Submission.State.SUBMITTED,
        )
        return SubmissionVersion.objects.create(
            submission=submission, attempt=1, provider_submission_id=provider_id
        )

    v2 = make_version("sub-2")
    v3 = make_version("sub-3")

    # "Common" lands on three submissions; "Rare" only on the first.
    for v in (version, v2, v3):
        services.create_result(version=v, question=leaf, actor=instructor, comment="Common note.")
    result = services.result_for_question(version=version, question=leaf)
    assert result is not None
    services.update_result(
        result=result,
        actor=ta,
        expected_revision=result.revision,
        comment="Rare note.",
    )
    # Reusing "Common" repeatedly on one submission still counts once.
    for _ in range(3):
        r2 = services.result_for_question(version=v2, question=leaf)
        assert r2 is not None
        services.update_result(
            result=r2,
            actor=instructor,
            expected_revision=r2.revision,
            comment="Common note.",
        )

    common = SavedComment.objects.get(text="Common note.")
    rare = SavedComment.objects.get(text="Rare note.")
    assert common.usage_count == 3
    assert rare.usage_count == 1

    url = COMMENTS_URL.format(course=course.pk, assignment=assignment.pk, question=leaf.pk)
    client.force_login(instructor)
    body = client.get(url).json()
    # Sorted by distinct-submission usage, most frequent first — not recency.
    assert [c["text"] for c in body] == ["Common note.", "Rare note."]
    assert [c["usage_count"] for c in body] == [3, 1]


def test_saved_comment_scoping_and_blank(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    leaf: Question,
    instructor: User,
    outsider: User,
    members: None,
) -> None:
    _publish(assignment, instructor, leaf)
    # A second leaf gets a saved comment directly to prove question scoping.
    other_q = Question.objects.create(
        assignment=assignment, title="Q2", points=Decimal("0.00"), position=1
    )
    SavedComment.objects.create(
        course=course,
        question=other_q,
        author=instructor,
        text="Other q",
        usage_count=1,
        last_used_at=timezone.now(),
    )
    # Blank/whitespace comments are not recorded.
    result = services.create_result(version=version, question=leaf, actor=instructor, comment="   ")
    assert SavedComment.objects.filter(question=leaf).count() == 0
    services.update_result(
        result=result,
        actor=instructor,
        expected_revision=result.revision,
        comment="Real note",
    )

    url = COMMENTS_URL.format(course=course.pk, assignment=assignment.pk, question=leaf.pk)
    client.force_login(instructor)
    body = client.get(url).json()
    assert [c["text"] for c in body] == ["Real note"]
    # Non-member gets 404.
    client.force_login(outsider)
    assert client.get(url).status_code == 404
