"""P07-01 viewer state/rotation API tests."""

import json
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)

WS_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/versions/{version}/workspace/"
VIEW_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/versions/{version}/view/"
ROT_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/files/{file}/rotation/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="vi@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="vt@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="vo@example.com", password="pw")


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
        external_assignment_id="ext-v1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def version(assignment: Assignment, course: Course, instructor: User) -> SubmissionVersion:
    conn = LmsConnection.objects.create(owner=instructor, provider="fake", base_url="fake://v")
    student = Student.objects.create(connection=conn, provider_user_id="u1", name="Stu")
    enrollment = Enrollment.objects.create(course=course, student=student)
    sub = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    v = SubmissionVersion.objects.create(submission=sub, attempt=1, provider_submission_id="p1")
    SubmissionFile.objects.create(
        version=v,
        position=0,
        provider_file_id="f1",
        filename="scan.pdf",
        content_type="application/pdf",
        size_bytes=10,
        object_key="k",
        page_count=3,
        status=SubmissionFile.Status.IMPORTED,
    )
    return v


@pytest.fixture
def question(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Q1", points=Decimal("10.00")
    )


def _json(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    return client.generic(method, url, data=json.dumps(payload), content_type="application/json")


def test_workspace_lists_files(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    instructor: User,
    members: None,
) -> None:
    client.force_login(instructor)
    resp = client.get(WS_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk))
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"]["student_name"] == "Stu"
    assert body["files"][0]["filename"] == "scan.pdf"
    assert body["files"][0]["page_count"] == 3
    # Canvas-imported versions have no packet → no question regions.
    assert body["question_regions"] == {}


def test_workspace_question_regions_for_packet_versions(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    question: Question,
    instructor: User,
    members: None,
) -> None:
    from apps.exams.models import ExamPacket, ExamTemplate, ScanBatch, TemplateRevision

    tpl = ExamTemplate.objects.create(assignment=assignment)
    split_rev = TemplateRevision.objects.create(
        template=tpl,
        revision=1,
        object_key="t0",
        sha256="0" * 64,
        page_count=3,
        page_dimensions=[],
        regions=[{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.05]}],
    )
    rev = TemplateRevision.objects.create(
        template=tpl,
        revision=2,
        object_key="t",
        sha256="t" * 64,
        page_count=3,
        page_dimensions=[],
        regions=[
            {"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.05]},
            {
                "kind": "question",
                "page": 1,
                "question_id": question.pk,
                "rect": [0.1, 0.2, 0.8, 0.3],
            },
            {
                "kind": "question",
                "page": 0,
                "question_id": question.pk,
                "rect": [0.1, 0.6, 0.8, 0.2],
            },
            # Beyond the packet's page count — must be dropped.
            {
                "kind": "question",
                "page": 9,
                "question_id": question.pk,
                "rect": [0.1, 0.6, 0.8, 0.2],
            },
        ],
    )
    tpl.current_revision = rev
    tpl.save(update_fields=["current_revision"])
    batch = ScanBatch.objects.create(
        template=tpl,
        object_key="b",
        sha256="b" * 64,
        page_count=3,
        packet_size=3,
        # Packets were split against the older revision; question regions
        # on the current revision must still apply.
        split_revision=split_rev,
    )
    packet = ExamPacket.objects.create(
        template=tpl,
        assignment=assignment,
        batch=batch,
        packet_index=0,
        page_map=[0, 1, 2],
        object_key="p",
        sha256="p" * 64,
    )
    version.exam_packet = packet
    version.save(update_fields=["exam_packet"])

    client.force_login(instructor)
    resp = client.get(WS_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk))
    assert resp.status_code == 200
    regions = resp.json()["question_regions"]
    # Sorted by template page; name regions never appear.
    assert regions == {
        str(question.pk): [
            {"page": 0, "rect": [0.1, 0.6, 0.8, 0.2]},
            {"page": 1, "rect": [0.1, 0.2, 0.8, 0.3]},
        ]
    }


def test_viewer_state_roundtrip_and_isolation(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    question: Question,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    file_id = version.files.get().pk
    client.force_login(instructor)
    url = VIEW_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk)
    # No saved view yet.
    assert client.get(f"{url}?question_id={question.pk}").status_code == 404
    resp = _json(
        client,
        "PUT",
        url,
        {
            "question_id": question.pk,
            "file_id": file_id,
            "page": 2,
            "zoom": "1.50",
            "anchor_x": "0.25",
            "anchor_y": "0.75",
        },
    )
    assert resp.status_code == 200, resp.json()
    got = client.get(f"{url}?question_id={question.pk}").json()
    assert got == {
        "file_id": file_id,
        "page": 2,
        "zoom": "1.50",
        "anchor_x": "0.2500",
        "anchor_y": "0.7500",
    }
    # Saved view is per-user: the TA sees none.
    client.force_login(ta)
    assert client.get(f"{url}?question_id={question.pk}").status_code == 404


