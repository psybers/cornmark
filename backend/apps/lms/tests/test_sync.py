"""LMS metadata sync tests (P02-03).

Covers: course metadata upsert/dedup/partial-failure safety, rate-limit
backoff, cancellation between pages, connection discovery + membership +
job fan-out dedup, and the course/connection API authorization surface.
"""

import json
import threading
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

import pytest
from django.db import connection as db_connection
from django.test import Client

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course, CourseMember
from apps.jobs.models import Job, JobItem
from apps.lms import sync
from apps.lms.adapter import (
    ProviderAssignment,
    ProviderCourse,
    ProviderPage,
    ProviderRole,
    ProviderSelf,
    ProviderUser,
)
from apps.lms.models import Assignment, LmsConnection


class _FakeSyncAdapter:
    """Scripted adapter for sync handler tests."""

    provider = "fake"
    connection_id = "1"

    def __init__(
        self,
        courses: list[list[ProviderCourse]] | None = None,
        assignments: list[list[ProviderAssignment]] | None = None,
        rate_limit_pages: set[int] | None = None,
        rosters: dict[str, list[ProviderUser] | list[list[ProviderUser]]] | None = None,
    ) -> None:
        self._courses = courses or []
        self._assignments = assignments or []
        self._rate_limit_pages = rate_limit_pages or set()
        self._rosters = rosters
        self.course_calls = 0
        self.assignment_calls = 0

    def get_self(self) -> ProviderSelf:
        return ProviderSelf(provider="fake", provider_user_id="u1", name="TA")

    def list_courses(self, page: int = 1, per_page: int = 50) -> ProviderPage[ProviderCourse]:
        self.course_calls += 1
        idx = page - 1
        items = self._courses[idx] if idx < len(self._courses) else []
        next_page = page + 1 if idx + 1 < len(self._courses) else None
        return ProviderPage(items=items, next_page=next_page)

    def list_assignments(
        self, course_id: str, page: int = 1, per_page: int = 50
    ) -> ProviderPage[ProviderAssignment]:
        self.assignment_calls += 1
        if page in self._rate_limit_pages:
            from apps.lms.adapter import LMSRateLimitError

            raise LMSRateLimitError("slow down")
        idx = page - 1
        items = self._assignments[idx] if idx < len(self._assignments) else []
        next_page = page + 1 if idx + 1 < len(self._assignments) else None
        return ProviderPage(items=items, next_page=next_page)

    def list_roster(self, course_id: str, page: int = 1, per_page: int = 50) -> ProviderPage[Any]:
        raw = (
            self._rosters.get(course_id, [])
            if self._rosters is not None
            else [ProviderUser(provider_user_id="u1", name="Owner", role="instructor")]
        )
        # Values may be a flat list (single page) or a list of pages.
        if raw and isinstance(raw[0], list):
            pages = raw
            items = pages[page - 1] if page - 1 < len(pages) else []
            next_page = page + 1 if page < len(pages) else None
            return ProviderPage(items=items, next_page=next_page)
        return ProviderPage(items=raw, next_page=None)

    def list_submissions(
        self, course_id: str, assignment_id: str, page: int = 1, per_page: int = 50
    ) -> ProviderPage[Any]:
        return ProviderPage(items=[], next_page=None)

    def get_file(self, course_id: str, file_id: str) -> bytes:
        return b""

    def update_grade(self, *args: Any, **kwargs: Any) -> None:
        pass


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


def _assignment(
    pid: str,
    points: str = "10",
    unlock_at: Any = None,
    due_at: Any = None,
) -> ProviderAssignment:
    return ProviderAssignment(
        provider_assignment_id=pid,
        course_id="c1",
        name=f"Assignment {pid}",
        points_possible=Decimal(points),
        unlock_at=unlock_at,
        due_at=due_at,
    )


def _install_adapter(monkeypatch: pytest.MonkeyPatch, adapter: _FakeSyncAdapter) -> None:
    monkeypatch.setattr("apps.lms.sync.adapter_for_connection", lambda conn: adapter)
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)


# --- course metadata sync ----------------------------------------------------


@pytest.mark.django_db
def test_course_metadata_upserts_and_dedups(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _FakeSyncAdapter(
        assignments=[
            [_assignment("a1"), _assignment("a2")],
            [_assignment("a3")],
        ]
    )
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_COURSE)
    item = JobItem.objects.create(job=job, key="metadata", position=0)
    sync.sync_course_metadata(item, job)
    assert Assignment.objects.filter(course=linked_course).count() == 3
    # Re-run is idempotent: no duplicates.
    sync.sync_course_metadata(item, job)
    assert Assignment.objects.filter(course=linked_course).count() == 3
    linked_course.refresh_from_db()
    assert linked_course.last_sync_at is not None
    assert linked_course.last_sync_error == ""


@pytest.mark.django_db
def test_course_metadata_caches_assignment_availability_window(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    unlock = datetime(2026, 2, 1, 10, 0, tzinfo=UTC)
    due = datetime(2026, 2, 10, 23, 59, tzinfo=UTC)
    adapter = _FakeSyncAdapter(assignments=[[_assignment("a1", unlock_at=unlock, due_at=due)]])
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_COURSE)
    item = JobItem.objects.create(job=job, key="metadata", position=0)
    sync.sync_course_metadata(item, job)
    row = Assignment.objects.get(course=linked_course, external_assignment_id="a1")
    assert row.unlock_at == unlock
    assert row.due_at == due
    # A later sync without dates clears the cached window (provider mirror).
    adapter._assignments = [[_assignment("a1")]]
    sync.sync_course_metadata(item, job)
    row.refresh_from_db()
    assert row.unlock_at is None
    assert row.due_at is None


