"""P23-02 tests: review, statistics, CSV, and Canvas export parity for
``student_upload`` PDF assignments — including group fan-out (ADR 0073).

The review/statistics/export pipeline is assignment-generic; these
tests pin the behavior PLAN.md Phase 23 requires for PDF submissions:
one graded result set per group fanned out to every member's export
row, approval binding, and reconciliation on the fake LMS adapter.
"""

import csv
import io
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import ExportBatch, ExportItem
from apps.jobs.tasks import _run_job_body
from apps.lms import fixtures as lms_fixtures
from apps.lms.adapter import (
    LMSAmbiguousError,
    ProviderPage,
    ProviderSubmission,
)
from apps.lms.fake import reset_grade_store
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
)
from apps.pdfassignments import groups, uploads
from apps.pdfassignments import services as pdf_services
from apps.pdfassignments.models import PdfAssignment


@pytest.fixture(autouse=True)
def _reset_fake_grade_store() -> None:
    reset_grade_store()


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="pi@example.com", password="pw")


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://p23",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="c-p23",
    )


@pytest.fixture
def members(course: Course, instructor: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)


_counter = {"n": 0}


def _enrollment(course: Course, instructor: User, name: str) -> Enrollment:
    _counter["n"] += 1
    conn = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url=f"fake://p23s/{_counter['n']}"
    )
    student = Student.objects.create(
        connection=conn, provider_user_id=f"ps{_counter['n']}", name=name
    )
    return Enrollment.objects.create(course=course, student=student)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-p23r",
        name="Problem Set 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def pdf(course: Course, assignment: Assignment) -> PdfAssignment:
    # submit_pdf requires the published state (ADR 0098).
    return pdf_services.publish_pdf_assignment(
        pdf=pdf_services.create_pdf_assignment(
            course=course, assignment=assignment, group_submissions=True, group_max_size=3
        )
    )


@pytest.fixture
def leaf(pdf: PdfAssignment) -> Question:
    return outline_services.create_question(
        assignment=pdf.assignment, title="Problem 1", points=Decimal("10.00")
    )


@pytest.fixture
def published(leaf: Question, instructor: User, pdf: PdfAssignment) -> None:
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Core", points=Decimal("10.00")
    )
    outline_services.publish_outline(assignment=pdf.assignment, actor=instructor)


@pytest.fixture
def subjects(
    private_root: Path,
    pdf: PdfAssignment,
    instructor: User,
    course: Course,
    leaf: Question,
    published: None,
) -> dict[str, Any]:
    """One individual submission + one 2-member group submission, both
    fully graded on the single leaf question."""
    enroll_a = _enrollment(course, instructor, "Ada")
    enroll_b = _enrollment(course, instructor, "Ben")
    enroll_c = _enrollment(course, instructor, "Cora")
    v_ind, _ = uploads.submit_pdf(
        pdf=pdf,
        enrollment=enroll_a,
        data=lms_fixtures.EXAM_PDF_3PAGE,
        filename="a.pdf",
    )
    groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_b.pk, enroll_c.pk])
    group_sub = Submission.objects.get(assignment=pdf.assignment, submission_group__isnull=False)
    v_grp, _ = uploads.submit_pdf(
        pdf=pdf,
        enrollment=enroll_b,
        data=lms_fixtures.EXAM_PDF_3PAGE,
        filename="g.pdf",
    )
    assert v_grp.submission_id == group_sub.pk
    services.create_result(version=v_ind, question=leaf, actor=instructor, adjustment="8.00")
    services.create_result(version=v_grp, question=leaf, actor=instructor, adjustment="6.00")
    return {
        "individual": v_ind.submission,
        "group": group_sub,
        "member_ids": {enroll_b.student.provider_user_id, enroll_c.student.provider_user_id},
        "individual_pid": enroll_a.student.provider_user_id,
    }


