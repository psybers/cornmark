"""Submission import tests (P02-05).

Covers: logical per-student submissions, immutable attempt versions with
ordered file records, missing/unsupported/import-failed/pending-
replacement distinction, idempotent re-imports, partial failures,
pagination, cancellation, job-item expansion, and the worker path.
File *bytes* are owned by P02-06; these tests assert record-level state.
"""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

import pytest
from django.test import Client

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.jobs import services
from apps.jobs.models import Job, JobItem
from apps.jobs.tasks import _run_job_body
from apps.lms import sync
from apps.lms.adapter import (
    ProviderFile,
    ProviderPage,
    ProviderSubmission,
)
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)

_SUBMITTED_AT = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


class _FakeSubmissionAdapter:
    """Scripted adapter returning paginated submission pages."""

    provider = "fake"
    connection_id = "1"

    def __init__(
        self,
        submissions_pages: list[list[ProviderSubmission]] | None = None,
        rate_limit_pages: set[int] | None = None,
    ) -> None:
        self._pages = submissions_pages or [[]]
        self._rate_limit_pages = rate_limit_pages or set()
        self.submission_calls = 0

    def set_pages(self, pages: list[list[ProviderSubmission]]) -> None:
        """Replace the scripted submission pages (simulates provider drift)."""
        self._pages = pages

    def get_self(self) -> Any:
        raise NotImplementedError

    def list_courses(self, page: int = 1, per_page: int = 50) -> Any:
        raise NotImplementedError

    def list_assignments(self, course_id: str, page: int = 1, per_page: int = 50) -> Any:
        raise NotImplementedError

    def list_roster(self, course_id: str, page: int = 1, per_page: int = 50) -> Any:
        raise NotImplementedError

    def list_submissions(
        self, course_id: str, assignment_id: str, page: int = 1, per_page: int = 50
    ) -> ProviderPage[ProviderSubmission]:
        self.submission_calls += 1
        if page in self._rate_limit_pages:
            from apps.lms.adapter import LMSRateLimitError

            raise LMSRateLimitError("slow down")
        idx = page - 1
        items = self._pages[idx] if idx < len(self._pages) else []
        next_page = page + 1 if idx + 1 < len(self._pages) else None
        return ProviderPage(items=items, next_page=next_page)

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes:
        return b""

    def update_grade(self, *args: Any, **kwargs: Any) -> None:
        pass


def _provider_id(submission: Submission) -> str:
    assert submission.enrollment is not None
    return submission.enrollment.student.provider_user_id


@pytest.fixture
def owner(db: None) -> User:
    return User.objects.create_user(email="owner@example.com", password="pw")


@pytest.fixture
def connection(db: None, owner: User) -> LmsConnection:
    return LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="https://fake.example.com",
        status=LmsConnection.Status.ACTIVE,
    )


@pytest.fixture
def linked_course(db: None, connection: LmsConnection) -> Course:
    return Course.objects.create(
        name="Bio 101",
        lms_connection=connection,
        external_course_id="c1",
    )


@pytest.fixture
def assignment(linked_course: Course) -> Assignment:
    return Assignment.objects.create(
        course=linked_course,
        external_assignment_id="ext-a1",
        name="Exam 1",
        points_possible=Decimal("10"),
    )


def _student(connection: LmsConnection, provider_user_id: str, name: str = "Student") -> Student:
    return Student.objects.create(
        connection=connection, provider_user_id=provider_user_id, name=name
    )


def _enrollment(
    course: Course, student: Student, state: str = Enrollment.State.ACTIVE
) -> Enrollment:
    return Enrollment.objects.create(course=course, student=student, state=state)


def _provider_file(
    file_id: str, filename: str = "exam.pdf", content_type: str = "application/pdf"
) -> ProviderFile:
    return ProviderFile(
        provider_file_id=file_id,
        filename=filename,
        content_type=content_type,
        size_bytes=1024,
        attempt=1,
    )


def _provider_submission(
    sub_id: str,
    user_id: str,
    *,
    attempt: int = 1,
    workflow_state: str = "submitted",
    score: Decimal | None = None,
    excused: bool = False,
    files: tuple[ProviderFile, ...] = (),
    assignment_id: str = "ext-a1",
) -> ProviderSubmission:
    return ProviderSubmission(
        provider_submission_id=sub_id,
        course_id="c1",
        assignment_id=assignment_id,
        user_id=user_id,
        attempt=attempt,
        workflow_state=workflow_state,
        submitted_at=_SUBMITTED_AT,
        score=score,
        excused=excused,
        files=files,
    )