@pytest.mark.django_db
def test_course_metadata_prompts_linked_project_changes(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR 0075: provider changes on a project-linked assignment surface
    pending prompts; the first sync (row creation) prompts nothing."""
    from apps.projects import services as project_services
    from apps.projects.models import ProjectSyncPrompt

    old_due = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    new_due = datetime(2026, 3, 8, 12, 0, tzinfo=UTC)
    adapter = _FakeSyncAdapter(assignments=[[_assignment("a1", due_at=old_due)]])
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_COURSE)
    item = JobItem.objects.create(job=job, key="metadata", position=0)
    sync.sync_course_metadata(item, job)
    row = Assignment.objects.get(course=linked_course, external_assignment_id="a1")
    project_services.create_project(course=linked_course, assignment=row)
    assert ProjectSyncPrompt.objects.count() == 0

    adapter._assignments = [[_assignment("a1", points="20", due_at=new_due)]]
    sync.sync_course_metadata(item, job)
    prompts = ProjectSyncPrompt.objects.filter(project__course=linked_course)
    assert prompts.count() == 2
    due = prompts.get(field=ProjectSyncPrompt.Field.DUE_AT)
    assert due.status == ProjectSyncPrompt.Status.PENDING
    assert due.provider_value == new_due.isoformat()
    assert due.previous_provider_value == old_due.isoformat()
    points = prompts.get(field=ProjectSyncPrompt.Field.POINTS_POSSIBLE)
    assert points.provider_value == "20.00"
    assert points.previous_provider_value == "10.00"

    # Re-syncing the same provider values does not duplicate or reopen.
    sync.sync_course_metadata(item, job)
    assert prompts.count() == 2


@pytest.mark.django_db
def test_course_metadata_partial_failure_preserves_records(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = ProviderAssignment(
        provider_assignment_id="bad",
        course_id="c1",
        name="Bad points",
        points_possible=Decimal("10.005"),  # >2 decimals → per-item error
    )
    adapter = _FakeSyncAdapter(assignments=[[_assignment("a1"), bad]])
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_COURSE)
    item = JobItem.objects.create(job=job, key="metadata", position=0)
    sync.sync_course_metadata(item, job)
    # Good record persisted; bad one recorded as error, not fatal.
    assert Assignment.objects.filter(course=linked_course).count() == 1
    linked_course.refresh_from_db()
    assert "decimal places" in linked_course.last_sync_error
    item.refresh_from_db()
    assert "decimal places" in item.error


@pytest.mark.django_db
def test_course_metadata_rate_limit_backoff(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _FakeSyncAdapter(assignments=[[_assignment("a1")]])
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_COURSE)
    item = JobItem.objects.create(job=job, key="metadata", position=0)
    # First call rate-limits; retry succeeds on second attempt.
    calls = {"n": 0}
    orig = adapter.list_assignments

    def _flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            from apps.lms.adapter import LMSRateLimitError

            raise LMSRateLimitError("slow down")
        return orig(*args, **kwargs)

    monkeypatch.setattr(adapter, "list_assignments", _flaky)
    sync.sync_course_metadata(item, job)
    assert Assignment.objects.filter(course=linked_course).count() == 1


@pytest.mark.django_db
def test_course_metadata_cancellation_between_pages(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _FakeSyncAdapter(assignments=[[_assignment("a1")], [_assignment("a2")]])
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_COURSE)
    JobItem.objects.create(job=job, key="metadata", position=0)
    # Cancel after the first page is fetched.
    orig = adapter.list_assignments
    calls = {"n": 0}

    def _cancel_after_first(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        result = orig(*args, **kwargs)
        if calls["n"] == 1:
            Job.objects.filter(pk=job.pk).update(status=Job.Status.CANCELLED)
        return result

    monkeypatch.setattr(adapter, "list_assignments", _cancel_after_first)
    from apps.jobs.tasks import JobAborted

    with pytest.raises(JobAborted):
        sync.sync_course_metadata(JobItem.objects.get(job=job), job)
    # Only the first page's records were written.
    assert Assignment.objects.filter(course=linked_course).count() == 1


# --- connection metadata sync -------------------------------------------------


@pytest.mark.django_db
def test_connection_sync_discovers_courses_and_fans_out(
    connection: LmsConnection, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _FakeSyncAdapter(
        courses=[
            [
                ProviderCourse("c1", "Bio 101", time_zone="America/Denver"),
                ProviderCourse("c2", "Chem 201"),
            ]
        ]
    )
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(
        kind=sync.KIND_CONNECTION, lms_connection=connection, requested_by=owner
    )
    item = JobItem.objects.create(job=job, key="discover", position=0)
    sync.sync_connection_metadata(item, job)
    courses = Course.objects.filter(lms_connection=connection)
    assert courses.count() == 2
    assert courses.get(external_course_id="c1").lms_time_zone == "America/Denver"
    assert courses.get(external_course_id="c2").lms_time_zone is None
    # Requester became instructor member of each imported course.
    assert (
        CourseMember.objects.filter(
            user=owner, role=CourseMember.Role.INSTRUCTOR, course__in=courses
        ).count()
        == 2
    )
    # Per-course metadata jobs created (deduped on repeat).
    assert Job.objects.filter(kind=sync.KIND_COURSE).count() == 2
    sync.sync_connection_metadata(item, job)
    assert Job.objects.filter(kind=sync.KIND_COURSE).count() == 2  # no dupes
    assert Course.objects.filter(lms_connection=connection).count() == 2
    # A provider timezone change is picked up on re-sync.
    adapter._courses = [
        [
            ProviderCourse("c1", "Bio 101", time_zone="America/Chicago"),
            ProviderCourse("c2", "Chem 201"),
        ]
    ]
    sync.sync_connection_metadata(item, job)
    assert (
        Course.objects.get(external_course_id="c1", lms_connection=connection).lms_time_zone
        == "America/Chicago"
    )
    connection.refresh_from_db()
    assert connection.last_synced_at is not None


# --- API ----------------------------------------------------------------------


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
def test_connection_sync_api_owner_only(
    csrf_client: Client, connection: LmsConnection, owner: User, db: None
) -> None:
    User.objects.create_user(email="other@example.com", password="pw")
    _login(csrf_client, "other@example.com")
    url = f"/api/v1/lms/connections/{connection.pk}/sync/"
    assert _send(csrf_client, "POST", url).status_code == 404
    assert csrf_client.get(f"/api/v1/lms/connections/{connection.pk}/jobs/").status_code == 404

    _login(csrf_client, "owner@example.com")
    response = _send(csrf_client, "POST", url)
    assert response.status_code == 201
    body = _json(response)
    assert body["kind"] == "lms.connection_metadata"
    assert body["status"] == "pending"
    # Repeat sync returns the active job (dedup).
    assert _send(csrf_client, "POST", url).status_code == 200
    jobs = _json(csrf_client.get(f"/api/v1/lms/connections/{connection.pk}/jobs/"))
    assert jobs["count"] == 1


@pytest.mark.django_db
def test_connection_job_detail_exposes_item_errors(
    csrf_client: Client, connection: LmsConnection, owner: User, db: None
) -> None:
    User.objects.create_user(email="other@example.com", password="pw")
    _login(csrf_client, "owner@example.com")
    response = _send(csrf_client, "POST", f"/api/v1/lms/connections/{connection.pk}/sync/")
    job_id = _json(response)["id"]
    JobItem.objects.create(
        job=Job.objects.get(pk=int(job_id)),
        key="course-1",
        position=0,
        error="LMSAmbiguousError: Canvas error 500",
    )

    detail = _json(csrf_client.get(f"/api/v1/lms/connections/{connection.pk}/jobs/{job_id}/"))
    assert detail["kind"] == "lms.connection_metadata"
    assert any(item["error"] == "LMSAmbiguousError: Canvas error 500" for item in detail["items"])

    # Scoped to the connection: other users and foreign jobs get 404.
    _login(csrf_client, "other@example.com")
    assert (
        csrf_client.get(f"/api/v1/lms/connections/{connection.pk}/jobs/{job_id}/").status_code
        == 404
    )
    other = LmsConnection.objects.create(
        owner=User.objects.get(email="other@example.com"),
        provider="fake",
        base_url="fake://other",
        status="active",
    )
    _login(csrf_client, "owner@example.com")
    assert csrf_client.get(f"/api/v1/lms/connections/{other.pk}/jobs/{job_id}/").status_code == 404


@pytest.mark.django_db
def test_course_assignments_api_and_sync_fields(
    csrf_client: Client, linked_course: Course, owner: User, db: None
) -> None:
    CourseMember.objects.create(course=linked_course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    Assignment.objects.create(
        course=linked_course,
        external_assignment_id="a1",
        name="Quiz 1",
        points_possible=Decimal("10"),
    )
    _login(csrf_client, "owner@example.com")
    # Course list exposes sync fields.
    courses = _json(csrf_client.get("/api/v1/courses/"))
    assert courses["results"][0]["has_lms"] is True
    assert "last_sync_at" in courses["results"][0]
    # Assignments endpoint returns cached rows.
    rows = _json(csrf_client.get(f"/api/v1/courses/{linked_course.pk}/assignments/"))
    assert rows["count"] == 1
    assert rows["results"][0]["name"] == "Quiz 1"
    # Course-scoped sync job create works for linked course.
    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/courses/{linked_course.pk}/jobs/",
        {"kind": "lms.course_metadata"},
    )
    assert response.status_code == 201
    assert _json(response)["kind"] == "lms.course_metadata"


@pytest.mark.django_db
def test_course_sync_rejected_for_unlinked_course(
    csrf_client: Client, owner: User, db: None
) -> None:
    course = Course.objects.create(name="Manual course")
    CourseMember.objects.create(course=course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    _login(csrf_client, "owner@example.com")
    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/courses/{course.pk}/jobs/",
        {"kind": "lms.course_metadata"},
    )
    assert response.status_code == 400


@pytest.mark.django_db
def test_sync_marks_connection_revoked_on_auth_error(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.adapter import LMSAuthError

    adapter = _FakeSyncAdapter()

    def _denied(*args: Any, **kwargs: Any) -> Any:
        raise LMSAuthError("token revoked")

    monkeypatch.setattr(adapter, "list_assignments", _denied)
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(course=linked_course, kind=sync.KIND_COURSE)
    item = JobItem.objects.create(job=job, key="metadata", position=0)
    with pytest.raises(LMSAuthError):
        sync.sync_course_metadata(item, job)
    connection.refresh_from_db()
    assert connection.status == LmsConnection.Status.REVOKED


@pytest.mark.django_db
def test_connection_sync_grants_ta_role_without_instructor_or_fanout(
    connection: LmsConnection, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _FakeSyncAdapter(
        courses=[[ProviderCourse("c1", "Bio 101"), ProviderCourse("c2", "Chem 201")]],
        rosters={
            "c1": [ProviderUser(provider_user_id="u1", name="Owner", role="instructor")],
            "c2": [ProviderUser(provider_user_id="u1", name="Owner", role="ta")],
        },
    )
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(
        kind=sync.KIND_CONNECTION, lms_connection=connection, requested_by=owner
    )
    item = JobItem.objects.create(job=job, key="discover", position=0)
    sync.sync_connection_metadata(item, job)
    courses = {c.external_course_id: c for c in Course.objects.filter(lms_connection=connection)}
    # Only the instructor-verified course is imported; the TA-visible
    # course is not created (importing requires an instructor connection).
    assert set(courses) == {"c1"}
    assert CourseMember.objects.get(course=courses["c1"], user=owner).role == (
        CourseMember.Role.INSTRUCTOR
    )
    # Only the instructor-verified course fans out a metadata sync job.
    assert Job.objects.filter(kind=sync.KIND_COURSE).count() == 1


@pytest.mark.django_db
def test_connection_sync_no_membership_when_role_unverified(
    connection: LmsConnection, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _FakeSyncAdapter(
        courses=[[ProviderCourse("c1", "Bio 101")]],
        rosters={"c1": []},  # owner not found as staff → no membership, no fan-out
    )
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(
        kind=sync.KIND_CONNECTION, lms_connection=connection, requested_by=owner
    )
    item = JobItem.objects.create(job=job, key="discover", position=0)
    sync.sync_connection_metadata(item, job)
    # Unverified role: nothing imported, no membership, no fan-out.
    assert Course.objects.filter(lms_connection=connection).count() == 0
    assert CourseMember.objects.filter(user=owner).count() == 0
    assert Job.objects.filter(kind=sync.KIND_COURSE).count() == 0


@pytest.mark.django_db
def test_cross_connection_course_dedup_preserves_designation(
    owner: User, db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two instructors' connections to the same institution share one course."""
    instructor_b = User.objects.create_user(email="b@example.com", password="pw")
    conn_a = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://offline",
        status=LmsConnection.Status.ACTIVE,
    )
    conn_b = LmsConnection.objects.create(
        owner=instructor_b,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://offline",
        status=LmsConnection.Status.ACTIVE,
    )
    # Both connections see the same provider course; each owner's roster
    # shows them as teacher on it.
    courses_page = [[ProviderCourse("shared-1", "Shared Course")]]

    def _adapter_for(conn: LmsConnection) -> _FakeSyncAdapter:
        return _FakeSyncAdapter(courses=courses_page)

    monkeypatch.setattr("apps.lms.sync.adapter_for_connection", _adapter_for)
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)

    for conn, actor in ((conn_a, owner), (conn_b, instructor_b)):
        job = Job.objects.create(
            kind=sync.KIND_CONNECTION,
            lms_connection=conn,
            requested_by=actor,
            dedup_key=f"test-conn-{conn.pk}",
        )
        item = JobItem.objects.create(job=job, key="discover", position=0)
        sync.sync_connection_metadata(item, job)

    shared = Course.objects.filter(external_course_id="shared-1")
    assert shared.count() == 1
    course = shared.get()
    # First syncer's connection remains the designated sync connection.
    assert course.lms_connection_id == conn_a.pk
    # Both owners hold provider-verified instructor membership.
    assert (
        CourseMember.objects.filter(course=course, role=CourseMember.Role.INSTRUCTOR).count() == 2
    )