def test_viewer_state_validation(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    question: Question,
    instructor: User,
    members: None,
) -> None:
    file_id = version.files.get().pk
    client.force_login(instructor)
    url = VIEW_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk)
    base = {
        "question_id": question.pk,
        "file_id": file_id,
        "page": 1,
        "zoom": "1.00",
        "anchor_x": "0.5",
        "anchor_y": "0.5",
    }
    for patch in (
        {"page": 99},
        {"zoom": "9.00"},
        {"anchor_x": "1.5"},
        {"file_id": 99999},
        {"bogus": 1},
    ):
        resp = _json(client, "PUT", url, {**base, **patch})
        assert resp.status_code == 400, patch
    # Anchors store at 4dp: fractional coordinates the viewer actually
    # produces are accepted; finer precision is still rejected.
    resp = _json(
        client,
        "PUT",
        url,
        {**base, "anchor_x": "0.5123", "anchor_y": "0.0049"},
    )
    assert resp.status_code == 200, resp.json()
    got = client.get(f"{url}?question_id={question.pk}").json()
    assert got["anchor_x"] == "0.5123"
    assert got["anchor_y"] == "0.0049"
    resp = _json(
        client,
        "PUT",
        url,
        {**base, "anchor_x": "0.51234"},
    )
    assert resp.status_code == 400
    # Missing question_id -> 400.
    resp = _json(client, "PUT", url, {k: v for k, v in base.items() if k != "question_id"})
    assert resp.status_code == 400


def test_file_rotation_roundtrip(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    instructor: User,
    ta: User,
    members: None,
) -> None:
    file_id = version.files.get().pk
    url = ROT_URL.format(course=course.pk, assignment=assignment.pk, file=file_id)
    client.force_login(instructor)
    assert client.get(url).json()["rotation"] == 0
    resp = _json(client, "PUT", url, {"rotation": 90})
    assert resp.status_code == 200
    assert client.get(url).json()["rotation"] == 90
    # Per-user: TA still sees default.
    client.force_login(ta)
    assert client.get(url).json()["rotation"] == 0
    # Invalid rotation rejected.
    resp = _json(client, "PUT", url, {"rotation": 45})
    assert resp.status_code == 400


def test_viewer_endpoints_authz(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    question: Question,
    instructor: User,
    outsider: User,
    members: None,
) -> None:
    file_id = version.files.get().pk
    ws = WS_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk)
    view = VIEW_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk)
    rot = ROT_URL.format(course=course.pk, assignment=assignment.pk, file=file_id)
    client.force_login(outsider)
    assert client.get(ws).status_code == 404
    assert client.get(f"{view}?question_id={question.pk}").status_code == 404
    assert client.get(rot).status_code == 404
    # TA member may read/write viewer state (TAs grade).
    client.force_login(User.objects.get(email="vt@example.com"))
    assert client.get(ws).status_code == 200
    resp = _json(
        client,
        "PUT",
        view,
        {
            "question_id": question.pk,
            "file_id": file_id,
            "page": 1,
            "zoom": "1.00",
            "anchor_x": "0.5",
            "anchor_y": "0.5",
        },
    )
    assert resp.status_code == 200


def test_workspace_reports_per_leaf_statuses(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    question: Question,
    instructor: User,
    members: None,
) -> None:
    from apps.grading import services as grading_services

    outline_services.create_rubric_entry(
        question=question, kind="item", title="Part", points=Decimal("2.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    client.force_login(instructor)
    grading_services.create_result(
        version=version,
        question=question,
        actor=instructor,
    )
    resp = client.get(WS_URL.format(course=course.pk, assignment=assignment.pk, version=version.pk))
    assert resp.status_code == 200
    results = {row["question_id"]: row["status"] for row in resp.json()["results"]}
    assert results == {question.pk: "graded"}


QUEUE_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/queue/"


def test_grading_queue_orders_versions_and_reports_graded(
    client: Client,
    course: Course,
    assignment: Assignment,
    version: SubmissionVersion,
    question: Question,
    instructor: User,
    members: None,
) -> None:
    from apps.grading import services as grading_services

    # Second gradable submission whose name sorts before "Stu".
    conn = LmsConnection.objects.get(owner=instructor)
    amy = Student.objects.create(connection=conn, provider_user_id="u2", name="Amy")
    amy_sub = Submission.objects.create(
        assignment=assignment,
        enrollment=Enrollment.objects.create(course=course, student=amy),
        state=Submission.State.SUBMITTED,
    )
    SubmissionVersion.objects.create(submission=amy_sub, attempt=1, provider_submission_id="p2")
    # A non-submitted submission must not appear in the queue.
    missing_student = Student.objects.create(connection=conn, provider_user_id="u3", name="Zed")
    Submission.objects.create(
        assignment=assignment,
        enrollment=Enrollment.objects.create(course=course, student=missing_student),
        state=Submission.State.MISSING,
    )

    outline_services.create_rubric_entry(
        question=question, kind="item", title="Part", points=Decimal("2.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)
    grading_services.create_result(version=version, question=question, actor=instructor)

    client.force_login(instructor)
    resp = client.get(QUEUE_URL.format(course=course.pk, assignment=assignment.pk))
    assert resp.status_code == 200
    rows = resp.json()["versions"]
    assert [r["student_name"] for r in rows] == ["Amy", "Stu"]
    assert rows[0]["graded_question_ids"] == []
    assert rows[1]["graded_question_ids"] == [question.pk]
    assert rows[1]["version_id"] == version.pk
