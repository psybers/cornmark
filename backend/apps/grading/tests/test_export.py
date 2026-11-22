"""P09-04 tests: instructor-approved Canvas total-score export.

Covers the Phase 9 gate criteria for export: approved immutable
targets, per-write rechecks (ADR 0036), persisted per-student
outcomes, definite vs ambiguous provider failures (ADR 0035), no TA
export, and never zeroing missing/incomplete work.
"""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import ExportBatch, ExportItem, GradingResult
from apps.jobs.models import Job, JobItem
from apps.jobs.tasks import _run_job_body
from apps.lms.adapter import LMSAmbiguousError, LMSNotFoundError, LMSProviderError
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionVersion,
)

EXPORT_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/export/"
EXPORT_DETAIL_URL = EXPORT_URL + "{batch}/"


@pytest.fixture
def instructor(db: None) -> User:
    return User.objects.create_user(email="ei@example.com", password="pw")


@pytest.fixture
def ta(db: None) -> User:
    return User.objects.create_user(email="et@example.com", password="pw")


@pytest.fixture
def outsider(db: None) -> User:
    return User.objects.create_user(email="eo@example.com", password="pw")


@pytest.fixture
def connection(db: None, instructor: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=instructor,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://ap1",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="c-ap",
    )


@pytest.fixture
def members(course: Course, instructor: User, ta: User) -> None:
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)


@pytest.fixture
def assignment(course: Course) -> Assignment:
    return Assignment.objects.create(
        course=course,
        external_assignment_id="ext-ap1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


@pytest.fixture
def leaf(assignment: Assignment) -> Question:
    return outline_services.create_question(
        assignment=assignment, title="Part A", points=Decimal("10.00")
    )


@pytest.fixture
def published(assignment: Assignment, leaf: Question, instructor: User) -> None:
    outline_services.create_rubric_entry(
        question=leaf, kind="item", title="Core", points=Decimal("5.00")
    )
    outline_services.publish_outline(assignment=assignment, actor=instructor)


_counter = {"n": 0}


def _submission(
    assignment: Assignment, course: Course, instructor: User, *, name: str, **kw: Any
) -> tuple[Submission, SubmissionVersion]:
    _counter["n"] += 1
    conn = LmsConnection.objects.create(
        owner=instructor, provider="fake", base_url=f"fake://apx/{_counter['n']}"
    )
    student = Student.objects.create(
        connection=conn, provider_user_id=f"apu{_counter['n']}", name=name
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    sub = Submission.objects.create(
        assignment=assignment,
        enrollment=enrollment,
        state=kw.pop("state", Submission.State.SUBMITTED),
        **kw,
    )
    version = SubmissionVersion.objects.create(
        submission=sub, attempt=1, provider_submission_id=f"ap-{sub.pk}"
    )
    return sub, version


def _grade(version: SubmissionVersion, question: Question, actor: User, score: str) -> None:
    existing = GradingResult.objects.filter(version=version, question=question).first()
    if existing is None:
        services.create_result(
            version=version,
            question=question,
            actor=actor,
            status=GradingResult.Status.GRADED,
            adjustment=score,
        )
    else:
        services.update_result(
            result=existing,
            actor=actor,
            expected_revision=existing.revision,
            status=GradingResult.Status.GRADED,
            adjustment=score,
        )


def _approve(course: Course, assignment: Assignment, client: Client, user: User) -> None:
    client.force_login(user)
    resp = client.post(
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/grading/review/approve/"
    )
    assert resp.status_code == 201, resp.content


def _export_url(course: Course, assignment: Assignment) -> str:
    return EXPORT_URL.format(course=course.pk, assignment=assignment.pk)


def _detail_url(course: Course, assignment: Assignment, batch: int) -> str:
    return EXPORT_DETAIL_URL.format(course=course.pk, assignment=assignment.pk, batch=batch)


class _Recorder:
    """Recording adapter stub; ``behavior`` may mutate state per call."""

    provider = "fake"

    def __init__(self, behavior: Any = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.behavior = behavior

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
                "comment": comment,
            }
        )
        if self.behavior is not None:
            self.behavior(user_id)


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)
    return rec


def _run_batch(batch: ExportBatch) -> None:
    batch.refresh_from_db()
    assert batch.job_id is not None
    _run_job_body(batch.job_id)


# --- authorization + gating ---------------------------------------------------