@pytest.mark.django_db
def test_different_institution_base_url_does_not_dedup(
    owner: User, db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn_a = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://campus-a",
        status=LmsConnection.Status.ACTIVE,
    )
    conn_b = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://campus-b",
        status=LmsConnection.Status.ACTIVE,
    )
    monkeypatch.setattr(
        "apps.lms.sync.adapter_for_connection",
        lambda conn: _FakeSyncAdapter(courses=[[ProviderCourse("c1", "Same ID")]]),
    )
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)
    for conn in (conn_a, conn_b):
        job = Job.objects.create(
            kind=sync.KIND_CONNECTION,
            lms_connection=conn,
            requested_by=owner,
            dedup_key=f"test-conn-{conn.pk}",
        )
        item = JobItem.objects.create(job=job, key="discover", position=0)
        sync.sync_connection_metadata(item, job)
    # Same provider course ID on different institutions stays separate.
    assert Course.objects.filter(external_course_id="c1").count() == 2


@pytest.mark.django_db
def test_course_serializer_flags_stale_sync(
    csrf_client: Client, linked_course: Course, owner: User, db: None
) -> None:
    from datetime import timedelta

    from django.utils import timezone as tz

    CourseMember.objects.create(course=linked_course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    linked_course.last_sync_at = tz.now() - timedelta(hours=48)
    linked_course.save(update_fields=["last_sync_at"])
    _login(csrf_client, "owner@example.com")
    courses = _json(csrf_client.get("/api/v1/courses/"))
    assert courses["results"][0]["sync_stale"] is True
    linked_course.last_sync_at = tz.now()
    linked_course.save(update_fields=["last_sync_at"])
    courses = _json(csrf_client.get("/api/v1/courses/"))
    assert courses["results"][0]["sync_stale"] is False


@pytest.mark.django_db
def test_ta_gets_membership_on_existing_course_without_designation(
    owner: User, db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A TA connection syncing an already-imported course gets TA
    membership but never becomes the designated sync connection."""
    ta = User.objects.create_user(email="ta@example.com", password="pw")
    conn_inst = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://offline",
        status=LmsConnection.Status.ACTIVE,
    )
    conn_ta = LmsConnection.objects.create(
        owner=ta,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://offline",
        status=LmsConnection.Status.ACTIVE,
    )

    # Instructor's connection imports the course first.
    monkeypatch.setattr(
        "apps.lms.sync.adapter_for_connection",
        lambda conn: _FakeSyncAdapter(
            courses=[[ProviderCourse("shared-1", "Shared Course")]],
            rosters={
                "shared-1": [ProviderUser(provider_user_id="u1", name="Owner", role="instructor")]
            },
        ),
    )
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)
    job = Job.objects.create(
        kind=sync.KIND_CONNECTION,
        lms_connection=conn_inst,
        requested_by=owner,
        dedup_key="t-inst",
    )
    sync.sync_connection_metadata(JobItem.objects.create(job=job, key="d", position=0), job)

    # TA's connection sees the same provider course but only as TA.
    monkeypatch.setattr(
        "apps.lms.sync.adapter_for_connection",
        lambda conn: _FakeSyncAdapter(
            courses=[[ProviderCourse("shared-1", "Shared Course")]],
            rosters={"shared-1": [ProviderUser(provider_user_id="u2", name="TA", role="ta")]},
        ),
    )

    # TA's provider id differs — adjust get_self via adapter override.
    class _TaAdapter(_FakeSyncAdapter):
        def get_self(self) -> ProviderSelf:
            return ProviderSelf(provider="fake", provider_user_id="u2", name="TA")

    monkeypatch.setattr(
        "apps.lms.sync.adapter_for_connection",
        lambda conn: _TaAdapter(
            courses=[[ProviderCourse("shared-1", "Shared Course")]],
            rosters={"shared-1": [ProviderUser(provider_user_id="u2", name="TA", role="ta")]},
        ),
    )
    job2 = Job.objects.create(
        kind=sync.KIND_CONNECTION,
        lms_connection=conn_ta,
        requested_by=ta,
        dedup_key="t-ta",
    )
    sync.sync_connection_metadata(JobItem.objects.create(job=job2, key="d", position=0), job2)

    course = Course.objects.get(external_course_id="shared-1")
    assert course.lms_connection_id == conn_inst.pk  # designation untouched
    member = CourseMember.objects.get(course=course, user=ta)
    assert member.role == CourseMember.Role.TA
    # No second course_metadata job for the TA (not an instructor).
    assert Job.objects.filter(kind=sync.KIND_COURSE).count() == 1


@pytest.mark.django_db
def test_ta_sync_does_not_mutate_existing_course_fields(
    owner: User, db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A TA-role sync must not rename the course or refresh its
    last_sync_at/last_sync_error — only verified instructors mutate
    shared course metadata."""
    ta = User.objects.create_user(email="ta2@example.com", password="pw")
    conn_inst = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://offline",
        status=LmsConnection.Status.ACTIVE,
    )
    conn_ta = LmsConnection.objects.create(
        owner=ta,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://offline",
        status=LmsConnection.Status.ACTIVE,
    )
    course = Course.objects.create(
        name="Original Name",
        lms_connection=conn_inst,
        external_course_id="shared-1",
        lms_provider="fake",
        lms_institution="fake://offline",
        last_sync_error="prior error",
    )
    from datetime import timedelta

    from django.utils import timezone as tz

    old_sync = tz.now() - timedelta(days=3)
    Course.objects.filter(pk=course.pk).update(last_sync_at=old_sync)

    class _TaAdapter(_FakeSyncAdapter):
        def get_self(self) -> ProviderSelf:
            return ProviderSelf(provider="fake", provider_user_id="u9", name="TA")

    monkeypatch.setattr(
        "apps.lms.sync.adapter_for_connection",
        lambda conn: _TaAdapter(
            courses=[[ProviderCourse("shared-1", "Renamed By Provider")]],
            rosters={"shared-1": [ProviderUser(provider_user_id="u9", name="TA", role="ta")]},
        ),
    )
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)
    job = Job.objects.create(
        kind=sync.KIND_CONNECTION,
        lms_connection=conn_ta,
        requested_by=ta,
        dedup_key="t-ta2",
    )
    sync.sync_connection_metadata(JobItem.objects.create(job=job, key="d", position=0), job)

    course.refresh_from_db()
    assert course.name == "Original Name"
    assert course.last_sync_at == old_sync
    assert course.last_sync_error == "prior error"
    # The TA still gets their own membership row.
    assert CourseMember.objects.filter(course=course, user=ta, role=CourseMember.Role.TA).exists()


