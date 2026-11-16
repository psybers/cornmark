"""Private PDF file import + authorized download tests (P02-06).

Covers: byte download through the adapter, PDF signature/MIME/content
validation, byte/page limits, encrypted/corrupt rejection, safe private
object keys, immutable checksums, retry-safe idempotency, explicit
failed/pending states, auto fan-out from submission import, and the
authorized same-origin download endpoint (course scoping, private
headers, path-traversal rejection, source-URL-expiry independence).
"""

import hashlib
import io
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
from django.test import Client
from pypdf import PdfWriter

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.jobs import services
from apps.jobs.models import Job, JobItem
from apps.lms import fixtures, sync
from apps.lms.adapter import (
    LMSAuthError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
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
from apps.lms.pdf_fixtures import PdfPage, build_pdf
from apps.storage import UnsafeObjectKeyError, default_store

PDF_BYTES = fixtures.EXAM_PDF_3PAGE
PDF_PAGE_COUNT = 3


class _FakeFileAdapter:
    """Scripted adapter: paginated submissions + per-file byte responses."""

    provider = "fake"
    connection_id = "1"

    def __init__(
        self,
        files: dict[str, bytes | Exception] | None = None,
        submission_pages: list[list[ProviderSubmission]] | None = None,
    ) -> None:
        self._files = files or {}
        self._pages = submission_pages or [[]]
        self.file_calls: list[str] = []
        self.submission_calls = 0
        self.last_max_bytes: int | None = None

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
        idx = page - 1
        items = self._pages[idx] if idx < len(self._pages) else []
        next_page = page + 1 if idx + 1 < len(self._pages) else None
        return ProviderPage(items=items, next_page=next_page)

    def get_file(self, course_id: str, file_id: str, *, max_bytes: int | None = None) -> bytes:
        self.file_calls.append(file_id)
        self.last_max_bytes = max_bytes
        result = self._files[file_id]
        if isinstance(result, Exception):
            raise result
        return result

    def update_grade(self, *args: Any, **kwargs: Any) -> None:
        pass


@pytest.fixture
def private_root(tmp_path: Path, settings: Any) -> Path:
    root = tmp_path / "private"
    settings.PRIVATE_FILE_ROOT = root
    return root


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


def _student(connection: LmsConnection, provider_user_id: str) -> Student:
    return Student.objects.create(
        connection=connection, provider_user_id=provider_user_id, name="Student"
    )


def _enrollment(course: Course, student: Student) -> Enrollment:
    return Enrollment.objects.create(course=course, student=student)


def _pending_file(
    assignment: Assignment,
    *,
    provider_file_id: str = "f-1",
    filename: str = "exam.pdf",
    content_type: str = "application/pdf",
    status: str = SubmissionFile.Status.PENDING,
    position: int = 0,
) -> SubmissionFile:
    student = _student(
        cast(LmsConnection, assignment.course.lms_connection), f"u-{provider_file_id}"
    )
    enrollment = _enrollment(assignment.course, student)
    submission = Submission.objects.create(
        assignment=assignment, enrollment=enrollment, state=Submission.State.SUBMITTED
    )
    version = SubmissionVersion.objects.create(
        submission=submission,
        attempt=1,
        provider_submission_id=f"ps-{provider_file_id}",
    )
    return SubmissionFile.objects.create(
        version=version,
        position=position,
        provider_file_id=provider_file_id,
        filename=filename,
        content_type=content_type,
        size_bytes=1024,
        status=status,
    )


def _install_adapter(monkeypatch: pytest.MonkeyPatch, adapter: _FakeFileAdapter) -> None:
    monkeypatch.setattr("apps.lms.sync.adapter_for_connection", lambda conn: adapter)
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)


def _run_file_import(
    course: Course,
    assignment: Assignment,
    adapter: _FakeFileAdapter,
    monkeypatch: pytest.MonkeyPatch,
) -> JobItem | None:
    _install_adapter(monkeypatch, adapter)
    job, _created = services.create_job(kind=sync.KIND_FILE_IMPORT, actor=None, course=course)
    item = JobItem.objects.filter(job=job, key=f"assignment:{assignment.pk}").first()
    if item is None:
        return None
    sync.sync_file_import(item, job)
    item.refresh_from_db()
    return item


