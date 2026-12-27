"""P09-04 tests: instructor-approved Canvas total-score export.

Covers the Phase 9 gate criteria for export: approved immutable
targets, per-write rechecks (ADR 0036), persisted per-student
outcomes, definite vs ambiguous provider failures (ADR 0035), course-policy
export authorization, and never zeroing missing/incomplete work.
"""

from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.assignments import services as outline_services
from apps.assignments.models import Question
from apps.courses.models import Course, CourseMember
from apps.grading import services
from apps.grading.models import ExportBatch, ExportItem, GradingResult
from apps.jobs.models import Job, JobItem
from apps.jobs.tasks import _run_job_body
from apps.lms import fixtures as lms_fixtures
from apps.lms.adapter import (
    LMSAmbiguousError,
    LMSNotFoundError,
    LMSProviderError,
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
    SubmissionVersion,
)
from apps.lms.pdf_fixtures import PdfPage, build_pdf

EXPORT_URL = "/api/v1/courses/{course}/assignments/{assignment}/grading/export/"
EXPORT_DETAIL_URL = EXPORT_URL + "{batch}/"
EXPORT_RETRY_URL = EXPORT_URL + "{batch}/retry/"
EXPORT_RECONCILE_URL = EXPORT_URL + "{batch}/reconcile/"


def _provider_id(submission: Submission) -> str:
    assert submission.enrollment is not None
    return submission.enrollment.student.provider_user_id


@pytest.fixture(autouse=True)
def _reset_fake_grade_store() -> None:
    reset_grade_store()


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
            adjustment=score,
        )
    else:
        services.update_result(
            result=existing,
            actor=actor,
            expected_revision=existing.revision,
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


def _retry_url(course: Course, assignment: Assignment, batch: int) -> str:
    return EXPORT_RETRY_URL.format(course=course.pk, assignment=assignment.pk, batch=batch)


def _reconcile_url(course: Course, assignment: Assignment, batch: int) -> str:
    return EXPORT_RECONCILE_URL.format(course=course.pk, assignment=assignment.pk, batch=batch)


class _Recorder:
    """Recording adapter stub; ``behavior`` may mutate state per call.

    ``remote`` maps provider user id → remote score for read-back
    (``list_submissions``) during uncertain-write reconciliation.
    """

    provider = "fake"

    def __init__(
        self,
        behavior: Any = None,
        remote: dict[str, Decimal | None] | None = None,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reads: list[tuple[str, str]] = []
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
                "comment": comment,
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
        self.reads.append((course_id, assignment_id))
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


# --- authorization + gating ---------------------------------------------------


@pytest.mark.django_db
def test_restricted_export_denies_ta_and_outsider_gets_404(
    client: Client,
    course: Course,
    assignment: Assignment,
    ta: User,
    outsider: User,
    members: None,
) -> None:
    course.grade_export_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["grade_export_policy"])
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
    """A batch still queued after approval still blocks export.

    Batch creation does not bump ``grading_revision``, so the approval
    stays current — ``start_export`` must check blockers explicitly.
    Candidate packets alone do not block (they are ignored for grading).
    """
    from apps.exams.models import BatchStatus, ExamTemplate, ScanBatch

    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)

    # Now the assignment gains an uploaded-scan batch still queued.
    assignment.ingestion_mode = "uploaded_scans"
    assignment.save(update_fields=["ingestion_mode"])
    template = ExamTemplate.objects.create(assignment=assignment)
    scan_batch = ScanBatch.objects.create(
        template=template,
        object_key="b/x.pdf",
        sha256="a" * 64,
        page_count=2,
        packet_size=2,
        status=BatchStatus.QUEUED,
    )

    resp = client.post(_export_url(course, assignment))
    assert resp.status_code == 409
    assert resp.json()["blockers"][0]["batch_id"] == scan_batch.pk
    assert resp.json()["blockers"][0]["code"] == "batch_pending"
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
    assert items[0].provider_user_id == _provider_id(sub_amy)

    _run_batch(batch)

    assert len(recorder.calls) == 1
    call = recorder.calls[0]
    assert call["course_id"] == "c-ap"
    assert call["assignment_id"] == "ext-ap1"
    assert call["user_id"] == _provider_id(sub_amy)
    assert call["grade"] == Decimal("8.00")
    assert call["comment"] is None  # never send comments by default

    items[0].refresh_from_db()
    assert items[0].status == ExportItem.Status.ACCEPTED
    assert items[0].attempts == 1

    detail = client.get(_detail_url(course, assignment, batch.pk)).json()
    assert detail["status"] == "succeeded"
    assert detail["items"][0]["status"] == "accepted"
    assert detail["items"][0]["version_id"] == v_amy.pk
    assert detail["outcome_counts"]["accepted"] == 1