@pytest.mark.django_db
def test_sync_refreshes_lms_settings_defaults_but_preserves_overrides(
    owner: User, db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Metadata sync rewrites only the ``lms_*``/``name`` defaults; the
    instructor's settings overrides keep winning for display."""
    conn = LmsConnection.objects.create(
        owner=owner,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://offline",
        status=LmsConnection.Status.ACTIVE,
    )
    course = Course.objects.create(
        name="Old LMS Name",
        lms_connection=conn,
        external_course_id="shared-1",
        lms_provider="fake",
        lms_institution="fake://offline",
        lms_description="old description",
        lms_term="spring",
        lms_year=2024,
        name_override="Instructor Name",
        term_override="winter",
        year_override=2030,
    )

    monkeypatch.setattr(
        "apps.lms.sync.adapter_for_connection",
        lambda c: _FakeSyncAdapter(
            courses=[
                [
                    ProviderCourse(
                        "shared-1",
                        "New LMS Name",
                        description="new description",
                        term_name="Fall 2026",
                    )
                ]
            ],
            rosters={
                "shared-1": [ProviderUser(provider_user_id="u1", name="Owner", role="instructor")]
            },
        ),
    )
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)
    job = Job.objects.create(
        kind=sync.KIND_CONNECTION,
        lms_connection=conn,
        requested_by=owner,
        dedup_key="t-settings",
    )
    sync.sync_connection_metadata(JobItem.objects.create(job=job, key="d", position=0), job)

    course.refresh_from_db()
    assert course.name == "New LMS Name"
    assert course.lms_description == "new description"
    assert course.lms_term == "fall"
    assert course.lms_year == 2026
    # Overrides are untouched and still win.
    assert course.name_override == "Instructor Name"
    assert course.term_override == "winter"
    assert course.year_override == 2030
    assert course.display_name == "Instructor Name"
    assert course.term == "winter"
    assert course.year == 2030