class _Recorder:
    """Recording adapter stub (same shape as test_export._Recorder)."""

    provider = "fake"

    def __init__(
        self,
        behavior: Any = None,
        remote: dict[str, Decimal | None] | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.behavior = behavior
        self.remote = remote or {}

    def update_grade(
        self,
        course_id: str,
        assignment_id: str,
        user_id: str,
        grade: Decimal,
        comment: str | None = None,
    ) -> None:
        self.calls.append(
            {
                "course_id": course_id,
                "assignment_id": assignment_id,
                "user_id": user_id,
                "grade": grade,
            }
        )
        if self.behavior is not None:
            self.behavior(user_id)

    def list_submissions(
        self,
        course_id: str,
        assignment_id: str,
        page: int = 1,
        per_page: int = 50,
    ) -> ProviderPage[ProviderSubmission]:
        items = [
            ProviderSubmission(
                provider_submission_id=f"remote-{user_id}",
                course_id=course_id,
                assignment_id=assignment_id,
                user_id=user_id,
                attempt=1,
                workflow_state="graded",
                submitted_at=None,
                score=score,
            )
            for user_id, score in self.remote.items()
        ]
        return ProviderPage(items=items, next_page=None)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    return rec


def _run_batch(batch: ExportBatch) -> None:
    batch.refresh_from_db()
    assert batch.job_id is not None
    _run_job_body(batch.job_id)


# --- review dataset / statistics / CSV ---------------------------------------


def test_review_dataset_covers_individual_and_group_subjects(
    pdf: PdfAssignment, leaf: Question, subjects: dict[str, Any]
) -> None:
    dataset = services.review_dataset(assignment=pdf.assignment)
    assert dataset["counts"]["eligible"] == 2
    assert dataset["complete_count"] == 2
    by_name = {s["student_name"]: s for s in dataset["students"]}
    group = subjects["group"]
    group_label = f"Group {group.submission_group_id}"
    assert by_name[group_label]["state"] == "complete"
    assert by_name[group_label]["total"] == "6.00"
    individual = subjects["individual"]
    assert by_name[individual.display_name]["total"] == "8.00"
    # Both rows are fully graded, so the leaf's complete population has n=2.
    assert dataset["per_question"][0]["count"] == 2
    assert dataset["per_question"][0]["mean"] == "7.00"


def test_review_csv_lists_both_subjects(pdf: PdfAssignment, subjects: dict[str, Any]) -> None:
    dataset = services.review_dataset(assignment=pdf.assignment)
    csv_text = services.review_csv(assignment=pdf.assignment, dataset=dataset)
    lines = csv_text.strip().splitlines()
    assert len(lines) == 3  # header + individual + group
    group_label = f"Group {subjects['group'].submission_group_id}"
    assert group_label in csv_text
    # The group row must not leak member identities (ADR 0073).
    assert "Ben" not in csv_text and "Cora" not in csv_text
    group_row = next(line for line in lines if group_label in line)
    assert group_row.rstrip().endswith(",6.00,6.00,0.00")
    assert subjects["individual"].display_name in csv_text


def test_gradebook_csv_fans_group_total_to_members(
    pdf: PdfAssignment, subjects: dict[str, Any]
) -> None:
    """The Canvas CSV mirrors the LMS export: a group submission's total
    lands on every member's gradebook row (ADR 0073)."""
    dataset = services.review_dataset(assignment=pdf.assignment)
    text = services.gradebook_csv(assignment=pdf.assignment, dataset=dataset)
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == [
        "Student",
        "ID",
        "SIS User ID",
        "SIS Login ID",
        "Section",
        pdf.assignment.name,
    ]
    assert rows[1][0] == "Points Possible"
    by_name = {r[0]: r for r in rows[2:]}
    # Ada (individual, 8.00) + Ben and Cora (group members, shared 6.00).
    assert set(by_name) == {"Ada", "Ben", "Cora"}
    assert by_name["Ada"][5] == "8.00"
    assert by_name["Ben"][5] == "6.00"
    assert by_name["Cora"][5] == "6.00"
    # No "Group <id>" pseudo-student row — Canvas has no such user.
    assert not any(r[0].startswith("Group ") for r in rows[2:])


# --- approval + export --------------------------------------------------------


def test_approve_review_snapshots_group_submission(
    client: Client,
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    subjects: dict[str, Any],
) -> None:
    client.force_login(instructor)
    resp = client.post(
        f"/api/v1/courses/{course.pk}/assignments/{pdf.assignment_id}/grading/review/approve/"
    )
    assert resp.status_code == 201, resp.content
    approval = pdf.assignment.review_approvals.get()
    snapshot_ids = {s["submission_id"] for s in approval.snapshot["students"]}
    assert snapshot_ids == {subjects["individual"].pk, subjects["group"].pk}


def test_export_fans_group_total_out_to_every_member(
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    subjects: dict[str, Any],
    recorder: _Recorder,
) -> None:
    services.approve_review(assignment=pdf.assignment, actor=instructor)
    batch = services.start_export(assignment=pdf.assignment, actor=instructor)
    items = list(ExportItem.objects.filter(batch=batch).order_by("position"))
    # One row for the individual + one per group member.
    assert len(items) == 3
    by_pid = {i.provider_user_id: i for i in items}
    assert subjects["individual_pid"] in by_pid
    for pid in subjects["member_ids"]:
        assert pid in by_pid
    group_items = [i for i in items if i.provider_user_id in subjects["member_ids"]]
    assert all(i.submission_id == subjects["group"].pk for i in group_items)
    assert all(i.intended_total == Decimal("6.00") for i in group_items)
    assert by_pid[subjects["individual_pid"]].intended_total == Decimal("8.00")

    _run_batch(batch)
    assert services.export_batch_status(batch) == "succeeded", [
        (i.provider_user_id, i.status, i.error) for i in batch.items.all()
    ]
    # Every member's Canvas row received the shared group total.
    grades = {c["user_id"]: c["grade"] for c in recorder.calls}
    assert grades[subjects["individual_pid"]] == Decimal("8.00")
    for pid in subjects["member_ids"]:
        assert grades[pid] == Decimal("6.00")
    for item in items:
        item.refresh_from_db()
    assert all(i.status == ExportItem.Status.ACCEPTED for i in items)


def test_manual_group_member_is_not_sent_or_written_to_gradebook_csv(
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    subjects: dict[str, Any],
    recorder: _Recorder,
) -> None:
    """Manual roster people remain locally gradable but cannot be written
    as LMS people: their export item terminates NOT_SENT, no adapter write
    is attempted, and the gradebook import CSV omits their local key."""
    manual_pid = sorted(subjects["member_ids"])[0]
    manual_student = Student.objects.get(provider_user_id=manual_pid)
    manual_student.connection = None
    manual_student.manually_added = True
    manual_student.save(update_fields=["connection", "manually_added"])

    services.approve_review(assignment=pdf.assignment, actor=instructor)
    batch = services.start_export(assignment=pdf.assignment, actor=instructor)
    _run_batch(batch)

    manual_item = batch.items.get(provider_user_id=manual_pid)
    assert manual_item.status == ExportItem.Status.NOT_SENT
    assert "roster_row_not_lms_exportable" in manual_item.error
    assert manual_pid not in {c["user_id"] for c in recorder.calls}
    assert len(recorder.calls) == 2  # individual + the provider-backed group member

    rows = list(
        csv.reader(
            io.StringIO(
                services.gradebook_csv(
                    assignment=pdf.assignment,
                    dataset=services.review_dataset(assignment=pdf.assignment),
                )
            )
        )
    )
    assert manual_pid not in {row[1] for row in rows[2:]}
    assert subjects["individual_pid"] in {row[1] for row in rows[2:]}


def test_export_reconciliation_recovers_uncertain_group_write(
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    subjects: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An ambiguous provider failure on one member's write reconciles
    against the remote grade store instead of auto-retrying (ADR 0035)."""
    services.approve_review(assignment=pdf.assignment, actor=instructor)
    batch = services.start_export(assignment=pdf.assignment, actor=instructor)
    group_item = ExportItem.objects.filter(
        batch=batch, provider_user_id__in=subjects["member_ids"]
    ).first()
    assert group_item is not None
    pid = group_item.provider_user_id

    def _ambiguous(user_id: str) -> None:
        if user_id == pid:
            raise LMSAmbiguousError("timeout")

    rec = _Recorder(behavior=_ambiguous)
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    _run_batch(batch)
    member_items = {
        i.provider_user_id: i
        for i in ExportItem.objects.filter(batch=batch, provider_user_id__in=subjects["member_ids"])
    }
    assert len(member_items) == 2
    # Partial state: the ambiguous member is UNCERTAIN while the other
    # member's identical write already landed ACCEPTED.
    assert member_items[pid].status == ExportItem.Status.UNCERTAIN
    other_pid = next(p for p in subjects["member_ids"] if p != pid)
    assert member_items[other_pid].status == ExportItem.Status.ACCEPTED
    group_item = member_items[pid]

    # Remote now reports the write landed; reconciliation accepts it.
    remote = _Recorder()
    remote.remote = {pid: Decimal("6.00")}
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: remote)
    services.reconcile_export(assignment=pdf.assignment, batch_id=batch.pk)
    group_item.refresh_from_db()
    assert group_item.status == ExportItem.Status.ACCEPTED


def test_missing_group_work_is_never_zeroed_on_export(
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    subjects: dict[str, Any],
) -> None:
    """A group that never uploaded produces no export items — its
    members' Canvas rows are never silently zeroed (PLAN.md §3)."""
    enroll_e = _enrollment(course, instructor, "Eli")
    enroll_f = _enrollment(course, instructor, "Fay")
    groups.staff_create_group(pdf=pdf, member_enrollment_ids=[enroll_e.pk, enroll_f.pk])

    dataset = services.review_dataset(assignment=pdf.assignment)
    # The empty group's submission counts as missing, never eligible.
    assert dataset["counts"]["missing"] == 1
    assert dataset["counts"]["eligible"] == 2
    assert dataset["complete_count"] == 2

    services.approve_review(assignment=pdf.assignment, actor=instructor)
    batch = services.start_export(assignment=pdf.assignment, actor=instructor)
    pids = {enroll_e.student.provider_user_id, enroll_f.student.provider_user_id}
    assert not ExportItem.objects.filter(batch=batch, provider_user_id__in=pids).exists()


def test_membership_change_invalidates_review_approval(
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
    subjects: dict[str, Any],
) -> None:
    """ADR 0073: a roster change after approval must invalidate it —
    otherwise export fan-out would silently re-scope to the new roster."""
    services.approve_review(assignment=pdf.assignment, actor=instructor)
    pdf.assignment.refresh_from_db()
    assert services.review_approval_state(assignment=pdf.assignment)["approval_current"]

    group = pdf.submission_groups.get()
    enroll_d = _enrollment(course, instructor, "Dee")
    groups.staff_set_members(
        pdf=pdf,
        group=group,
        member_enrollment_ids=[m.enrollment_id for m in group.members.all()] + [enroll_d.pk],
    )

    pdf.assignment.refresh_from_db()
    state = services.review_approval_state(assignment=pdf.assignment)
    assert state["approval"] is not None
    assert state["approval_current"] is False
    from config.exceptions import ConflictError

    with pytest.raises(ConflictError, match="approval is missing or stale"):
        services.start_export(assignment=pdf.assignment, actor=instructor)


def test_grade_release_supported_for_pdf_assignments(
    client: Client,
    members: None,
    instructor: User,
    course: Course,
    pdf: PdfAssignment,
) -> None:
    """PDF-mapped assignments release through the shared endpoint (ADR 0115)."""
    client.force_login(instructor)
    resp = client.get(
        f"/api/v1/courses/{course.pk}/assignments/{pdf.assignment_id}/grading/release/"
    )
    assert resp.status_code == 200
    doc = resp.json()
    assert doc["supported"] is True
    assert doc["pdf_id"] == pdf.pk
    assert doc["released"] is False
    resp = client.post(
        f"/api/v1/courses/{course.pk}/assignments/{pdf.assignment_id}/grading/release/"
    )
    assert resp.status_code == 200
    assert resp.json()["released"] is True