@pytest.mark.django_db
def test_export_detail_version_link_targets_current_active_attempt(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    sub, original = _submission(assignment, course, instructor, name="Amy")
    _grade(original, leaf, instructor, "8.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    resp = client.post(_export_url(course, assignment))
    assert resp.status_code == 202, resp.content
    batch = ExportBatch.objects.get(pk=resp.json()["id"])

    replacement = SubmissionVersion.objects.create(
        submission=sub, attempt=2, provider_submission_id=f"ap-{sub.pk}-2"
    )

    detail = client.get(_detail_url(course, assignment, batch.pk)).json()
    assert detail["items"][0]["version_id"] == replacement.pk
    assert detail["items"][0]["version_id"] != original.pk


@pytest.mark.django_db
def test_ta_delegated_export_job_is_processed_by_worker(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """ADR 0136: under the default all-staff grade-export policy a fresh
    TA-requested export job must be processed by the worker, not revoked
    by the requester-authorization check (no instructor-owned job is
    involved)."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    client.force_login(instructor)
    _approve(course, assignment, client, instructor)

    client.force_login(ta)
    resp = client.post(_export_url(course, assignment))
    assert resp.status_code == 202, resp.content
    batch = ExportBatch.objects.get(pk=resp.json()["id"])

    _run_batch(batch)

    batch.refresh_from_db()
    assert batch.job is not None
    assert batch.job.status == Job.Status.SUCCEEDED
    item = batch.items.get()
    assert item.status == ExportItem.Status.ACCEPTED
    assert len(recorder.calls) == 1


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
    """An unresolved scan batch appearing mid-export blocks remaining writes."""
    from apps.exams.models import BatchStatus, ExamTemplate, ScanBatch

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
            ScanBatch.objects.create(
                template=template,
                object_key="b/y.pdf",
                sha256="c" * 64,
                page_count=2,
                packet_size=2,
                status=BatchStatus.QUEUED,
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
        _provider_id(_s1): LMSAmbiguousError("timeout"),
        _provider_id(_s2): LMSProviderError("bad request"),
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
    assert [c["user_id"] for c in rec.calls] == [_provider_id(_s3)]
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


@pytest.mark.django_db
def test_export_blocked_for_unlinked_lti_assignment(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
) -> None:
    """An LTI course's CornMark-native (``lms_linked=False``) assignment
    has no LMS write target even though the course is LMS-connected."""
    assignment.lms_linked = False
    assignment.save(update_fields=["lms_linked"])
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _approve(course, assignment, client, instructor)
    resp = client.post(_export_url(course, assignment))
    assert resp.status_code == 409
    assert ExportBatch.objects.count() == 0


# --- retry + reconciliation (P09-05, ADR 0035) ---------------------------------


@pytest.mark.django_db
def test_retry_resends_only_failed_items(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry re-enqueues definite failures only — accepted writes are
    never repeated (PLAN.md Phase 9 / ADR 0035)."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf, instructor, "7.00")
    _s3, v3 = _submission(assignment, course, instructor, name="Cid")
    _grade(v3, leaf, instructor, "6.00")
    bob_id = _provider_id(_s2)

    class _FlakyOnce(_Recorder):
        def __init__(self) -> None:
            super().__init__()
            self.failed: set[str] = set()

        def update_grade(self, *args: Any, **kwargs: Any) -> None:
            user_id = args[2] if len(args) > 2 else kwargs.get("user_id")
            if user_id == bob_id and user_id not in self.failed:
                self.failed.add(user_id)
                raise LMSProviderError("transient rejection")
            super().update_grade(*args, **kwargs)

    rec = _FlakyOnce()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)

    bob = batch.items.get(student_name="Bob")
    assert bob.status == ExportItem.Status.FAILED
    assert batch.items.filter(status=ExportItem.Status.ACCEPTED).count() == 2
    calls_after_first = len(rec.calls)
    assert bob.attempts == 1

    resp = client.post(_retry_url(course, assignment, batch.pk))
    assert resp.status_code == 202, resp.content

    bob.refresh_from_db()
    assert bob.status == ExportItem.Status.PENDING

    _run_batch(batch)

    bob.refresh_from_db()
    assert bob.status == ExportItem.Status.ACCEPTED
    assert bob.attempts == 2
    # Only Bob was written again — the two accepted items were not repeated.
    retried = rec.calls[calls_after_first:]
    assert [c["user_id"] for c in retried] == [bob_id]
    detail = client.get(_detail_url(course, assignment, batch.pk)).json()
    assert detail["outcome_counts"]["accepted"] == 3
    assert detail["status"] == "succeeded"


@pytest.mark.django_db
def test_restricted_retry_rejects_ta_and_stale_state(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Restricted retry is instructor-only and requires the bound approval state."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")

    class _Reject(_Recorder):
        def update_grade(self, *args: Any, **kwargs: Any) -> None:
            raise LMSProviderError("nope")

    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: _Reject())

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    item = batch.items.get()
    assert item.status == ExportItem.Status.FAILED

    course.grade_export_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["grade_export_policy"])
    client.force_login(ta)
    assert client.post(_retry_url(course, assignment, batch.pk)).status_code == 403
    assert client.post(_reconcile_url(course, assignment, batch.pk)).status_code == 403

    # A grading change stales the bound approval -> retry refused.
    client.force_login(instructor)
    _grade(v1, leaf, instructor, "9.00")
    resp = client.post(_retry_url(course, assignment, batch.pk))
    assert resp.status_code == 409
    item.refresh_from_db()
    assert item.status == ExportItem.Status.FAILED  # untouched

    # Nothing retryable on a fresh successful batch -> 409.
    ok = _Recorder()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: ok)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch2 = ExportBatch.objects.order_by("-pk").first()
    assert batch2 is not None and batch2.pk != batch.pk
    _run_batch(batch2)
    resp = client.post(_retry_url(course, assignment, batch2.pk))
    assert resp.status_code == 409

    assert client.post(_retry_url(course, assignment, 999999)).status_code == 404


@pytest.mark.django_db
def test_reconcile_matching_remote_score_marks_accepted(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0035: read-back match → accepted, with no second remote write."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    amy_id = _provider_id(_s1)

    class _Ambiguous(_Recorder):
        def update_grade(self, *args: Any, **kwargs: Any) -> None:
            raise LMSAmbiguousError("timeout after send")

    rec = _Ambiguous()
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    item = batch.items.get()
    assert item.status == ExportItem.Status.UNCERTAIN

    # The write actually landed remotely — read-back proves it.
    rec.remote = {amy_id: Decimal("8.00")}
    resp = client.post(_reconcile_url(course, assignment, batch.pk))
    assert resp.status_code == 200, resp.content
    item.refresh_from_db()
    assert item.status == ExportItem.Status.ACCEPTED
    assert "matches the approved total" in item.error
    # Reconciliation never writes: still exactly one (failed) dispatch.
    assert len(rec.calls) == 0


@pytest.mark.django_db
def test_reconcile_mismatch_marks_failed_then_retry(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0035: definite remote mismatch → failed → eligible for retry."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    amy_id = _provider_id(_s1)

    writes = {"ambiguous": True}

    class _Once(_Recorder):
        def update_grade(self, *args: Any, **kwargs: Any) -> None:
            if writes["ambiguous"]:
                writes["ambiguous"] = False
                raise LMSAmbiguousError("timeout after send")
            super().update_grade(*args, **kwargs)

    rec = _Once(remote={amy_id: Decimal("5.00")})
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    item = batch.items.get()
    assert item.status == ExportItem.Status.UNCERTAIN

    resp = client.post(_reconcile_url(course, assignment, batch.pk))
    assert resp.status_code == 200
    item.refresh_from_db()
    assert item.status == ExportItem.Status.FAILED
    assert "differs from approved" in item.error

    # Now eligible for retry: the write goes through and is accepted.
    resp = client.post(_retry_url(course, assignment, batch.pk))
    assert resp.status_code == 202, resp.content
    _run_batch(batch)
    item.refresh_from_db()
    assert item.status == ExportItem.Status.ACCEPTED
    assert len(rec.calls) == 1  # only the retry wrote


@pytest.mark.django_db
def test_reconcile_absent_submission_and_read_failure(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Absent remote submission → failed; unreadable provider → stays uncertain."""
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf, instructor, "7.00")

    class _Ambiguous(_Recorder):
        def update_grade(self, *args: Any, **kwargs: Any) -> None:
            raise LMSAmbiguousError("timeout")

    rec = _Ambiguous()  # remote={} → both users absent
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    assert batch.items.filter(status=ExportItem.Status.UNCERTAIN).count() == 2

    resp = client.post(_reconcile_url(course, assignment, batch.pk))
    assert resp.status_code == 200
    # Definite absence → failed (retryable), never assumed written.
    assert batch.items.filter(status=ExportItem.Status.FAILED).count() == 2
    assert "no remote submission" in batch.items.first().error  # type: ignore[union-attr]

    # A failed read-back leaves items uncertain rather than guessing.
    batch.items.update(status=ExportItem.Status.UNCERTAIN, error="")

    class _Unreadable(_Recorder):
        def list_submissions(self, *args: Any, **kwargs: Any) -> Any:
            raise LMSProviderError("provider down")

    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: _Unreadable())
    resp = client.post(_reconcile_url(course, assignment, batch.pk))
    assert resp.status_code == 200
    assert batch.items.filter(status=ExportItem.Status.UNCERTAIN).count() == 2
    assert "Reconciliation failed" in batch.items.first().error  # type: ignore[union-attr]


# --- invalidation + provider-target proofs (P09-05 gate) ------------------------


@pytest.mark.django_db
def test_new_scan_batch_blocks_remaining_export_writes(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    settings: Any,
) -> None:
    """A new scan batch mid-export invalidates remaining writes (Phase 9 gate)."""
    from apps.exams import services as exam_services

    settings.PRIVATE_FILE_ROOT = tmp_path / "private"
    Course.objects.filter(pk=course.pk).update(last_roster_sync_at=timezone.now())
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf, instructor, "7.00")

    tpl = exam_services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=lms_fixtures.EXAM_PDF_3PAGE
    )
    exam_services.create_revision(
        template=tpl,
        actor=instructor,
        regions=[{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}],
    )
    tpl.refresh_from_db()
    scan = build_pdf([PdfPage(f"Scan p{i}") for i in range(3)])

    def upload_batch(_user_id: str) -> None:
        exam_services.create_scan_batch(
            template=tpl, actor=instructor, pdf_bytes=scan, filename="new.pdf"
        )

    calls = {"n": 0}

    def behavior(user_id: str) -> None:
        calls["n"] += 1
        if calls["n"] == 1:
            upload_batch(user_id)

    rec = _Recorder(behavior=behavior)
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()

    _run_batch(batch)

    assert len(rec.calls) == 1
    statuses = list(batch.items.order_by("position").values_list("status", flat=True))
    assert statuses == [ExportItem.Status.ACCEPTED, ExportItem.Status.NOT_SENT]
    blocked = batch.items.get(status=ExportItem.Status.NOT_SENT)
    assert "revision_changed" in blocked.error
    # The completed outcome is preserved, not rolled back.
    assert batch.items.get(status=ExportItem.Status.ACCEPTED).attempts == 1