@pytest.mark.django_db
def test_sync_preserves_explicit_membership_removal(
    owner: User, db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An instructor's remove_member must survive LMS resyncs: the removed
    user's own connection cannot recreate their membership."""
    from apps.courses import services as course_services
    from apps.courses.models import CourseMemberRemoval

    removed_ta = User.objects.create_user(email="gone@example.com", password="pw")
    conn_ta = LmsConnection.objects.create(
        owner=removed_ta,
        provider=LmsConnection.Provider.FAKE,
        base_url="fake://offline",
        status=LmsConnection.Status.ACTIVE,
    )
    course = Course.objects.create(
        name="Shared",
        lms_connection=conn_ta,
        external_course_id="shared-1",
        lms_provider="fake",
        lms_institution="fake://offline",
    )
    # TA starts as a member, then an instructor removes them.
    member = CourseMember.objects.create(course=course, user=removed_ta, role=CourseMember.Role.TA)
    course_services.remove_member(member=member)
    assert CourseMemberRemoval.objects.filter(course=course, user=removed_ta).exists()

    class _GoneAdapter(_FakeSyncAdapter):
        def get_self(self) -> ProviderSelf:
            return ProviderSelf(provider="fake", provider_user_id="u7", name="Gone")

    monkeypatch.setattr(
        "apps.lms.sync.adapter_for_connection",
        lambda conn: _GoneAdapter(
            courses=[[ProviderCourse("shared-1", "Shared")]],
            rosters={"shared-1": [ProviderUser(provider_user_id="u7", name="Gone", role="ta")]},
        ),
    )
    monkeypatch.setattr("apps.lms.sync.time.sleep", lambda s: None)
    job = Job.objects.create(
        kind=sync.KIND_CONNECTION,
        lms_connection=conn_ta,
        requested_by=removed_ta,
        dedup_key="t-gone",
    )
    sync.sync_connection_metadata(JobItem.objects.create(job=job, key="d", position=0), job)

    # Resync must not recreate the membership.
    assert not CourseMember.objects.filter(course=course, user=removed_ta).exists()

    # An explicit instructor re-add clears the tombstone; the next sync
    # may manage membership again.
    course_services.add_member(course=course, email="gone@example.com", role="ta")
    assert not CourseMemberRemoval.objects.filter(course=course, user=removed_ta).exists()
    job2 = Job.objects.create(
        kind=sync.KIND_CONNECTION,
        lms_connection=conn_ta,
        requested_by=removed_ta,
        dedup_key="t-gone2",
    )
    sync.sync_connection_metadata(JobItem.objects.create(job=job2, key="d", position=0), job2)
    assert CourseMember.objects.filter(course=course, user=removed_ta).exists()


# --- roster sync (P02-04) -----------------------------------------------------


def _student(
    pid: str,
    name: str = "Student",
    sis: str | None = None,
    login: str | None = None,
    role: ProviderRole = "student",
    sections: tuple[str, ...] | None = None,
) -> ProviderUser:
    return ProviderUser(
        provider_user_id=pid,
        name=name,
        sis_user_id=sis,
        login_id=login,
        role=role,
        sections=sections,
    )


def _roster_job(course: Course) -> tuple[Job, JobItem]:
    job = Job.objects.create(course=course, kind=sync.KIND_ROSTER, dedup_key=f"roster-{course.pk}")
    return job, JobItem.objects.create(job=job, key="roster", position=0)


@pytest.mark.django_db
def test_roster_sync_upserts_across_pages_and_preserves_ids(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment, Student

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                [_student("s1", "Ada", sis="00123", login="ada@x.edu")],
                [
                    _student("s2", "Bob", sis=None, login=None),
                    _student("t1", "Prof", role="instructor"),
                    _student("o1", "Observer", role="other"),
                ],
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    students = Student.objects.filter(connection=connection)
    # Teacher and unmodeled ("other") enrollment rows are not learners.
    assert students.count() == 2
    ada = students.get(provider_user_id="s1")
    assert ada.sis_user_id == "00123"  # leading zeros preserved
    assert ada.login_id == "ada@x.edu"
    enrollments = Enrollment.objects.filter(course=linked_course)
    assert enrollments.count() == 2
    assert all(e.state == Enrollment.State.ACTIVE for e in enrollments)
    linked_course.refresh_from_db()
    assert linked_course.last_roster_sync_at is not None
    # Learners never become login users.
    assert User.objects.filter(email__in=["ada@x.edu"]).count() == 0
    # Idempotent re-run: no duplicates.
    sync.sync_course_roster(item, job)
    assert Student.objects.filter(connection=connection).count() == 2
    assert Enrollment.objects.filter(course=linked_course).count() == 2


@pytest.mark.django_db
def test_roster_sync_caches_provider_staff(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import StaffEnrollment

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                [
                    _student("s1", "Ada"),
                    _student("t1", "Prof", role="instructor"),
                    _student("t2", "TA One", role="ta", login="ta1@x.edu"),
                    _student("o1", "Observer", role="other"),
                ]
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    staff = StaffEnrollment.objects.filter(course=linked_course)
    # "other" roles are never cached; learners stay enrollments only.
    assert staff.count() == 2
    prof = staff.get(provider_user_id="t1")
    assert prof.role == "instructor" and prof.state == "active"
    assert prof.connection == connection
    ta = staff.get(provider_user_id="t2")
    assert ta.role == "ta" and ta.login_id == "ta1@x.edu"
    # Staff never become login users or course members.
    assert User.objects.filter(email="ta1@x.edu").count() == 0
    assert not CourseMember.objects.filter(course=linked_course, user__email="ta1@x.edu").exists()
    # Idempotent re-run: no duplicates.
    sync.sync_course_roster(item, job)
    assert StaffEnrollment.objects.filter(course=linked_course).count() == 2


@pytest.mark.django_db
def test_roster_sync_staff_reconciles_and_updates(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import StaffEnrollment

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                [
                    _student("t1", "Prof", role="instructor"),
                    _student("t2", "TA One", role="ta"),
                ]
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)
    assert StaffEnrollment.objects.filter(course=linked_course, state="active").count() == 2

    # t2 drops out; t1 keeps their role but is renamed by the provider.
    adapter._rosters = {"c1": [[_student("t1", "Prof Emeritus", role="instructor")]]}
    sync.sync_course_roster(item, job)

    t1 = StaffEnrollment.objects.get(course=linked_course, provider_user_id="t1")
    t2 = StaffEnrollment.objects.get(course=linked_course, provider_user_id="t2")
    assert t1.name == "Prof Emeritus" and t1.state == "active"
    assert t2.state == "inactive"  # row preserved for history

    # t2 returns as a TA → reactivated with the new role.
    adapter._rosters = {
        "c1": [
            [
                _student("t1", "Prof Emeritus", role="instructor"),
                _student("t2", "TA One", role="ta"),
            ]
        ]
    }
    sync.sync_course_roster(item, job)
    t2.refresh_from_db()
    assert t2.state == "active" and t2.role == "ta"


@pytest.mark.django_db
def test_roster_sync_staff_wins_over_learner_role(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment, StaffEnrollment

    # Same provider user id reported as student on page 1 and instructor
    # on page 2: staff wins, no learner enrollment is created.
    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                [_student("u9", "Dual Role")],
                [_student("u9", "Dual Role", role="ta")],
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    assert StaffEnrollment.objects.filter(course=linked_course, provider_user_id="u9").exists()
    assert not Enrollment.objects.filter(course=linked_course).exists()


@pytest.mark.django_db
def test_roster_sync_staff_to_student_transition(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provider user moving from staff to learner reconciles to an
    inactive StaffEnrollment plus an active Enrollment — one person,
    current role wins downstream."""
    from apps.lms.models import Enrollment, StaffEnrollment

    adapter = _FakeSyncAdapter(rosters={"c1": [[_student("u9", "Dual Role", role="ta")]]})
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)
    assert StaffEnrollment.objects.filter(course=linked_course, provider_user_id="u9").exists()

    adapter._rosters = {"c1": [[_student("u9", "Dual Role")]]}
    sync.sync_course_roster(item, job)

    staff = StaffEnrollment.objects.get(course=linked_course, provider_user_id="u9")
    assert staff.state == "inactive"
    enrollment = Enrollment.objects.get(course=linked_course)
    assert enrollment.state == "active"
    assert enrollment.student.provider_user_id == "u9"


@pytest.mark.django_db
def test_roster_staff_api_member_read_and_denies_non_member(
    csrf_client: Client,
    linked_course: Course,
    connection: LmsConnection,
    owner: User,
    db: None,
) -> None:
    from apps.lms.models import StaffEnrollment

    CourseMember.objects.create(course=linked_course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    StaffEnrollment.objects.create(
        course=linked_course,
        connection=connection,
        provider_user_id="t1",
        name="Prof",
        role="instructor",
    )
    _login(csrf_client, "owner@example.com")

    rows = _json(csrf_client.get(f"/api/v1/courses/{linked_course.pk}/roster/staff/"))
    assert rows["count"] == 1
    row = rows["results"][0]
    assert row["name"] == "Prof"
    assert row["role"] == "instructor"
    assert row["state"] == "active"

    User.objects.create_user(email="stranger@example.com", password="pw")
    _login(csrf_client, "stranger@example.com")
    assert csrf_client.get(f"/api/v1/courses/{linked_course.pk}/roster/staff/").status_code == 404


@pytest.mark.django_db
def test_roster_sync_partial_page_failure_preserves_data(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment, Student

    # Seed prior state.
    student = Student.objects.create(
        connection=connection,
        provider_user_id="old1",
        name="Old Student",
    )
    Enrollment.objects.create(course=linked_course, student=student)

    class _FailingRoster(_FakeSyncAdapter):
        def list_roster(
            self, course_id: str, page: int = 1, per_page: int = 50
        ) -> ProviderPage[Any]:
            if page == 2:
                from apps.lms.adapter import LMSProviderError

                raise LMSProviderError("page 2 exploded")
            return ProviderPage(items=[_student("s1")], next_page=2)

    _install_adapter(monkeypatch, _FailingRoster())
    job, item = _roster_job(linked_course)
    from apps.lms.adapter import LMSProviderError

    with pytest.raises(LMSProviderError):
        sync.sync_course_roster(item, job)
    # Full-fetch-before-write: prior enrollment untouched, no partial apply.
    assert Enrollment.objects.filter(course=linked_course).count() == 1
    assert Student.objects.filter(provider_user_id="old1").exists()
    assert not Student.objects.filter(provider_user_id="s1").exists()
    linked_course.refresh_from_db()
    assert linked_course.last_roster_sync_at is None


def _pause_sync_final_course_update(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[threading.Event, threading.Event, list[int]]:
    """Pause the sync thread immediately before its final course-row update.

    This creates the dangerous overlap deterministically: roster child rows
    have already been written, while a concurrent roster deletion is allowed
    to start before the sync may finish. Correct parent-first locking makes
    the deletion wait for the sync transaction instead of deadlocking it.
    """
    entered = threading.Event()
    release = threading.Event()
    sync_thread_ident: list[int] = []
    original_filter = Course.objects.filter

    def filtering(*args: Any, **kwargs: Any) -> Any:
        if sync_thread_ident and threading.get_ident() == sync_thread_ident[0]:
            entered.set()
            if not release.wait(timeout=10):
                raise RuntimeError("Timed out waiting to release sync course update")
        return original_filter(*args, **kwargs)

    monkeypatch.setattr(Course.objects, "filter", filtering)
    return entered, release, sync_thread_ident


def _run_sync_worker(
    item: JobItem,
    job: Job,
    sync_thread_ident: list[int],
    errors: list[str],
) -> threading.Thread:
    def worker() -> None:
        sync_thread_ident.append(threading.get_ident())
        try:
            sync.sync_course_roster(item, job)
        except Exception as exc:
            errors.append(type(exc).__name__)
        finally:
            db_connection.close()

    thread = threading.Thread(target=worker)
    thread.start()
    return thread


@pytest.mark.django_db(transaction=True)
def test_roster_sync_and_student_delete_overlap_do_not_deadlock(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sync row writes overlapping roster deletion serialize without deadlock."""
    from apps.lms.models import Enrollment, Student

    student = Student.objects.create(
        connection=connection,
        provider_user_id="s-overlap",
        name="Overlap Student",
    )
    enrollment = Enrollment.objects.create(course=linked_course, student=student)
    adapter = _FakeSyncAdapter(rosters={"c1": [[_student("s-overlap", "Overlap Student")]]})
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    entered, release, sync_thread_ident = _pause_sync_final_course_update(monkeypatch)
    sync_errors: list[str] = []
    delete_errors: list[str] = []

    sync_thread = _run_sync_worker(item, job, sync_thread_ident, sync_errors)
    assert entered.wait(timeout=10)

    delete_started = threading.Event()

    def delete_worker() -> None:
        try:
            delete_started.set()
            course_services.delete_roster_enrollment(enrollment=enrollment)
        except Exception as exc:
            delete_errors.append(type(exc).__name__)
        finally:
            db_connection.close()

    delete_thread = threading.Thread(target=delete_worker)
    delete_thread.start()
    assert delete_started.wait(timeout=10)
    # Let the deletion reach its blocking course-lock acquisition before
    # allowing sync to attempt the final course write.
    threading.Event().wait(0.2)
    release.set()

    sync_thread.join(timeout=30)
    delete_thread.join(timeout=30)
    assert not sync_thread.is_alive()
    assert not delete_thread.is_alive()
    assert sync_errors == []
    assert delete_errors == []
    assert not Enrollment.objects.filter(pk=enrollment.pk).exists()
    assert not Student.objects.filter(pk=student.pk).exists()
    linked_course.refresh_from_db()
    assert linked_course.last_roster_sync_at is not None


@pytest.mark.django_db(transaction=True)
def test_roster_sync_recreates_provider_student_deleted_by_other_course(
    linked_course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cross-course orphan deletion committing first cannot break re-import."""
    from apps.lms.models import Enrollment, Student

    other_course = Course.objects.create(
        name="Other shared roster course",
        lms_connection=connection,
        external_course_id="c2",
    )
    student = Student.objects.create(
        connection=connection,
        provider_user_id="shared-reimport",
        name="Shared Reimport Student",
    )
    other_enrollment = Enrollment.objects.create(course=other_course, student=student)
    adapter = _FakeSyncAdapter(
        rosters={"c1": [[_student("shared-reimport", "Shared Reimport Student")]]}
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)

    dependencies_entered = threading.Event()
    release_delete = threading.Event()
    original_dependencies = course_services._enrollment_has_dependencies

    def paused_dependencies(enrollment: Enrollment) -> bool:
        dependencies_entered.set()
        if not release_delete.wait(timeout=10):
            raise RuntimeError("Timed out waiting to release deletion")
        return original_dependencies(enrollment)

    monkeypatch.setattr(course_services, "_enrollment_has_dependencies", paused_dependencies)
    sync_errors: list[str] = []
    delete_errors: list[str] = []

    def delete_worker() -> None:
        try:
            course_services.delete_roster_enrollment(enrollment=other_enrollment)
        except Exception as exc:
            delete_errors.append(type(exc).__name__)
        finally:
            db_connection.close()

    def sync_worker() -> None:
        try:
            sync.sync_course_roster(item, job)
        except Exception as exc:
            sync_errors.append(type(exc).__name__)
        finally:
            db_connection.close()

    delete_thread = threading.Thread(target=delete_worker)
    delete_thread.start()
    assert dependencies_entered.wait(timeout=10)
    sync_thread = threading.Thread(target=sync_worker)
    sync_thread.start()
    # Let sync reach its blocking select-for-update on the shared student
    # before deletion commits the orphan removal.
    threading.Event().wait(0.2)
    release_delete.set()

    sync_thread.join(timeout=30)
    delete_thread.join(timeout=30)
    assert not sync_thread.is_alive()
    assert not delete_thread.is_alive()
    assert sync_errors == []
    assert delete_errors == []
    assert not Enrollment.objects.filter(pk=other_enrollment.pk).exists()
    reimported = Student.objects.get(connection=connection, provider_user_id="shared-reimport")
    assert reimported.pk != student.pk
    assert Enrollment.objects.filter(course=linked_course, student=reimported).exists()


@pytest.mark.django_db(transaction=True)
def test_roster_sync_and_member_delete_overlap_do_not_deadlock(
    linked_course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Merged staff removal cannot deadlock against provider staff sync writes."""
    from apps.lms.models import StaffEnrollment

    staff_user = User.objects.create_user(email="sync-ta@example.com", password="pw")
    member = CourseMember.objects.create(
        course=linked_course, user=staff_user, role=CourseMember.Role.TA
    )
    staff_enrollment = StaffEnrollment.objects.create(
        course=linked_course,
        connection=connection,
        provider_user_id="staff-overlap",
        name="Overlap Staff",
        login_id="sync-ta@example.com",
        role=StaffEnrollment.Role.TA,
    )
    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                [_student("staff-overlap", "Overlap Staff", login="sync-ta@example.com", role="ta")]
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    entered, release, sync_thread_ident = _pause_sync_final_course_update(monkeypatch)
    sync_errors: list[str] = []
    delete_errors: list[str] = []

    sync_thread = _run_sync_worker(item, job, sync_thread_ident, sync_errors)
    assert entered.wait(timeout=10)

    delete_started = threading.Event()

    def delete_worker() -> None:
        try:
            delete_started.set()
            course_services.remove_member(member=member)
        except Exception as exc:
            delete_errors.append(type(exc).__name__)
        finally:
            db_connection.close()

    delete_thread = threading.Thread(target=delete_worker)
    delete_thread.start()
    assert delete_started.wait(timeout=10)
    threading.Event().wait(0.2)
    release.set()

    sync_thread.join(timeout=30)
    delete_thread.join(timeout=30)
    assert not sync_thread.is_alive()
    assert not delete_thread.is_alive()
    assert sync_errors == []
    assert delete_errors == []
    assert not CourseMember.objects.filter(pk=member.pk).exists()
    assert not StaffEnrollment.objects.filter(pk=staff_enrollment.pk).exists()
    linked_course.refresh_from_db()
    assert linked_course.last_roster_sync_at is not None


@pytest.mark.django_db(transaction=True)
def test_concurrent_roster_syncs_lock_shared_students_in_consistent_order(
    linked_course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reversed provider rosters still serialize on the same first student."""
    from apps.lms.models import Enrollment, Student

    other_course = Course.objects.create(
        name="Reverse-order roster course",
        lms_connection=connection,
        external_course_id="c2",
    )
    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [[_student("shared-a", "Shared A"), _student("shared-b", "Shared B")]],
            "c2": [[_student("shared-b", "Shared B"), _student("shared-a", "Shared A")]],
        }
    )
    _install_adapter(monkeypatch, adapter)
    first_job, first_item = _roster_job(linked_course)
    second_job, second_item = _roster_job(other_course)

    original_helper = sync._get_or_create_locked_roster_student
    start_barrier = threading.Barrier(2)
    first_lock_acquired = threading.Event()
    release_first_sync = threading.Event()
    state_lock = threading.Lock()
    seen_threads: set[int] = set()
    paused_threads: set[int] = set()

    def pausing_helper(
        student_connection: LmsConnection, provider_user: ProviderUser
    ) -> tuple[Student, bool]:
        ident = threading.get_ident()
        with state_lock:
            first_for_thread = ident not in seen_threads
            if first_for_thread:
                seen_threads.add(ident)
        if first_for_thread:
            try:
                start_barrier.wait(timeout=10)
            except threading.BrokenBarrierError as exc:
                raise RuntimeError("Timed out synchronizing concurrent roster syncs") from exc
        result = original_helper(student_connection, provider_user)
        if first_for_thread:
            with state_lock:
                paused_threads.add(ident)
            first_lock_acquired.set()
            if not release_first_sync.wait(timeout=10):
                raise RuntimeError("Timed out waiting to release first roster sync")
        return result

    monkeypatch.setattr(sync, "_get_or_create_locked_roster_student", pausing_helper)
    sync_errors: list[str] = []

    def sync_worker(item: JobItem, job: Job) -> None:
        try:
            sync.sync_course_roster(item, job)
        except Exception as exc:
            sync_errors.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [
        threading.Thread(target=sync_worker, args=(first_item, first_job)),
        threading.Thread(target=sync_worker, args=(second_item, second_job)),
    ]
    for thread in threads:
        thread.start()

    first_pause_reached = first_lock_acquired.wait(timeout=10)
    # Give the second sync a chance to return from its first student lock. In
    # the correct global ordering it cannot: both syncs attempt the same
    # provider student first, so one remains blocked on the locked row or
    # unique insert.
    threading.Event().wait(0.3)
    with state_lock:
        first_lock_count = len(paused_threads)
    release_first_sync.set()

    for thread in threads:
        thread.join(timeout=30)
    assert all(not thread.is_alive() for thread in threads)
    assert first_pause_reached
    assert first_lock_count == 1
    assert sync_errors == []
    assert Student.objects.filter(connection=connection).count() == 2
    for course in (linked_course, other_course):
        assert Enrollment.objects.filter(course=course).count() == 2
        course.refresh_from_db()
        assert course.last_roster_sync_at is not None


@pytest.mark.django_db(transaction=True)
def test_concurrent_sync_reconciliation_locks_shared_students_in_global_order(
    linked_course: Course,
    connection: LmsConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Complementary present/absent rosters cannot invert propagation locks."""
    from apps.lms.models import Enrollment, Student

    other_course = Course.objects.create(
        name="Complementary roster course",
        lms_connection=connection,
        external_course_id="c2",
    )
    students = {
        pid: Student.objects.create(
            connection=connection,
            provider_user_id=pid,
            name=f"Original {pid}",
        )
        for pid in ("shared-a", "shared-z")
    }
    for course in (linked_course, other_course):
        for student in students.values():
            Enrollment.objects.create(course=course, student=student)

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [[_student("shared-z", "Updated shared-z")]],
            "c2": [[_student("shared-a", "Updated shared-a")]],
        }
    )
    _install_adapter(monkeypatch, adapter)
    first_job, first_item = _roster_job(linked_course)
    second_job, second_item = _roster_job(other_course)

    original_select = sync._select_locked_roster_student
    start_barrier = threading.Barrier(2)
    first_lock_acquired = threading.Event()
    release_first_sync = threading.Event()
    state_lock = threading.Lock()
    seen_threads: set[int] = set()
    paused_threads: set[int] = set()

    def pausing_select(student_connection: LmsConnection, provider_user_id: str) -> Student | None:
        ident = threading.get_ident()
        with state_lock:
            first_for_thread = ident not in seen_threads
            if first_for_thread:
                seen_threads.add(ident)
        if first_for_thread:
            try:
                start_barrier.wait(timeout=10)
            except threading.BrokenBarrierError as exc:
                raise RuntimeError("Timed out synchronizing roster reconciliation syncs") from exc
        result = original_select(student_connection, provider_user_id)
        if first_for_thread:
            with state_lock:
                paused_threads.add(ident)
            first_lock_acquired.set()
            if not release_first_sync.wait(timeout=10):
                raise RuntimeError("Timed out waiting to release reconciliation sync")
        return result

    monkeypatch.setattr(sync, "_select_locked_roster_student", pausing_select)
    sync_errors: list[str] = []

    def sync_worker(item: JobItem, job: Job) -> None:
        try:
            sync.sync_course_roster(item, job)
        except Exception as exc:
            sync_errors.append(type(exc).__name__)
        finally:
            db_connection.close()

    threads = [
        threading.Thread(target=sync_worker, args=(first_item, first_job)),
        threading.Thread(target=sync_worker, args=(second_item, second_job)),
    ]
    for thread in threads:
        thread.start()

    first_pause_reached = first_lock_acquired.wait(timeout=10)
    # Both correct syncs attempt shared-a first even though it is present in
    # only one roster: it sorts before shared-z in each sync's union of
    # present and reconciled students, so the other sync cannot acquire a
    # different first student lock.
    threading.Event().wait(0.3)
    with state_lock:
        first_lock_count = len(paused_threads)
    release_first_sync.set()

    for thread in threads:
        thread.join(timeout=30)
    assert all(not thread.is_alive() for thread in threads)
    assert first_pause_reached
    assert first_lock_count == 1
    assert sync_errors == []

    first_a = Enrollment.objects.get(course=linked_course, student=students["shared-a"])
    first_z = Enrollment.objects.get(course=linked_course, student=students["shared-z"])
    second_a = Enrollment.objects.get(course=other_course, student=students["shared-a"])
    second_z = Enrollment.objects.get(course=other_course, student=students["shared-z"])
    assert first_a.state == Enrollment.State.INACTIVE
    assert first_z.state == Enrollment.State.ACTIVE
    assert second_a.state == Enrollment.State.ACTIVE
    assert second_z.state == Enrollment.State.INACTIVE


@pytest.mark.django_db
def test_roster_sync_reconciles_and_flags_changes(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment, Student

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                [
                    _student("s1", "Ada", sis="1", login="ada@example.edu"),
                    _student("s2", "Bob"),
                ]
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    # s2 drops out; s1 changes name → both flagged for review.
    adapter._rosters = {
        "c1": [[_student("s1", "Ada Lovelace", sis="1", login="ada-new@example.edu")]]
    }
    sync.sync_course_roster(item, job)

    e1 = Enrollment.objects.get(course=linked_course, student__provider_user_id="s1")
    e2 = Enrollment.objects.get(course=linked_course, student__provider_user_id="s2")
    assert e1.state == Enrollment.State.ACTIVE and e1.needs_review is True
    assert e2.state == Enrollment.State.INACTIVE and e2.needs_review is True
    assert e1.review_changes == [
        {"field": "name", "previous": "Ada", "current": "Ada Lovelace"},
        {"field": "login_id", "previous": "ada@example.edu", "current": "ada-new@example.edu"},
    ]
    assert e2.review_changes == [{"field": "state", "previous": "active", "current": "inactive"}]
    # Student/Enrollment rows are preserved (identity data for matching).
    assert Student.objects.filter(provider_user_id="s2").exists()

    # s2 returns → reactivated and flagged again. Evidence accumulates while
    # the row remains unacknowledged, so staff can see both transitions.
    adapter._rosters = {
        "c1": [
            [
                _student("s1", "Ada Lovelace", sis="1", login="ada-new@example.edu"),
                _student("s2", "Bob"),
            ]
        ]
    }
    sync.sync_course_roster(item, job)
    e2.refresh_from_db()
    assert e2.state == Enrollment.State.ACTIVE and e2.needs_review is True
    assert e2.review_changes == [
        {"field": "state", "previous": "active", "current": "inactive"},
        {"field": "state", "previous": "inactive", "current": "active"},
    ]


@pytest.mark.django_db
def test_roster_sync_does_not_reconcile_manual_rows(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment, Student

    manual_student = Student.objects.create(
        connection=None,
        provider_user_id="manual-sync-check",
        name="Manual Learner",
        login_id="manual@example.com",
        manually_added=True,
    )
    manual_enrollment = Enrollment.objects.create(course=linked_course, student=manual_student)
    adapter = _FakeSyncAdapter(rosters={"c1": []})
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)

    sync.sync_course_roster(item, job)

    manual_enrollment.refresh_from_db()
    manual_student.refresh_from_db()
    assert manual_enrollment.state == Enrollment.State.ACTIVE
    assert manual_enrollment.needs_review is False
    assert manual_student.name == "Manual Learner"
    assert manual_student.manually_added is True


@pytest.mark.django_db
def test_roster_sync_identity_change_flags_enrollments_in_other_courses(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment, Student

    other_course = Course.objects.create(
        name="Chem 202",
        lms_connection=connection,
        external_course_id="c2",
    )
    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [[_student("s1", "Ada", sis="1")]],
            "c2": [[_student("s1", "Ada", sis="1")]],
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)
    job2, item2 = _roster_job(other_course)
    sync.sync_course_roster(item2, job2)

    # Identity changes during course c1's sync must flag the shared
    # student's enrollment in c2 as well — c2's own sync already ran and
    # would not re-detect the change.
    adapter._rosters = {
        "c1": [[_student("s1", "Ada Lovelace", sis="1")]],
        "c2": [[_student("s1", "Ada", sis="1")]],
    }
    sync.sync_course_roster(item, job)

    e1 = Enrollment.objects.get(course=linked_course, student__provider_user_id="s1")
    e2 = Enrollment.objects.get(course=other_course, student__provider_user_id="s1")
    assert e1.needs_review is True
    assert e2.needs_review is True
    expected_changes = [{"field": "name", "previous": "Ada", "current": "Ada Lovelace"}]
    assert e1.review_changes == expected_changes
    assert e2.review_changes == expected_changes
    # The shared student record itself is updated once.
    assert Student.objects.get(provider_user_id="s1").name == "Ada Lovelace"


@pytest.mark.django_db
def test_roster_sync_does_not_touch_assignment_metadata_sync_state(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import timedelta

    from django.utils import timezone as tz

    old_sync = tz.now() - timedelta(hours=48)
    Course.objects.filter(pk=linked_course.pk).update(
        last_sync_at=old_sync, last_sync_error="assignment sync failed"
    )
    adapter = _FakeSyncAdapter(rosters={"c1": [[_student("s1", "Ada")]]})
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    linked_course.refresh_from_db()
    assert linked_course.last_roster_sync_at is not None
    # Assignment-metadata freshness/error state is untouched: roster sync
    # must not make stale metadata look fresh or erase its error.
    assert linked_course.last_sync_at == old_sync
    assert linked_course.last_sync_error == "assignment sync failed"


@pytest.mark.django_db
def test_roster_sync_empty_roster_reconciles_all_inactive(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment

    adapter = _FakeSyncAdapter(rosters={"c1": [[_student("s1")]]})
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)
    assert Enrollment.objects.filter(course=linked_course, state="active").count() == 1

    adapter._rosters = {"c1": [[]]}  # type: ignore[dict-item]
    sync.sync_course_roster(item, job)
    assert Enrollment.objects.filter(course=linked_course, state="inactive").count() == 1


@pytest.mark.django_db
def test_roster_sync_stores_sections_and_flags_changes(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment

    adapter = _FakeSyncAdapter(
        rosters={"c1": [[_student("s1", "Ada", sections=("Section A", "Section C"))]]}
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    enrollment = Enrollment.objects.get(course=linked_course, student__provider_user_id="s1")
    assert enrollment.section == "Section A, Section C"
    assert enrollment.needs_review is False

    # A section change updates the field and flags review like other
    # roster-observed changes (ADR 0103).
    adapter._rosters = {"c1": [[_student("s1", "Ada", sections=("Section B",))]]}
    sync.sync_course_roster(item, job)
    enrollment.refresh_from_db()
    assert enrollment.section == "Section B"
    assert enrollment.needs_review is True
    assert enrollment.review_changes == [
        {"field": "section", "previous": "Section A, Section C", "current": "Section B"}
    ]


@pytest.mark.django_db
def test_roster_sync_unions_sections_across_pages(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                [_student("s1", "Ada", sections=("Section A",))],
                [_student("s1", "Ada", sections=("Section C",))],
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    enrollment = Enrollment.objects.get(course=linked_course, student__provider_user_id="s1")
    assert enrollment.section == "Section A, Section C"


@pytest.mark.django_db
def test_roster_sync_without_section_data_preserves_stored_section(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``sections=None`` (NRPS/LTI, providers without section data) must
    not clear a section set by an LTI launch claim (ADR 0103)."""
    from apps.lms.models import Enrollment, Student

    student = Student.objects.create(connection=connection, provider_user_id="s1", name="Ada")
    Enrollment.objects.create(course=linked_course, student=student, section="LTI Section 7")
    adapter = _FakeSyncAdapter(rosters={"c1": [[_student("s1", "Ada")]]})
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    enrollment = Enrollment.objects.get(course=linked_course, student=student)
    assert enrollment.section == "LTI Section 7"


@pytest.mark.django_db
def test_roster_sync_rate_limit_backoff(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.lms.models import Enrollment

    adapter = _FakeSyncAdapter(rosters={"c1": [[_student("s1")]]})
    _install_adapter(monkeypatch, adapter)
    calls = {"n": 0}
    orig = adapter.list_roster

    def _flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            from apps.lms.adapter import LMSRateLimitError

            raise LMSRateLimitError("slow down")
        return orig(*args, **kwargs)

    monkeypatch.setattr(adapter, "list_roster", _flaky)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)
    assert Enrollment.objects.filter(course=linked_course).count() == 1


def test_rate_limit_backoff_honors_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provider ``Retry-After`` guidance overrides the exponential
    schedule (bounded by MAX_PROVIDER_WAIT_SECONDS); absent guidance
    keeps exponential backoff."""
    import types

    from apps.lms.adapter import LMSRateLimitError

    sleeps: list[float] = []
    monkeypatch.setattr(sync, "time", types.SimpleNamespace(sleep=lambda s: sleeps.append(s)))
    calls = {"n": 0}

    def flaky() -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise LMSRateLimitError("slow down", retry_after=7.5)
        if calls["n"] == 2:
            raise LMSRateLimitError("slow down", retry_after=9999.0)
        if calls["n"] == 3:
            raise LMSRateLimitError("slow down")
        return "ok"

    assert sync._with_rate_limit_backoff(flaky) == "ok"
    assert sleeps == [7.5, sync.MAX_PROVIDER_WAIT_SECONDS, 8.0]


@pytest.mark.django_db
def test_connection_sync_fans_out_roster_jobs(
    connection: LmsConnection, owner: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _FakeSyncAdapter(
        courses=[[ProviderCourse("c1", "Bio 101")]],
        rosters={
            "c1": [
                ProviderUser(provider_user_id="u1", name="Owner", role="instructor"),
                _student("s1"),
            ]
        },
    )
    _install_adapter(monkeypatch, adapter)
    job = Job.objects.create(
        kind=sync.KIND_CONNECTION,
        lms_connection=connection,
        requested_by=owner,
        dedup_key="conn-fanout",
    )
    sync.sync_connection_metadata(JobItem.objects.create(job=job, key="d", position=0), job)
    kinds = set(Job.objects.values_list("kind", flat=True))
    assert sync.KIND_COURSE in kinds and sync.KIND_ROSTER in kinds


@pytest.mark.django_db
def test_roster_api_member_read_and_trigger(
    csrf_client: Client,
    linked_course: Course,
    connection: LmsConnection,
    owner: User,
    db: None,
) -> None:
    from apps.lms.models import Enrollment, Student

    CourseMember.objects.create(course=linked_course, user=owner, role=CourseMember.Role.INSTRUCTOR)
    student = Student.objects.create(
        connection=connection,
        provider_user_id="s1",
        name="Ada",
        sis_user_id="00123",
    )
    Enrollment.objects.create(
        course=linked_course,
        student=student,
        needs_review=True,
        review_changes=[{"field": "section", "previous": None, "current": "Section 9"}],
    )
    _login(csrf_client, "owner@example.com")

    rows = _json(csrf_client.get(f"/api/v1/courses/{linked_course.pk}/roster/"))
    assert rows["count"] == 1
    row = rows["results"][0]
    assert row["student_name"] == "Ada"
    assert row["provider_user_id"] == "s1"
    assert row["sis_user_id"] == "00123"
    assert row["state"] == "active"
    assert row["needs_review"] is True
    assert row["review_changes"] == [{"field": "section", "previous": None, "current": "Section 9"}]

    # Instructor can trigger roster sync via the jobs endpoint.
    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/courses/{linked_course.pk}/jobs/",
        {"kind": "lms.roster_sync"},
    )
    assert response.status_code == 201
    assert _json(response)["kind"] == "lms.roster_sync"


@pytest.mark.django_db
def test_roster_api_denies_non_member(csrf_client: Client, linked_course: Course, db: None) -> None:
    User.objects.create_user(email="stranger@example.com", password="pw")
    _login(csrf_client, "stranger@example.com")
    assert csrf_client.get(f"/api/v1/courses/{linked_course.pk}/roster/").status_code == 404


# --- provider observer synchronization (ADRs 0137/0143) ----------------------


def _observer(
    pid: str,
    name: str = "Observer",
    login: str | None = "observer@example.com",
    role: ProviderRole = "other",
) -> ProviderUser:
    return ProviderUser(
        provider_user_id=pid,
        name=name,
        login_id=login,
        role=role,
        is_observer=True,
    )


@pytest.mark.django_db
def test_roster_sync_provisions_untargeted_observer_account(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.accounts.models import PasswordResetRequest
    from apps.courses import services as course_services
    from apps.courses.models import CourseObserverGrant
    from apps.lms.models import Enrollment

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                _student("s1", "Alex Doe", login="alex@example.com"),
                _observer("po1", "Sam Observer", "Observer@Example.com"),
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    user = User.objects.get(email="observer@example.com")
    assert not user.has_usable_password()
    assert PasswordResetRequest.objects.filter(user=user).count() == 1
    grant = CourseObserverGrant.objects.get(course=linked_course, user=user)
    assert grant.source == CourseObserverGrant.Source.PROVIDER
    assert grant.targets.count() == 0
    assert grant.state == CourseObserverGrant.State.ACTIVE
    assert grant.provider_user_id == "po1"
    assert grant.provider_name == "Sam Observer"

    # Observer rows are not learner roster identities, and provisioning alone
    # does not expose any student to the observer.
    enrollment = Enrollment.objects.get(course=linked_course, student__provider_user_id="s1")
    assert not Enrollment.objects.filter(
        course=linked_course, student__provider_user_id="po1"
    ).exists()
    assert course_services.observer_enrollment_for(user, linked_course, enrollment.pk) is None

    # Idempotent re-run: no duplicate user/grant/reset intent.
    sync.sync_course_roster(item, job)
    assert CourseObserverGrant.objects.filter(course=linked_course, user=user).count() == 1
    assert PasswordResetRequest.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_roster_sync_rejects_invalid_observer_login_without_access(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.courses.models import CourseObserverGrant

    adapter = _FakeSyncAdapter(
        rosters={"c1": [_observer("po-invalid", "Sam Observer", "not-an-email")]}
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    assert not User.objects.filter(email="not-an-email").exists()
    assert not CourseObserverGrant.objects.filter(course=linked_course).exists()


@pytest.mark.django_db
def test_observer_reconciliation_preserves_independent_manual_grant(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.courses import services as course_services
    from apps.courses.models import CourseObserverGrant
    from apps.lms.models import Enrollment, Student

    instructor = User.objects.create_user(email="instructor@example.com", password="pw")
    student = Student.objects.create(connection=connection, provider_user_id="s1", name="Alex Doe")
    enrollment = Enrollment.objects.create(course=linked_course, student=student)
    grant, _created = course_services.add_manual_observer(
        course=linked_course,
        name="Sam Observer",
        email="observer@example.com",
        enrollment_ids=[enrollment.pk],
        actor=instructor,
        app_origin="http://testserver",
    )
    user = grant.user

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                _student("s1", "Alex Doe"),
                _observer("po1", "Sam Observer", "observer@example.com"),
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    grant.refresh_from_db()
    provider_grant = CourseObserverGrant.objects.get(
        course=linked_course, source=CourseObserverGrant.Source.PROVIDER
    )
    assert grant.state == CourseObserverGrant.State.ACTIVE
    assert provider_grant.user == user
    assert provider_grant.state == CourseObserverGrant.State.ACTIVE

    # Removing the provider role disables only provider provenance. The manual
    # target remains independently usable.
    adapter._rosters = {"c1": [_student("s1", "Alex Doe")]}
    sync.sync_course_roster(item, job)
    grant.refresh_from_db()
    provider_grant.refresh_from_db()
    assert provider_grant.state == CourseObserverGrant.State.INACTIVE
    assert grant.state == CourseObserverGrant.State.ACTIVE
    assert course_services.observer_enrollment_for(user, linked_course, enrollment.pk) is not None


@pytest.mark.django_db
def test_roster_sync_preserves_staff_selected_provider_observer_targets(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Roster sync owns provider grant lifecycle, never staff target choices."""
    from apps.courses.models import CourseObserverGrant, CourseObserverTarget
    from apps.lms.models import Enrollment

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                _student("s1", "Alex Doe"),
                _observer("po1", "Sam Observer", "observer@example.com"),
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)
    grant = CourseObserverGrant.objects.get(course=linked_course)
    enrollment = Enrollment.objects.get(course=linked_course, student__provider_user_id="s1")
    CourseObserverTarget.objects.create(grant=grant, enrollment=enrollment)

    sync.sync_course_roster(item, job)

    grant.refresh_from_db()
    assert grant.state == CourseObserverGrant.State.ACTIVE
    assert list(grant.targets.values_list("enrollment_id", flat=True)) == [enrollment.pk]


@pytest.mark.django_db
def test_observer_role_overlap_with_staff_is_independent(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.courses.models import CourseObserverGrant
    from apps.lms.models import StaffEnrollment

    adapter = _FakeSyncAdapter(
        rosters={
            "c1": [
                _observer(
                    "overlap1",
                    "Sam Observer",
                    "observer@example.com",
                    role="instructor",
                )
            ]
        }
    )
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)

    assert StaffEnrollment.objects.get(course=linked_course).role == "instructor"
    grant = CourseObserverGrant.objects.get(course=linked_course)
    assert grant.targets.count() == 0
    assert grant.user.email == "observer@example.com"


@pytest.mark.django_db
def test_partial_roster_fetch_does_not_revoke_existing_provider_observer(
    linked_course: Course, connection: LmsConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from django.utils import timezone

    from apps.courses.models import CourseObserverGrant

    user = User.objects.create_user(email="observer@example.com", password=None)
    grant = CourseObserverGrant.objects.create(
        course=linked_course,
        user=user,
        connection=connection,
        provider_user_id="po1",
        source=CourseObserverGrant.Source.PROVIDER,
    )
    adapter = _FakeSyncAdapter(rosters={"c1": [[_observer("po1")], [_student("s2")]]})

    def fail_second_page(course_id: str, page: int = 1, per_page: int = 50) -> ProviderPage[Any]:
        if page == 2:
            from apps.lms.adapter import LMSRateLimitError

            raise LMSRateLimitError("slow down")
        return ProviderPage(items=[_observer("po1")], next_page=2)

    monkeypatch.setattr(adapter, "list_roster", fail_second_page)
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    before = timezone.now()
    from apps.lms.adapter import LMSRateLimitError

    with pytest.raises(LMSRateLimitError):
        sync.sync_course_roster(item, job)
    grant.refresh_from_db()
    assert grant.state == CourseObserverGrant.State.ACTIVE
    assert grant.updated_at < before


@pytest.mark.django_db
def test_full_roster_fetch_revokes_missing_provider_observer_with_audit_event(
    linked_course: Course, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A complete roster without the observer deactivates the grant and audits it."""
    from apps.courses.models import CourseObserverEvent, CourseObserverGrant

    adapter = _FakeSyncAdapter(rosters={"c1": [_observer("po1")]})
    _install_adapter(monkeypatch, adapter)
    job, item = _roster_job(linked_course)
    sync.sync_course_roster(item, job)
    grant = CourseObserverGrant.objects.get(course=linked_course)
    assert grant.state == CourseObserverGrant.State.ACTIVE

    adapter._rosters = {"c1": [_student("s2")]}
    Job.objects.filter(pk=job.pk).update(status=Job.Status.SUCCEEDED)
    job2, item2 = _roster_job(linked_course)
    sync.sync_course_roster(item2, job2)
    grant.refresh_from_db()
    assert grant.state == CourseObserverGrant.State.INACTIVE
    event = grant.events.filter(action=CourseObserverEvent.Action.REVOKED).get()
    assert event.actor is None