def _install_adapter(monkeypatch: pytest.MonkeyPatch, adapter: _FakeSubmissionAdapter) -> None:
    monkeypatch.setattr("apps.lms.sync.adapter_for_connection", lambda conn: adapter)
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)


def _run_import(
    course: Course,
    assignment: Assignment,
    adapter: _FakeSubmissionAdapter,
    monkeypatch: pytest.MonkeyPatch,
) -> JobItem:
    _install_adapter(monkeypatch, adapter)
    # create_job expands the kind into per-assignment items and dedups
    # repeat calls onto the same active job — matching production.
    job, _created = services.create_job(kind=sync.KIND_SUBMISSION_IMPORT, actor=None, course=course)
    item = JobItem.objects.get(job=job, key=f"assignment:{assignment.pk}")
    sync.sync_submission_import(item, job)
    item.refresh_from_db()
    return item


# --- import behavior ---------------------------------------------------------


@pytest.mark.django_db
def test_import_creates_submissions_versions_and_ordered_files(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1", "Amy")
    s2 = _student(connection, "u2", "Ben")
    _enrollment(linked_course, s1)
    _enrollment(linked_course, s2)
    adapter = _FakeSubmissionAdapter(
        [
            [
                _provider_submission(
                    "ps-1",
                    "u1",
                    files=(
                        _provider_file("f-a", "part-a.pdf"),
                        _provider_file("f-b", "notes.txt", "text/plain"),
                    ),
                ),
                _provider_submission("ps-2", "u2", workflow_state="graded", score=Decimal("0.0")),
            ]
        ]
    )
    item = _run_import(linked_course, assignment, adapter, monkeypatch)
    assert item.error == ""

    subs = {_provider_id(s): s for s in Submission.objects.all()}
    assert set(subs) == {"u1", "u2"}
    assert subs["u1"].state == Submission.State.SUBMITTED
    assert subs["u1"].pending_replacement is False

    v1 = subs["u1"].versions.get()
    assert v1.attempt == 1
    assert v1.provider_submission_id == "ps-1"
    assert v1.source_type == SubmissionVersion.SourceType.LMS
    files = list(v1.files.order_by("position"))
    assert [f.position for f in files] == [0, 1]
    assert files[0].status == SubmissionFile.Status.PENDING
    assert files[0].object_key is None and files[0].sha256 is None
    assert files[0].provider_file_id == "f-a"
    assert files[1].status == SubmissionFile.Status.UNSUPPORTED

    v2 = subs["u2"].versions.get()
    assert v2.score == Decimal("0.0")
    assert v2.excused is False


@pytest.mark.django_db
def test_missing_reconciliation_and_inactive_enrollments(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    s2 = _student(connection, "u2")
    s3 = _student(connection, "u3")
    _enrollment(linked_course, s1)
    _enrollment(linked_course, s2)
    _enrollment(linked_course, s3, state=Enrollment.State.INACTIVE)
    adapter = _FakeSubmissionAdapter([[_provider_submission("ps-1", "u1")]])
    _run_import(linked_course, assignment, adapter, monkeypatch)

    by_student = {
        _provider_id(s): s.state for s in Submission.objects.filter(assignment=assignment)
    }
    # Active enrollments without provider work are missing; the inactive
    # enrollment gets no row at all.
    assert by_student == {"u1": Submission.State.SUBMITTED, "u2": Submission.State.MISSING}


@pytest.mark.django_db
def test_reimport_is_idempotent(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter(
        [
            [
                _provider_submission(
                    "ps-1",
                    "u1",
                    files=(
                        _provider_file("f-a"),
                        _provider_file("f-b"),
                    ),
                )
            ]
        ]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    counts = (
        Submission.objects.count(),
        SubmissionVersion.objects.count(),
        SubmissionFile.objects.count(),
    )
    assignment.refresh_from_db()
    revision_after_import = assignment.grading_revision
    assert revision_after_import == 1
    _run_import(linked_course, assignment, adapter, monkeypatch)
    assert (
        Submission.objects.count(),
        SubmissionVersion.objects.count(),
        SubmissionFile.objects.count(),
    ) == counts
    assignment.refresh_from_db()
    assert assignment.grading_revision == revision_after_import


@pytest.mark.django_db
def test_resubmission_preserves_history_and_flags_pending_replacement(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    s2 = _student(connection, "u2")
    _enrollment(linked_course, s1)
    _enrollment(linked_course, s2)
    adapter = _FakeSubmissionAdapter(
        [
            [
                _provider_submission(
                    "ps-1a", "u1", attempt=1, files=(_provider_file("f-v1", "attempt-1.pdf"),)
                ),
                _provider_submission("ps-2", "u2"),
            ]
        ]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    sub1 = Submission.objects.get(enrollment__student=s1)
    assert sub1.pending_replacement is False
    assignment.refresh_from_db()
    revision_after_first_import = assignment.grading_revision

    # Provider now reports attempt 2 for u1; u2 is unchanged.
    adapter.set_pages(
        [
            [
                _provider_submission(
                    "ps-1a", "u1", attempt=1, files=(_provider_file("f-v1", "attempt-1.pdf"),)
                ),
                _provider_submission(
                    "ps-1b",
                    "u1",
                    attempt=2,
                    files=(_provider_file("f-v2", "attempt-2.pdf"),),
                ),
                _provider_submission("ps-2", "u2"),
            ]
        ]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)

    sub1.refresh_from_db()
    assignment.refresh_from_db()
    assert assignment.grading_revision == revision_after_first_import + 1
    assert sub1.pending_replacement is True
    versions = {v.attempt: v for v in sub1.versions.all()}
    assert set(versions) == {1, 2}
    # Attempt 1's file record is untouched.
    assert versions[1].files.get().provider_file_id == "f-v1"
    assert versions[2].files.get().provider_file_id == "f-v2"
    # Single-attempt submissions are not flagged.
    assert Submission.objects.get(enrollment__student=s2).pending_replacement is False


@pytest.mark.django_db
def test_reimport_after_acknowledgment_does_not_reflag_same_replacement(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acknowledgment — not merely the presence of two attempts — is the
    baseline for later re-imports. Only a provider attempt created after
    that decision may flag pending replacement again."""
    from apps.grading import services as grading_services

    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter([[_provider_submission("ps-1a", "u1", attempt=1)]])
    _run_import(linked_course, assignment, adapter, monkeypatch)
    adapter.set_pages(
        [
            [
                _provider_submission("ps-1a", "u1", attempt=1),
                _provider_submission("ps-1b", "u1", attempt=2),
            ]
        ]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    submission = Submission.objects.get()
    assert submission.pending_replacement is True

    grading_services.acknowledge_attempt(submission=submission, actor=owner)
    submission.refresh_from_db()
    assert submission.pending_replacement is False
    assignment.refresh_from_db()
    acknowledged_revision = assignment.grading_revision

    _run_import(linked_course, assignment, adapter, monkeypatch)
    submission.refresh_from_db()
    assignment.refresh_from_db()
    assert submission.pending_replacement is False
    assert assignment.grading_revision == acknowledged_revision


@pytest.mark.django_db
def test_late_arriving_score_updates_existing_version(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter([[_provider_submission("ps-1", "u1")]])
    _run_import(linked_course, assignment, adapter, monkeypatch)
    version = SubmissionVersion.objects.get()
    assert version.score is None

    adapter.set_pages(
        [[_provider_submission("ps-1", "u1", workflow_state="graded", score=Decimal("8.5"))]]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    version.refresh_from_db()
    assert version.score == Decimal("8.5")
    assert SubmissionVersion.objects.count() == 1


@pytest.mark.django_db
def test_excused_reimport_bumps_grading_revision_once(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Excused state controls grading/export eligibility, so a provider
    re-import that changes it invalidates review approval exactly like a
    grading mutation; repeating the same excused state does not."""
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter([[_provider_submission("ps-1", "u1")]])
    _run_import(linked_course, assignment, adapter, monkeypatch)
    assignment.refresh_from_db()
    revision_after_import = assignment.grading_revision

    adapter.set_pages(
        [[_provider_submission("ps-1", "u1", workflow_state="excused", excused=True)]]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    assignment.refresh_from_db()
    assert SubmissionVersion.objects.get().excused is True
    assert assignment.grading_revision == revision_after_import + 1

    _run_import(linked_course, assignment, adapter, monkeypatch)
    assignment.refresh_from_db()
    assert assignment.grading_revision == revision_after_import + 1


@pytest.mark.django_db
def test_import_error_transition_bumps_and_recovery_bumps_grading_revision(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review/import-failed counts are bound into approval snapshots, so
    entering and leaving that state must invalidate export freshness."""
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter(
        [[_provider_submission("ps-bad", "u1", score=Decimal("10.005"))]]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    assignment.refresh_from_db()
    failed_revision = assignment.grading_revision
    assert failed_revision == 1
    assert Submission.objects.get().import_error is not None

    adapter.set_pages([[_provider_submission("ps-bad", "u1", score=Decimal("10.00"))]])
    _run_import(linked_course, assignment, adapter, monkeypatch)
    assignment.refresh_from_db()
    assert Submission.objects.get().import_error is None
    assert assignment.grading_revision == failed_revision + 1


@pytest.mark.django_db
def test_known_provider_id_changing_attempt_is_a_conflict(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provider submission ID must keep its attempt number; a changed
    attempt on a known ID is a per-record conflict, not a silent update."""
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter(
        [[_provider_submission("ps-1", "u1", attempt=1, files=(_provider_file("f-v1"),))]]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    version = SubmissionVersion.objects.get()
    assert version.attempt == 1

    adapter.set_pages(
        [[_provider_submission("ps-1", "u1", attempt=2, files=(_provider_file("f-v2"),))]]
    )
    item = _run_import(linked_course, assignment, adapter, monkeypatch)

    version.refresh_from_db()
    assert version.attempt == 1  # immutable — never rewritten
    assert SubmissionVersion.objects.count() == 1
    assert version.files.get().provider_file_id == "f-v1"
    sub = Submission.objects.get()
    assert sub.import_error is not None
    assert "changed attempt" in sub.import_error
    assert "changed attempt" in item.error


@pytest.mark.django_db
def test_reimport_never_downgrades_file_status(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Status records our pipeline state, not provider metadata: a file
    already cached by P02-06 stays IMPORTED even if the provider later
    reports a non-PDF content type."""
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter(
        [[_provider_submission("ps-1", "u1", files=(_provider_file("f-a"),))]]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    cached = SubmissionFile.objects.get()
    # Simulate the P02-06 byte cache having completed for this file.
    SubmissionFile.objects.filter(pk=cached.pk).update(
        status=SubmissionFile.Status.IMPORTED,
        object_key="cached/f-a.pdf",
        sha256="ab" * 32,
    )

    adapter.set_pages(
        [
            [
                _provider_submission(
                    "ps-1",
                    "u1",
                    files=(_provider_file("f-a", content_type="text/plain"),),
                )
            ]
        ]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)

    cached.refresh_from_db()
    assert cached.status == SubmissionFile.Status.IMPORTED
    assert cached.object_key == "cached/f-a.pdf"
    assert cached.sha256 == "ab" * 32
    # Provider metadata still refreshes.
    assert cached.content_type == "text/plain"


@pytest.mark.django_db
def test_pagination_fetches_all_pages(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    students = [_student(connection, f"u{i}") for i in range(3)]
    for s in students:
        _enrollment(linked_course, s)
    adapter = _FakeSubmissionAdapter(
        [
            [_provider_submission("ps-1", "u0")],
            [_provider_submission("ps-2", "u1")],
            [_provider_submission("ps-3", "u2")],
        ]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    assert SubmissionVersion.objects.count() == 3
    assert adapter.submission_calls == 3


@pytest.mark.django_db
def test_partial_failure_records_import_error_without_blocking_others(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    s2 = _student(connection, "u2")
    _enrollment(linked_course, s1)
    _enrollment(linked_course, s2)
    adapter = _FakeSubmissionAdapter(
        [
            [
                _provider_submission("ps-bad", "u1", score=Decimal("10.005")),
                _provider_submission("ps-ok", "u2", score=Decimal("7.25")),
            ]
        ]
    )
    item = _run_import(linked_course, assignment, adapter, monkeypatch)

    bad = Submission.objects.get(enrollment__student=s1)
    assert bad.state == Submission.State.MISSING  # failed before upgrade
    assert bad.import_error is not None
    assert "decimal places" in bad.import_error
    good = Submission.objects.get(enrollment__student=s2)
    assert good.state == Submission.State.SUBMITTED
    assert good.import_error is None
    assert "decimal places" in item.error

    # A clean re-import clears the stale error once the provider fixes it.
    adapter.set_pages([[_provider_submission("ps-bad", "u1", score=Decimal("9"))]])
    _run_import(linked_course, assignment, adapter, monkeypatch)
    bad.refresh_from_db()
    assert bad.import_error is None
    assert bad.state == Submission.State.SUBMITTED


@pytest.mark.django_db
def test_attempt_conflict_and_unknown_user_are_data_errors(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter(
        [
            [
                _provider_submission("ps-a", "u1", attempt=1),
                # Same attempt number, different provider submission ID.
                _provider_submission("ps-b", "u1", attempt=1),
                # Provider user with no course enrollment.
                _provider_submission("ps-x", "ghost"),
            ]
        ]
    )
    item = _run_import(linked_course, assignment, adapter, monkeypatch)
    sub = Submission.objects.get(enrollment__student=s1)
    assert sub.versions.count() == 1
    assert sub.import_error is not None
    assert "conflicts" in sub.import_error
    assert Submission.objects.filter(enrollment__student__provider_user_id="ghost").count() == 0
    assert "no course enrollment" in item.error


@pytest.mark.django_db
def test_pending_and_excused_workflow_states(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    s2 = _student(connection, "u2")
    _enrollment(linked_course, s1)
    _enrollment(linked_course, s2)
    adapter = _FakeSubmissionAdapter(
        [
            [
                _provider_submission("ps-pending", "u1", workflow_state="pending"),
                _provider_submission("ps-excused", "u2", workflow_state="excused", excused=True),
            ]
        ]
    )
    _run_import(linked_course, assignment, adapter, monkeypatch)
    pending_sub = Submission.objects.get(enrollment__student=s1)
    assert pending_sub.state == Submission.State.MISSING
    assert pending_sub.versions.count() == 0
    excused_sub = Submission.objects.get(enrollment__student=s2)
    assert excused_sub.state == Submission.State.SUBMITTED
    assert excused_sub.versions.get().excused is True


@pytest.mark.django_db
def test_excluded_submission_is_not_reopened_by_import(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    enrollment = _enrollment(linked_course, s1)
    excluded = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.EXCLUDED
    )
    adapter = _FakeSubmissionAdapter([[_provider_submission("ps-1", "u1")]])
    _run_import(linked_course, assignment, adapter, monkeypatch)
    excluded.refresh_from_db()
    # The attempt is preserved as history but the instructor exclusion stands.
    assert excluded.state == Submission.State.EXCLUDED
    assert excluded.versions.count() == 1


@pytest.mark.django_db
def test_cancellation_between_pages(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    s2 = _student(connection, "u2")
    _enrollment(linked_course, s1)
    _enrollment(linked_course, s2)
    adapter = _FakeSubmissionAdapter(
        [
            [_provider_submission("ps-1", "u1")],
            [_provider_submission("ps-2", "u2")],
        ]
    )
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_SUBMISSION_IMPORT)
    item = JobItem.objects.create(job=job, key=f"assignment:{assignment.pk}", position=0)
    orig = adapter.list_submissions
    calls = {"n": 0}

    def _cancel_after_first(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        result = orig(*args, **kwargs)
        if calls["n"] == 1:
            Job.objects.filter(pk=job.pk).update(status=Job.Status.CANCELLED)
        return result

    monkeypatch.setattr(adapter, "list_submissions", _cancel_after_first)
    from apps.jobs.tasks import JobAborted

    with pytest.raises(JobAborted):
        sync.sync_submission_import(item, job)
    # Fetch-all-before-write: nothing was persisted.
    assert Submission.objects.count() == 0


@pytest.mark.django_db
def test_rate_limit_backoff(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter([[_provider_submission("ps-1", "u1")]])
    orig = adapter.list_submissions
    calls = {"n": 0}

    def _flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            from apps.lms.adapter import LMSRateLimitError

            raise LMSRateLimitError("slow down")
        return orig(*args, **kwargs)

    _install_adapter(monkeypatch, adapter)
    monkeypatch.setattr(adapter, "list_submissions", _flaky)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_SUBMISSION_IMPORT)
    item = JobItem.objects.create(job=job, key=f"assignment:{assignment.pk}", position=0)
    sync.sync_submission_import(item, job)
    assert SubmissionVersion.objects.count() == 1


# --- job creation / worker path ----------------------------------------------


@pytest.mark.django_db
def test_create_job_expands_one_item_per_assignment(
    linked_course: Course, owner: User, assignment: Assignment, db: None
) -> None:
    CourseMember.objects.create(course=linked_course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    other = Assignment.objects.create(
        course=linked_course,
        external_assignment_id="ext-a2",
        name="Exam 2",
        points_possible=Decimal("10"),
    )
    job, created = services.create_job(
        kind=sync.KIND_SUBMISSION_IMPORT, actor=owner, course=linked_course
    )
    assert created
    keys = list(JobItem.objects.filter(job=job).order_by("position").values_list("key", flat=True))
    assert keys == [f"assignment:{assignment.pk}", f"assignment:{other.pk}"]
    assert job.total_items == 2
    # Dedup returns the same active job without duplicating items.
    job2, created2 = services.create_job(
        kind=sync.KIND_SUBMISSION_IMPORT, actor=owner, course=linked_course
    )
    assert not created2 and job2.pk == job.pk
    assert JobItem.objects.filter(job=job).count() == 2


@pytest.mark.django_db
def test_create_job_defaults_to_single_item(linked_course: Course, owner: User) -> None:
    CourseMember.objects.create(course=linked_course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    job, _ = services.create_job(kind=sync.KIND_ROSTER, actor=owner, course=linked_course)
    assert list(JobItem.objects.filter(job=job).values_list("key", flat=True)) == ["main"]
    assert job.total_items == 1


@pytest.mark.django_db
def test_worker_path_executes_submission_import(
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    owner: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end through create_job + the real worker body (in-process;
    broker delivery is covered by the P02-02/P02-07 evidence)."""
    CourseMember.objects.create(course=linked_course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    s1 = _student(connection, "u1")
    _enrollment(linked_course, s1)
    adapter = _FakeSubmissionAdapter(
        [[_provider_submission("ps-1", "u1", files=(_provider_file("f-a"),))]]
    )
    _install_adapter(monkeypatch, adapter)
    job, created = services.create_job(
        kind=sync.KIND_SUBMISSION_IMPORT, actor=owner, course=linked_course
    )
    assert created
    assert _run_job_body(job.pk) is True
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
    assert job.completed_items == 1
    assert SubmissionVersion.objects.count() == 1
    assert SubmissionFile.objects.get().status == SubmissionFile.Status.PENDING


# --- API surface -------------------------------------------------------------


@pytest.fixture
def csrf_client() -> Client:
    return Client(enforce_csrf_checks=True)


def _json(response: Any) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(response.content))


def _csrf_token(client: Client) -> str:
    return str(_json(client.get("/api/v1/auth/csrf/"))["csrf_token"])


def _send(client: Client, method: str, url: str, payload: dict[str, Any] | None = None) -> Any:
    kwargs: dict[str, Any] = {"HTTP_X_CSRFTOKEN": _csrf_token(client)}
    if payload is not None:
        kwargs["data"] = json.dumps(payload)
        kwargs["content_type"] = "application/json"
    return client.generic(method, url, **cast(Any, kwargs))


def _login(client: Client, email: str) -> None:
    response = _send(client, "POST", "/api/v1/auth/login/", {"email": email, "password": "pw"})
    assert response.status_code == 200


@pytest.mark.django_db
def test_submission_import_job_api_instructor_only(
    csrf_client: Client,
    linked_course: Course,
    owner: User,
    assignment: Assignment,
    db: None,
) -> None:
    CourseMember.objects.create(course=linked_course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    _login(csrf_client, "owner@example.com")
    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/courses/{linked_course.pk}/jobs/",
        {"kind": "lms.submission_import"},
    )
    assert response.status_code == 201
    body = _json(response)
    detail = _json(csrf_client.get(f"/api/v1/courses/{linked_course.pk}/jobs/{body['id']}/"))
    assert [i["key"] for i in detail["items"]] == [f"assignment:{assignment.pk}"]