@pytest.mark.django_db
def test_ta_cannot_export_outsider_gets_404(
    client: Client,
    course: Course,
    assignment: Assignment,
    ta: User,
    outsider: User,
    members: None,
) -> None:
    client.force_login(ta)
    assert client.post(_export_url(course, assignment)).status_code == 403
    assert client.get(_export_url(course, assignment)).status_code == 200

    client.force_login(outsider)
    assert client.post(_export_url(course, assignment)).status_code == 404
    assert client.get(_export_url(course, assignment)).status_code == 404


@pytest.mark.django_db
def test_export_requires_current_approval(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")

    client.force_login(instructor)
    # No approval yet -> 409.
    resp = client.post(_export_url(course, assignment))
    assert resp.status_code == 409

    _approve(course, assignment, client, instructor)
    # Stale the approval with a grade change -> 409 again.
    _grade(v1, leaf, instructor, "9.00")
    resp = client.post(_export_url(course, assignment))
    assert resp.status_code == 409


@pytest.mark.django_db
def test_blockers_prevent_export(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    """A candidate packet appearing after approval still blocks export.

    Packet creation does not bump ``grading_revision``, so the approval
    stays current — ``start_export`` must check blockers explicitly.
    """
    from apps.exams.models import BatchStatus, ExamPacket, ExamTemplate, PacketStatus, ScanBatch

    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)

    # Now the assignment gains an unresolved uploaded-scan packet.
    assignment.ingestion_mode = "uploaded_scans"
    assignment.save(update_fields=["ingestion_mode"])
    template = ExamTemplate.objects.create(assignment=assignment)
    scan_batch = ScanBatch.objects.create(
        template=template,
        object_key="b/x.pdf",
        sha256="a" * 64,
        page_count=2,
        packet_size=2,
        status=BatchStatus.READY,
    )
    packet = ExamPacket.objects.create(
        template=template,
        assignment=assignment,
        batch=scan_batch,
        packet_index=0,
        page_map=[0, 1],
        object_key="p/x.pdf",
        sha256="b" * 64,
        status=PacketStatus.CANDIDATE,
        suggestion={"status": "unmatched"},
    )

    resp = client.post(_export_url(course, assignment))
    assert resp.status_code == 409
    assert resp.json()["blockers"][0]["packet_id"] == packet.pk
    assert ExportBatch.objects.count() == 0


# --- happy path + outcomes -----------------------------------------------------


@pytest.mark.django_db
def test_export_writes_approved_totals_only(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    sub_amy, v_amy = _submission(assignment, course, instructor, name="Amy")
    _grade(v_amy, leaf, instructor, "8.00")
    _submission(assignment, course, instructor, name="Bob", state=Submission.State.MISSING)
    _submission(assignment, course, instructor, name="Carol")
    # Carol submitted but ungraded -> incomplete, never exported as zero.

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    resp = client.post(_export_url(course, assignment))
    assert resp.status_code == 202, resp.content
    body = resp.json()
    assert body["status"] in ("pending", "running")

    batch = ExportBatch.objects.get(pk=body["id"])
    # Only Amy is a complete eligible target — one immutable item.
    items = list(batch.items.all())
    assert len(items) == 1
    assert items[0].student_name == "Amy"
    assert items[0].intended_total == Decimal("8.00")
    assert items[0].provider_user_id == sub_amy.enrollment.student.provider_user_id

    _run_batch(batch)

    assert len(recorder.calls) == 1
    call = recorder.calls[0]
    assert call["course_id"] == "c-ap"
    assert call["assignment_id"] == "ext-ap1"
    assert call["user_id"] == sub_amy.enrollment.student.provider_user_id
    assert call["grade"] == Decimal("8.00")
    assert call["comment"] is None  # never send comments by default

    items[0].refresh_from_db()
    assert items[0].status == ExportItem.Status.ACCEPTED
    assert items[0].attempts == 1

    detail = client.get(_detail_url(course, assignment, batch.pk)).json()
    assert detail["status"] == "succeeded"
    assert detail["items"][0]["status"] == "accepted"
    assert detail["outcome_counts"]["accepted"] == 1


@pytest.mark.django_db
def test_export_job_is_deduped_per_course(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    first = ExportBatch.objects.get()
    # A second explicit export creates a second batch but shares the
    # course's single active job (dedup on kind+course).
    client.post(_export_url(course, assignment))
    second = ExportBatch.objects.order_by("-pk").first()
    assert second is not None and second.pk != first.pk
    assert Job.objects.filter(kind=services.KIND_EXPORT, course=course).count() == 1


# --- per-write rechecks (ADR 0036) --------------------------------------------


@pytest.mark.django_db
def test_mid_export_invalidation_blocks_remaining_writes(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A grading change after the first write stops the rest (ADR 0036)."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf, instructor, "7.00")

    calls = {"n": 0}

    def invalidate_on_first(_user_id: str) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            # Simulate a concurrent grade save landing between writes.
            Assignment.objects.filter(pk=assignment.pk).update(
                grading_revision=assignment.grading_revision + 1
            )

    rec = _Recorder(behavior=invalidate_on_first)
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    assert batch.items.count() == 2

    _run_batch(batch)

    # First write accepted; the second recheck saw the new revision.
    assert len(rec.calls) == 1
    statuses = list(batch.items.order_by("position").values_list("status", flat=True))
    assert statuses == [ExportItem.Status.ACCEPTED, ExportItem.Status.NOT_SENT]
    blocked = batch.items.get(status=ExportItem.Status.NOT_SENT)
    assert "revision_changed" in blocked.error


@pytest.mark.django_db
def test_item_total_drift_from_approved_snapshot_blocks_write(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """ADR 0036: the worker compares intended_total to the approved
    snapshot — a mutated item row must never send an unapproved score."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    item = batch.items.get()
    assert item.intended_total == Decimal("8.00")

    # Tamper with the stored target — no grading_revision bump, so the
    # revision/approval checks alone would still pass.
    item.intended_total = Decimal("10.00")
    item.save(update_fields=["intended_total"])

    _run_batch(batch)

    item.refresh_from_db()
    assert item.status == ExportItem.Status.NOT_SENT
    assert "snapshot_mismatch" in item.error
    assert recorder.calls == []


@pytest.mark.django_db
def test_new_blocker_mid_export_stops_writes(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unresolved packet appearing mid-export blocks remaining writes."""
    from apps.exams.models import BatchStatus, ExamPacket, ExamTemplate, PacketStatus, ScanBatch

    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf, instructor, "7.00")
    assignment.ingestion_mode = "uploaded_scans"
    assignment.save(update_fields=["ingestion_mode"])

    calls = {"n": 0}

    def add_blocker(_user_id: str) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            template = ExamTemplate.objects.create(assignment=assignment)
            b = ScanBatch.objects.create(
                template=template,
                object_key="b/y.pdf",
                sha256="c" * 64,
                page_count=2,
                packet_size=2,
                status=BatchStatus.READY,
            )
            ExamPacket.objects.create(
                template=template,
                assignment=assignment,
                batch=b,
                packet_index=0,
                page_map=[0, 1],
                object_key="p/y.pdf",
                sha256="d" * 64,
                status=PacketStatus.CANDIDATE,
                suggestion={"status": "unmatched"},
            )

    rec = _Recorder(behavior=add_blocker)
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()

    _run_batch(batch)

    assert len(rec.calls) == 1
    statuses = list(batch.items.order_by("position").values_list("status", flat=True))
    assert statuses == [ExportItem.Status.ACCEPTED, ExportItem.Status.NOT_SENT]
    assert "blockers_present" in batch.items.get(status=ExportItem.Status.NOT_SENT).error


@pytest.mark.django_db
def test_revoked_requester_marks_items_not_sent_terminally(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """Losing instructor access revokes the job AND its ExportItems.

    ADR 0036: abandoned items must reach a terminal state — pending
    ExportItems would otherwise be resurrected by a later export job.
    """
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    assert batch.items.filter(status=ExportItem.Status.PENDING).count() == 1

    # Instructor loses course access before the worker runs.
    CourseMember.objects.filter(course=course, user=instructor).delete()

    _run_batch(batch)

    batch.refresh_from_db()
    assert batch.job is not None
    assert batch.job.status == Job.Status.FAILED
    item = batch.items.get()
    assert item.status == ExportItem.Status.NOT_SENT
    assert "revoked" in item.error
    assert recorder.calls == []

    # A later export job must not resurrect the abandoned item.
    from apps.jobs.services import create_job

    job2, _ = create_job(kind=services.KIND_EXPORT, actor=instructor, course=course)
    assert not JobItem.objects.filter(job=job2, key=str(item.pk)).exists()

    detail = client.get(_detail_url(course, assignment, batch.pk))
    # Instructor no longer has access -> 404 for reads too.
    assert detail.status_code == 404


# --- provider outcomes (ADR 0035) ----------------------------------------------


@pytest.mark.django_db
def test_uncertain_and_failed_outcomes_are_recorded(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ambiguous provider failure -> uncertain; definite -> failed; no auto-retry."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf, instructor, "7.00")
    _s3, v3 = _submission(assignment, course, instructor, name="Cid")
    _grade(v3, leaf, instructor, "6.00")

    errors = {
        _s1.enrollment.student.provider_user_id: LMSAmbiguousError("timeout"),
        _s2.enrollment.student.provider_user_id: LMSProviderError("bad request"),
        # Cid succeeds.
    }

    class _Flaky(_Recorder):
        def update_grade(
            self,
            course_id: str,
            assignment_id: str,
            user_id: str,
            grade: Decimal,
            comment: str | None = None,
        ) -> None:
            if user_id in errors:
                raise errors[user_id]
            super().update_grade(course_id, assignment_id, user_id, grade, comment)

    rec = _Flaky()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()

    _run_batch(batch)

    by_name = {i.student_name: i.status for i in batch.items.all()}
    assert by_name == {
        "Amy": ExportItem.Status.UNCERTAIN,
        "Bob": ExportItem.Status.FAILED,
        "Cid": ExportItem.Status.ACCEPTED,
    }
    # Only the successful write reached the provider.
    assert [c["user_id"] for c in rec.calls] == [_s3.enrollment.student.provider_user_id]
    detail = client.get(_detail_url(course, assignment, batch.pk)).json()
    assert detail["status"] == "partial"
    assert detail["outcome_counts"]["uncertain"] == 1
    assert detail["outcome_counts"]["failed"] == 1

    # Uncertain items are never auto-retried: a second job run leaves
    # them untouched (only pending items get JobItems).
    _run_batch(batch)
    batch.items.get(student_name="Amy").refresh_from_db()
    assert batch.items.get(student_name="Amy").status == ExportItem.Status.UNCERTAIN


@pytest.mark.django_db
def test_lost_worker_marks_sent_item_uncertain(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """A SENT item (worker lost after dispatch) reconciles to UNCERTAIN."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    item = batch.items.get()
    item.status = ExportItem.Status.SENT
    item.save(update_fields=["status"])

    job_item = JobItem.objects.get(job=batch.job, key=str(item.pk))
    services.export_grade_item(job_item, batch.job)

    item.refresh_from_db()
    assert item.status == ExportItem.Status.UNCERTAIN
    assert recorder.calls == []  # never blindly rewrites


@pytest.mark.django_db
def test_definite_provider_rejection_is_failed(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")

    class _Reject:
        provider = "fake"

        def update_grade(self, *args: Any, **kwargs: Any) -> None:
            raise LMSNotFoundError("unknown assignment")

    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: _Reject())

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)

    item = batch.items.get()
    assert item.status == ExportItem.Status.FAILED
    assert "LMSNotFoundError" in item.error
    detail = client.get(_detail_url(course, assignment, batch.pk)).json()
    assert detail["status"] == "failed"


# --- destination guards ---------------------------------------------------------


@pytest.mark.django_db
def test_export_blocked_without_lms_course_link(
    client: Client,
    instructor: User,
) -> None:
    course2 = Course.objects.create(name="No LMS")
    CourseMember.objects.create(course=course2, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    assignment2 = Assignment.objects.create(
        course=course2,
        external_assignment_id="ext-nl",
        name="Exam",
        points_possible=Decimal("10"),
    )
    leaf2 = outline_services.create_question(
        assignment=assignment2, title="P", points=Decimal("10.00")
    )
    outline_services.create_rubric_entry(
        question=leaf2, kind="item", title="I", points=Decimal("5.00")
    )
    outline_services.publish_outline(assignment=assignment2, actor=instructor)
    _s1, v1 = _submission(assignment2, course2, instructor, name="Amy")
    _grade(v1, leaf2, instructor, "8.00")

    client.force_login(instructor)
    resp = client.post(
        f"/api/v1/courses/{course2.pk}/assignments/{assignment2.pk}/grading/review/approve/"
    )
    assert resp.status_code == 201
    resp = client.post(f"/api/v1/courses/{course2.pk}/assignments/{assignment2.pk}/grading/export/")
    assert resp.status_code == 409
    assert ExportBatch.objects.count() == 0