def _encrypted_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("secret")
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


# --- download + validation ----------------------------------------------------


@pytest.mark.django_db
def test_file_import_caches_pdf_with_checksum_pages_and_bytes(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": PDF_BYTES})
    item = _run_file_import(linked_course, assignment, adapter, monkeypatch)
    assert item is not None and item.error == ""

    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.IMPORTED
    assert pending.sha256 == hashlib.sha256(PDF_BYTES).hexdigest()
    assert pending.page_count == PDF_PAGE_COUNT
    assert pending.size_bytes == len(PDF_BYTES)
    assert pending.import_error is None
    assert pending.object_key is not None
    # Server-generated opaque key inside the private root — never a
    # provider filename or client path.
    assert pending.object_key.startswith("imports/")
    stored = private_root / pending.object_key
    assert stored.read_bytes() == PDF_BYTES
    # The adapter's submission listing ran once to resolve file URLs.
    assert adapter.submission_calls == 1
    assert adapter.file_calls == ["f-1"]


@pytest.mark.django_db
def test_file_import_skips_imported_and_unsupported(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    imported = _pending_file(
        assignment,
        provider_file_id="f-done",
        status=SubmissionFile.Status.IMPORTED,
    )
    imported.object_key = "imports/existing.pdf"
    imported.sha256 = "ab" * 32
    imported.save()
    _pending_file(
        assignment,
        provider_file_id="f-note",
        filename="notes.txt",
        content_type="text/plain",
        status=SubmissionFile.Status.UNSUPPORTED,
        position=1,
    )
    adapter = _FakeFileAdapter({"f-done": PDF_BYTES, "f-note": PDF_BYTES})
    # No PENDING files -> the resolver produces no item at all.
    assert _run_file_import(linked_course, assignment, adapter, monkeypatch) is None
    assert adapter.file_calls == []
    imported.refresh_from_db()
    assert imported.object_key == "imports/existing.pdf"
    assert imported.sha256 == "ab" * 32


@pytest.mark.django_db
def test_file_import_is_idempotent_and_never_rewrites_cached_artifacts(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": PDF_BYTES})
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    first_key, first_sha = pending.object_key, pending.sha256
    calls_after_first = len(adapter.file_calls)
    # Mark the first job finished so dedup doesn't return it as active.
    Job.objects.filter(kind=sync.KIND_FILE_IMPORT, course=linked_course).update(
        status=Job.Status.SUCCEEDED
    )

    # A second job resolves zero items (nothing PENDING) — no re-download.
    job2, _ = services.create_job(kind=sync.KIND_FILE_IMPORT, actor=None, course=linked_course)
    assert job2.total_items == 0
    pending.refresh_from_db()
    assert pending.object_key == first_key and pending.sha256 == first_sha
    assert len(adapter.file_calls) == calls_after_first

    # Even if the provider bytes change, the cached artifact is immutable.
    adapter._files["f-1"] = build_pdf([PdfPage("Different", ("new bytes",))])
    Job.objects.filter(kind=sync.KIND_FILE_IMPORT, course=linked_course).update(
        status=Job.Status.SUCCEEDED
    )
    job3, _ = services.create_job(kind=sync.KIND_FILE_IMPORT, actor=None, course=linked_course)
    assert job3.total_items == 0
    pending.refresh_from_db()
    assert pending.sha256 == first_sha


@pytest.mark.django_db
def test_non_pdf_bytes_fail_validation(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provider declared application/pdf but the bytes are not a PDF —
    MIME/signature mismatch is an explicit FAILED, not a silent cache."""
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": b"this is definitely not a pdf"})
    item = _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.FAILED
    assert "not a PDF" in (pending.import_error or "")
    assert pending.object_key is None and pending.sha256 is None
    assert "not a PDF" in (item.error if item else "")
    assert not list(private_root.rglob("*.pdf"))


@pytest.mark.django_db
def test_encrypted_pdf_fails(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": _encrypted_pdf()})
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.FAILED
    assert "encrypted" in (pending.import_error or "")


@pytest.mark.django_db
def test_corrupt_pdf_fails(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": b"%PDF-1.4\nthis is not a real document\n%%EOF"})
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.FAILED
    assert "corrupt or unreadable" in (pending.import_error or "")


@pytest.mark.django_db
def test_byte_and_page_limits(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
    settings: Any,
) -> None:
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": PDF_BYTES})
    settings.LMS_MAX_FILE_BYTES = len(PDF_BYTES) - 1
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.FAILED
    assert "byte limit" in (pending.import_error or "")

    pending2 = _pending_file(assignment, provider_file_id="f-2", position=1)
    settings.LMS_MAX_FILE_BYTES = 50 * 1024 * 1024
    settings.LMS_MAX_FILE_PAGES = PDF_PAGE_COUNT - 1
    adapter._files["f-2"] = PDF_BYTES
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending2.refresh_from_db()
    assert pending2.status == SubmissionFile.Status.FAILED
    assert "page limit" in (pending2.import_error or "")


@pytest.mark.django_db
def test_download_byte_cap_is_passed_and_oversize_fails(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
    settings: Any,
) -> None:
    """The adapter enforces the byte cap *during* download; an oversized
    file is a permanent FAILED, never buffered-then-validated."""
    from apps.lms.adapter import LMSFileTooLargeError

    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": LMSFileTooLargeError("Download exceeds the 10-byte limit.")})
    settings.LMS_MAX_FILE_BYTES = 10
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.FAILED
    assert "byte limit" in (pending.import_error or "")
    # The configured limit was handed to the adapter, not applied after
    # the fact.
    assert adapter.last_max_bytes == 10


@pytest.mark.django_db
def test_declared_page_count_over_limit_rejected_before_tree_walk(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
    settings: Any,
) -> None:
    """A PDF declaring more pages than the limit fails on the cheap
    /Count pre-check even though its real page tree is small."""
    pending = _pending_file(assignment)
    # Same-length patch keeps the xref valid: declared /Count 9, real 3.
    doctored = PDF_BYTES.replace(b"/Count 3", b"/Count 9", 1)
    assert doctored != PDF_BYTES
    settings.LMS_MAX_FILE_PAGES = 5
    adapter = _FakeFileAdapter({"f-1": doctored})
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.FAILED
    assert "9 pages" in (pending.import_error or "")


@pytest.mark.django_db
def test_understated_page_count_cannot_bypass_limit(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
    settings: Any,
) -> None:
    """A wrong (too-small) /Count cannot hide real pages: the flattened
    count stays authoritative."""
    pending = _pending_file(assignment)
    doctored = PDF_BYTES.replace(b"/Count 3", b"/Count 1", 1)
    assert doctored != PDF_BYTES
    settings.LMS_MAX_FILE_PAGES = 2
    adapter = _FakeFileAdapter({"f-1": doctored})
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.FAILED
    assert "3 pages" in (pending.import_error or "")


@pytest.mark.django_db
def test_provider_not_found_marks_failed(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": LMSNotFoundError("gone")})
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.FAILED
    assert pending.import_error


@pytest.mark.django_db
def test_transient_provider_error_stays_pending_and_retries(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": LMSProviderError("canvas 500")})
    item = _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.PENDING
    assert "LMSProviderError" in (pending.import_error or "")
    assert "LMSProviderError" in (item.error if item else "")

    # Provider recovers; the next run downloads and clears the error.
    adapter._files["f-1"] = PDF_BYTES
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    assert pending.status == SubmissionFile.Status.IMPORTED
    assert pending.import_error is None
    assert pending.sha256 == hashlib.sha256(PDF_BYTES).hexdigest()


@pytest.mark.django_db
def test_auth_error_revokes_connection_and_rate_limit_propagates(
    private_root: Path,
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _pending_file(assignment)
    auth_adapter = _FakeFileAdapter({"f-1": LMSAuthError("bad token")})
    _install_adapter(monkeypatch, auth_adapter)
    job, _ = services.create_job(kind=sync.KIND_FILE_IMPORT, actor=None, course=linked_course)
    item = JobItem.objects.get(job=job, key=f"assignment:{assignment.pk}")
    with pytest.raises(LMSAuthError):
        sync.sync_file_import(item, job)
    connection.refresh_from_db()
    assert connection.status == LmsConnection.Status.REVOKED

    connection.status = LmsConnection.Status.ACTIVE
    connection.save()
    rl_adapter = _FakeFileAdapter({"f-1": LMSRateLimitError("slow down")})
    _install_adapter(monkeypatch, rl_adapter)
    with pytest.raises(LMSRateLimitError):
        sync.sync_file_import(item, job)
    # Rate-limit exhaustion leaves the file PENDING for a later retry.
    assert SubmissionFile.objects.get().status == SubmissionFile.Status.PENDING


@pytest.mark.django_db
def test_job_items_only_cover_assignments_with_pending_files(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = Assignment.objects.create(
        course=linked_course,
        external_assignment_id="ext-a2",
        name="Exam 2",
        points_possible=Decimal("10"),
    )
    _pending_file(assignment)
    _pending_file(other, provider_file_id="f-other", status=SubmissionFile.Status.IMPORTED)
    adapter = _FakeFileAdapter({"f-1": PDF_BYTES})
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    job = Job.objects.get(kind=sync.KIND_FILE_IMPORT, course=linked_course)
    assert [i.key for i in job.items.order_by("position")] == [f"assignment:{assignment.pk}"]


@pytest.mark.django_db
def test_submission_import_auto_fans_out_file_import(
    private_root: Path,
    linked_course: Course,
    connection: LmsConnection,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A completed submission import creates a deduped file-import job so
    PDFs become downloadable without a second manual trigger."""
    student = _student(connection, "u1")
    _enrollment(linked_course, student)
    provider_file = ProviderFile(
        provider_file_id="f-1",
        filename="exam.pdf",
        content_type="application/pdf",
        size_bytes=1024,
        attempt=1,
    )
    provider_submission = ProviderSubmission(
        provider_submission_id="ps-1",
        course_id="c1",
        assignment_id="ext-a1",
        user_id="u1",
        attempt=1,
        workflow_state="submitted",
        submitted_at=None,
        score=None,
        excused=False,
        files=(provider_file,),
    )
    import_adapter = _FakeFileAdapter(
        files={"f-1": PDF_BYTES}, submission_pages=[[provider_submission]]
    )
    _install_adapter(monkeypatch, import_adapter)
    job, _ = services.create_job(kind=sync.KIND_SUBMISSION_IMPORT, actor=None, course=linked_course)
    item = JobItem.objects.get(job=job, key=f"assignment:{assignment.pk}")
    sync.sync_submission_import(item, job)

    file_job = Job.objects.get(kind=sync.KIND_FILE_IMPORT, course=linked_course)
    assert file_job.status == Job.Status.PENDING
    assert [i.key for i in file_job.items.all()] == [f"assignment:{assignment.pk}"]
    assert SubmissionFile.objects.get().status == SubmissionFile.Status.PENDING

    # The fanned-out job then downloads the file when it runs.
    file_item = file_job.items.get()
    sync.sync_file_import(file_item, file_job)
    assert SubmissionFile.objects.get().status == SubmissionFile.Status.IMPORTED


# --- storage boundary ---------------------------------------------------------


@pytest.mark.django_db
def test_storage_rejects_unsafe_object_keys(private_root: Path) -> None:
    for bad in ("../escape.pdf", "/abs/path.pdf", "a/../../b.pdf", "a\\b.pdf", ""):
        with pytest.raises(UnsafeObjectKeyError):
            default_store.put(bad, b"x")
        with pytest.raises(UnsafeObjectKeyError):
            default_store.open(bad)
    assert default_store.exists("../escape.pdf") is False


@pytest.mark.django_db
def test_storage_put_is_atomic_and_reads_back(private_root: Path) -> None:
    default_store.put("imports/1/2/3.pdf", b"pdf-bytes")
    assert default_store.exists("imports/1/2/3.pdf")
    with default_store.open("imports/1/2/3.pdf") as fh:
        assert fh.read() == b"pdf-bytes"
    # No temp files linger after a successful put.
    assert not list(private_root.rglob("*.tmp"))


# --- authorized download endpoint ----------------------------------------------


def _url(course: Course, submission_file: SubmissionFile) -> str:
    return f"/api/v1/courses/{course.pk}/submission-files/{submission_file.pk}/"


def _member(course: Course, user: User, role: str) -> None:
    CourseMember.objects.create(course=course, user=user, role=role)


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
def imported_file(
    private_root: Path,
    linked_course: Course,
    assignment: Assignment,
    monkeypatch: pytest.MonkeyPatch,
) -> SubmissionFile:
    pending = _pending_file(assignment)
    adapter = _FakeFileAdapter({"f-1": PDF_BYTES})
    _run_file_import(linked_course, assignment, adapter, monkeypatch)
    pending.refresh_from_db()
    return pending


@pytest.mark.django_db
def test_member_downloads_cached_pdf_with_private_headers(
    client: Client,
    instructor: User,
    linked_course: Course,
    imported_file: SubmissionFile,
) -> None:
    _member(linked_course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    response = client.get(_url(linked_course, imported_file))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Cache-Control"] == "private, no-store"
    assert "inline" in response["Content-Disposition"]
    assert b"".join(cast(Any, response).streaming_content) == PDF_BYTES


@pytest.mark.django_db
def test_ta_member_can_download(
    client: Client,
    ta: User,
    linked_course: Course,
    imported_file: SubmissionFile,
) -> None:
    _member(linked_course, ta, CourseMember.Role.TA)
    client.force_login(ta)
    assert client.get(_url(linked_course, imported_file)).status_code == 200


@pytest.mark.django_db
def test_non_member_and_unauthenticated_denied(
    client: Client,
    outsider: User,
    linked_course: Course,
    imported_file: SubmissionFile,
) -> None:
    assert client.get(_url(linked_course, imported_file)).status_code == 401
    client.force_login(outsider)
    assert client.get(_url(linked_course, imported_file)).status_code == 404


@pytest.mark.django_db
def test_cross_course_file_id_denied(
    client: Client,
    instructor: User,
    linked_course: Course,
    imported_file: SubmissionFile,
    connection: LmsConnection,
) -> None:
    """A member of course B cannot fetch course A's file via course B's URL."""
    other_course = Course.objects.create(
        name="Other", lms_connection=connection, external_course_id="c2"
    )
    _member(linked_course, instructor, CourseMember.Role.INSTRUCTOR)
    _member(other_course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    assert client.get(_url(other_course, imported_file)).status_code == 404


@pytest.mark.django_db
def test_unservable_statuses_return_404(
    client: Client,
    instructor: User,
    linked_course: Course,
    assignment: Assignment,
) -> None:
    _member(linked_course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    for status in (
        SubmissionFile.Status.PENDING,
        SubmissionFile.Status.FAILED,
        SubmissionFile.Status.UNSUPPORTED,
    ):
        f = _pending_file(assignment, provider_file_id=f"f-{status}", status=status)
        assert client.get(_url(linked_course, f)).status_code == 404


@pytest.mark.django_db
def test_tampered_object_key_cannot_escape_private_root(
    client: Client,
    instructor: User,
    linked_course: Course,
    assignment: Assignment,
) -> None:
    _member(linked_course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)
    f = _pending_file(assignment, status=SubmissionFile.Status.IMPORTED)
    f.object_key = "../outside.pdf"
    f.save()
    assert client.get(_url(linked_course, f)).status_code == 404
    f.object_key = "/etc/passwd"
    f.save()
    assert client.get(_url(linked_course, f)).status_code == 404


@pytest.mark.django_db
def test_cached_pdf_survives_source_expiry(
    client: Client,
    instructor: User,
    linked_course: Course,
    imported_file: SubmissionFile,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once bytes are cached, serving never depends on the LMS: even with
    the provider unreachable, the endpoint returns the stored PDF."""
    _member(linked_course, instructor, CourseMember.Role.INSTRUCTOR)
    client.force_login(instructor)

    # Simulate source URL expiry/provider outage: adapter construction
    # fails outright, yet the endpoint (which never builds an adapter)
    # still serves the cached bytes.
    def _boom(conn: LmsConnection) -> Any:
        raise LMSProviderError("provider unreachable")

    monkeypatch.setattr("apps.lms.sync.adapter_for_connection", _boom)
    response = client.get(_url(linked_course, imported_file))
    assert response.status_code == 200
    assert b"".join(cast(Any, response).streaming_content) == PDF_BYTES