@pytest.mark.django_db
def test_export_targets_canvas_ids_for_imported_and_uploaded_submissions(
    client: Client,
    course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
    tmp_path: Any,
    settings: Any,
) -> None:
    """Payload targets are the provider user + assignment IDs regardless
    of whether the submission came from Canvas import or an uploaded
    exam packet (Phase 9 gate: prove Canvas targets for both)."""
    from apps.exams import matching
    from apps.exams import services as exam_services
    from apps.exams.models import ExamPacket

    settings.PRIVATE_FILE_ROOT = tmp_path / "private"
    assignment.ingestion_mode = "uploaded_scans"
    assignment.save(update_fields=["ingestion_mode"])
    Course.objects.filter(pk=course.pk).update(last_roster_sync_at=timezone.now())

    # Imported submission (Canvas source type).
    sub_imported, v_imported = _submission(assignment, course, instructor, name="Imported")
    _grade(v_imported, leaf, instructor, "8.00")

    # Uploaded-exam submission via the real packet → confirm path.
    student = Student.objects.create(
        connection=connection, provider_user_id="u-scan", name="Scanned"
    )
    enrollment = Enrollment.objects.create(course=course, student=student)
    tpl = exam_services.create_template(
        assignment=assignment, actor=instructor, pdf_bytes=lms_fixtures.EXAM_PDF_3PAGE
    )
    exam_services.create_revision(
        template=tpl,
        actor=instructor,
        regions=[{"kind": "name", "page": 0, "rect": [0.1, 0.1, 0.5, 0.08]}],
    )
    tpl.refresh_from_db()
    scan = build_pdf([PdfPage(f"Scan p{i}") for i in range(3)])
    scan_batch, _ = exam_services.create_scan_batch(
        template=tpl, actor=instructor, pdf_bytes=scan, filename="scan.pdf"
    )
    from apps.jobs.services import create_job

    job, _ = create_job(kind=exam_services.KIND_BATCH_SPLIT, actor=None, course=course)
    item = JobItem.objects.get(job=job, key=str(scan_batch.pk))
    exam_services.split_scan_batch(item, job)
    packet = ExamPacket.objects.get(batch=scan_batch)
    matching.confirm_packet(packet=packet, enrollment=enrollment, actor=instructor)
    packet.refresh_from_db()
    version = packet.submission_versions.get(superseded=False)
    _grade(version, leaf, instructor, "9.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    assert batch.items.count() == 2

    _run_batch(batch)

    targets = {c["user_id"]: c for c in recorder.calls}
    assert targets[_provider_id(sub_imported)]["grade"] == Decimal("8.00")
    assert targets["u-scan"]["grade"] == Decimal("9.00")
    for call in recorder.calls:
        assert call["course_id"] == "c-ap"
        assert call["assignment_id"] == "ext-ap1"
        assert call["comment"] is None
    assert batch.items.filter(status=ExportItem.Status.ACCEPTED).count() == 2


@pytest.mark.django_db
def test_fake_adapter_read_back_sees_recorded_writes() -> None:
    """The fake adapter persists grade payloads across instances so
    read-back reconciliation works like a real LMS (ADR 0035)."""
    from apps.lms.fake import FakeLMSAdapter

    writer = FakeLMSAdapter(connection_id="conn-x")
    writer.update_grade(
        lms_fixtures.COURSE_ID,
        lms_fixtures.ASSIGNMENT_ID,
        "fake-student-001",
        Decimal("87.5"),
    )
    # A fresh instance (as adapter_for_connection builds) still sees it.
    reader = FakeLMSAdapter(connection_id="conn-x")
    subs = reader.list_submissions(lms_fixtures.COURSE_ID, lms_fixtures.ASSIGNMENT_ID).items
    amy = next(s for s in subs if s.user_id == "fake-student-001")
    assert amy.score == Decimal("87.5")
    # Untouched users keep their fixture scores.
    other = next(s for s in subs if s.user_id == "fake-student-004")
    assert other.score == Decimal("0.0")


@pytest.mark.django_db
def test_reconcile_refuses_changed_destination(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reconciliation must read the SAME LMS the write went to.

    If the connection changes after an uncertain write, reading the
    current destination could misstate the original outcome — items
    stay ``uncertain`` with an explanation and no provider read occurs.
    """
    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    amy_id = _provider_id(_s1)

    class _Ambiguous(_Recorder):
        def update_grade(self, *args: Any, **kwargs: Any) -> None:
            raise LMSAmbiguousError("timeout after send")

    rec = _Ambiguous(remote={amy_id: Decimal("8.00")})
    monkeypatch.setattr("apps.lms.registry.adapter_for_connection", lambda conn: rec)

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    item = batch.items.get()
    assert item.status == ExportItem.Status.UNCERTAIN

    # The course reconnects to a different LMS base URL after the write.
    connection = course.lms_connection
    assert connection is not None
    connection.base_url = "fake://different"
    connection.save(update_fields=["base_url"])

    resp = client.post(_reconcile_url(course, assignment, batch.pk))
    assert resp.status_code == 200, resp.content
    item.refresh_from_db()
    assert item.status == ExportItem.Status.UNCERTAIN
    assert "destination" in item.error
    # No read-back was attempted against the wrong LMS.
    assert rec.reads == []


@pytest.mark.django_db
def test_export_cancelled_before_run_marks_items_not_sent(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """Cancelling a pending export job terminates its ExportItems.

    ``request_cancel`` can land before the first worker delivery; the
    worker must still skip pending items so they reach ``not_sent``
    instead of lingering pending for a later export job to resurrect.
    """
    from apps.jobs.services import create_job, request_cancel

    _s1, v1 = _submission(assignment, course, instructor, name="Amy")
    _grade(v1, leaf, instructor, "8.00")
    _s2, v2 = _submission(assignment, course, instructor, name="Bob")
    _grade(v2, leaf, instructor, "7.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    assert batch.items.filter(status=ExportItem.Status.PENDING).count() == 2

    batch.refresh_from_db()
    assert batch.job is not None
    request_cancel(batch.job)
    _run_batch(batch)
    assert batch.job.status == Job.Status.CANCELLED
    assert JobItem.objects.filter(job=batch.job, status=JobItem.Status.PENDING).count() == 0
    for item in batch.items.all():
        assert item.status == ExportItem.Status.NOT_SENT
        assert "cancelled" in item.error
    assert recorder.calls == []

    # A later export job must not resurrect the cancelled items.
    job2, _ = create_job(kind=services.KIND_EXPORT, actor=instructor, course=course)
    for item in batch.items.all():
        assert not JobItem.objects.filter(job=job2, key=str(item.pk)).exists()


# --- P19-04: targeted Canvas re-export after post-export resolutions (ADR 0072) ---

REEXPORT_URL = EXPORT_URL + "reexport/"


def _reexport_url(course: Course, assignment: Assignment) -> str:
    return REEXPORT_URL.format(course=course.pk, assignment=assignment.pk)


def _exam_request(
    assignment: Assignment,
    submission: Submission,
    version: SubmissionVersion,
    question: Question,
    *,
    previous: Any = None,
) -> Any:
    from apps.grading.models import ExamRegradeRequest

    assert submission.enrollment is not None
    return ExamRegradeRequest.objects.create(
        assignment=assignment,
        submission=submission,
        enrollment=submission.enrollment,
        version=version,
        question=question,
        previous=previous,
        reason="I think this was marked wrong",
    )


def _resolve_adjusted(
    assignment: Assignment,
    request: Any,
    actor: User,
    course: Course,
    *,
    score: str,
) -> None:
    from apps.grading import regrade as regrade_services
    from apps.grading.models import GradingResult

    result = GradingResult.objects.get(version=request.version, question=request.question)
    membership = CourseMember.objects.get(course=course, user=actor)
    regrade_services.resolve_exam_regrade_request(
        request=request,
        actor=actor,
        membership=membership,
        outcome="adjusted",
        note="Adjusted after review.",
        expected_revision=result.revision,
        adjustment=score,
    )


@pytest.mark.django_db
def test_post_export_adjusted_resolution_marks_accepted_item(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """ADR 0072: an adjusted resolution that changes an exported total
    flags the student's accepted ExportItem; the preview surfaces the
    divergence count."""
    sub, version = _submission(assignment, course, instructor, name="Amy")
    _grade(version, leaf, instructor, "8.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    item = batch.items.get()
    assert item.status == ExportItem.Status.ACCEPTED
    assert item.needs_reexport is False

    request = _exam_request(assignment, sub, version, leaf)
    _resolve_adjusted(assignment, request, instructor, course, score="9.00")

    item.refresh_from_db()
    assert item.needs_reexport is True
    preview = client.get(
        f"/api/v1/courses/{course.pk}/assignments/{assignment.pk}/grading/review/export-preview/"
    ).json()
    assert preview["needs_reexport"] == 1


@pytest.mark.django_db
def test_net_same_and_reconverged_resolutions_leave_no_mark(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """A resolution that does not change the exported total marks
    nothing; a later resolution that reconverges the total clears the
    mark (ADR 0072 net-same rule)."""
    sub, version = _submission(assignment, course, instructor, name="Amy")
    _grade(version, leaf, instructor, "8.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    item = batch.items.get()

    # Adjusted to the same score: no mark.
    same = _exam_request(assignment, sub, version, leaf)
    _resolve_adjusted(assignment, same, instructor, course, score="8.00")
    item.refresh_from_db()
    assert item.needs_reexport is False

    # Diverge then reconverge: mark set, then cleared.
    first = _exam_request(assignment, sub, version, leaf)
    _resolve_adjusted(assignment, first, instructor, course, score="9.00")
    item.refresh_from_db()
    assert item.needs_reexport is True
    second = _exam_request(assignment, sub, version, leaf, previous=first)
    _resolve_adjusted(assignment, second, instructor, course, score="8.00")
    item.refresh_from_db()
    assert item.needs_reexport is False


@pytest.mark.django_db
def test_restricted_reexport_denies_ta_and_is_scoped_to_marked_students(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    ta: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """Under the restrictive export policy only instructors trigger re-export;
    the batch contains exactly the marked students and overwrites via update_grade."""
    course.grade_export_policy = Course.StaffActionPolicy.INSTRUCTORS_ONLY
    course.save(update_fields=["grade_export_policy"])
    sub_amy, v_amy = _submission(assignment, course, instructor, name="Amy")
    _grade(v_amy, leaf, instructor, "8.00")
    _sub_bob, v_bob = _submission(assignment, course, instructor, name="Bob")
    _grade(v_bob, leaf, instructor, "7.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    assert batch.items.count() == 2
    assert len(recorder.calls) == 2

    request = _exam_request(assignment, sub_amy, v_amy, leaf)
    _resolve_adjusted(assignment, request, instructor, course, score="9.00")

    # TA cannot trigger; instructor gets 409 while the approval is stale.
    client.force_login(ta)
    assert client.post(_reexport_url(course, assignment)).status_code == 403
    client.force_login(instructor)
    assert client.post(_reexport_url(course, assignment)).status_code == 409

    _approve(course, assignment, client, instructor)
    resp = client.post(_reexport_url(course, assignment))
    assert resp.status_code == 202, resp.content
    body = resp.json()
    assert body["reexport"] is True

    reexport = ExportBatch.objects.get(pk=body["id"])
    assert reexport.items.count() == 1
    new_item = reexport.items.get()
    assert new_item.provider_user_id == _provider_id(sub_amy)
    assert new_item.intended_total == Decimal("9.00")

    _run_batch(reexport)
    new_item.refresh_from_db()
    assert new_item.status == ExportItem.Status.ACCEPTED
    # Exactly one new write — Bob was not re-exported.
    assert len(recorder.calls) == 3
    assert recorder.calls[-1]["user_id"] == _provider_id(sub_amy)
    assert recorder.calls[-1]["grade"] == Decimal("9.00")
    # The accepted re-export cleared the stale mark.
    old = ExportItem.objects.get(batch=batch, submission=sub_amy)
    assert old.needs_reexport is False


@pytest.mark.django_db
def test_reexport_rejects_when_nothing_marked(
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
    assert client.post(_reexport_url(course, assignment)).status_code == 409


@pytest.mark.django_db
def test_reexport_catches_divergence_without_regrade_mark(
    client: Client,
    course: Course,
    assignment: Assignment,
    leaf: Question,
    instructor: User,
    members: None,
    published: None,
    recorder: _Recorder,
) -> None:
    """Scoped re-export compares the approved snapshot to the latest
    accepted item — divergence from ANY post-export mutation (here a
    direct grade edit, no regrade request/flag) is still written."""
    _sub, version = _submission(assignment, course, instructor, name="Amy")
    _grade(version, leaf, instructor, "8.00")

    client.force_login(instructor)
    _approve(course, assignment, client, instructor)
    client.post(_export_url(course, assignment))
    batch = ExportBatch.objects.get()
    _run_batch(batch)
    item = batch.items.get()
    assert item.status == ExportItem.Status.ACCEPTED

    # Direct grade edit — no regrade resolution, so no needs_reexport flag.
    _grade(version, leaf, instructor, "9.00")
    item.refresh_from_db()
    assert item.needs_reexport is False

    _approve(course, assignment, client, instructor)
    resp = client.post(_reexport_url(course, assignment))
    assert resp.status_code == 202, resp.content
    reexport = ExportBatch.objects.get(pk=resp.json()["id"])
    assert reexport.items.count() == 1
    assert reexport.items.get().intended_total == Decimal("9.00")
