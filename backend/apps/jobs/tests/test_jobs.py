"""Job infrastructure tests (P02-02).

Covers: idempotent create/dedup, dispatch intent + sweep recovery,
worker execution guards (terminal skip, cancellation between items,
per-item failure), and the course-scoped API authorization.
"""

import json
import threading
import time
from collections.abc import Generator
from datetime import timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from django.conf import settings
from django.db import connections, transaction
from django.test import Client
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import Course, CourseMember
from apps.jobs import registry, services
from apps.jobs import tasks as job_tasks
from apps.jobs.celery_requests import AcknowledgeOnReceiptRequest
from apps.jobs.models import Job, JobItem
from apps.jobs.tasks import _run_job_body, sweep_dispatch
from config.celery import app as celery_app
from config.exceptions import ConflictError


def _ok_handler(_item: JobItem, _job: Job) -> None:
    return None


def _boom_handler(_item: JobItem, _job: Job) -> None:
    raise RuntimeError("provider exploded https://secret.example.com?token=abc")


@pytest.fixture
def kind() -> Generator[str]:
    registry.register_job_kind("test.kind", _ok_handler)
    yield "test.kind"
    registry.unregister_job_kind("test.kind")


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
def course(db: None, instructor: User) -> Course:
    course = Course.objects.create(name="Biology 101")
    CourseMember.objects.create(course=course, user=instructor, role=CourseMember.Role.INSTRUCTOR)
    return course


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


# --- broker trigger acknowledgement -----------------------------------------


def test_job_wrapper_tasks_acknowledge_trigger_on_receipt() -> None:
    """ADR 0148: job wrappers are dispatch triggers, not multi-hour broker
    deliveries. PostgreSQL job rows/leases/sweeps own recovery, so the
    broker message must be acknowledged on receipt instead of after all
    items complete."""
    for task in (job_tasks.run_job, job_tasks.run_job_heavy, job_tasks.run_job_runner):
        assert task.acks_late is False
        assert task.reject_on_worker_lost is False
        assert task.Request is AcknowledgeOnReceiptRequest


def test_job_trigger_request_acknowledges_after_construction() -> None:
    """The custom Request schedules acknowledgement as soon as Celery has
    decoded/validated the message, before ETA or pool queuing; Celery's
    later acknowledgement path is idempotent."""
    acknowledgements: list[tuple[Any, ...]] = []
    headers = {"id": "task-id", "task": "jobs.run_job"}
    body: tuple[tuple[int], dict[str, Any], None] = ((1,), {}, None)
    message = SimpleNamespace(
        headers=headers,
        body=body,
        payload=body,
        content_type="application/json",
        content_encoding="utf-8",
        delivery_info={"exchange": "celery", "routing_key": "celery"},
        properties={},
    )

    request = AcknowledgeOnReceiptRequest(
        message,
        on_ack=lambda *args: acknowledgements.append(args),
        hostname="worker@example",
        eventer=None,
        app=job_tasks.run_job.app,
        connection_errors=(ConnectionError,),
        task=job_tasks.run_job,
        body=body,
        headers=headers,
        decoded=True,
        utc=True,
    )

    assert request.acknowledged is True
    assert len(acknowledgements) == 1
    request.acknowledge()
    assert len(acknowledgements) == 1


# --- service layer ---------------------------------------------------------


@pytest.mark.django_db
def test_create_job_dedups_active(course: Course, instructor: User, kind: str) -> None:
    job1, created1 = services.create_job(course=course, kind=kind, actor=instructor)
    job2, created2 = services.create_job(course=course, kind=kind, actor=instructor)
    assert created1 and not created2
    assert job1.pk == job2.pk
    assert job1.dispatch_pending is True
    assert Job.objects.count() == 1


@pytest.mark.django_db
def test_create_allows_new_after_terminal(course: Course, instructor: User, kind: str) -> None:
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    Job.objects.filter(pk=job.pk).update(status=Job.Status.SUCCEEDED)
    job2, created2 = services.create_job(course=course, kind=kind, actor=instructor)
    assert created2 and job2.pk != job.pk


@pytest.mark.django_db
def test_create_rejects_unknown_kind(course: Course, instructor: User) -> None:
    with pytest.raises(exceptions.ValidationError):
        services.create_job(course=course, kind="nope", actor=instructor)


@pytest.mark.django_db
def test_request_cancel_and_terminal_conflict(course: Course, instructor: User, kind: str) -> None:
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    job = services.request_cancel(job)
    assert job.status == Job.Status.CANCELLED
    with pytest.raises(ConflictError):
        services.request_cancel(job)


# --- worker execution --------------------------------------------------------


@pytest.mark.django_db
def test_run_job_processes_items(course: Course, instructor: User, kind: str) -> None:
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    # Drop the default single item; this test drives a custom item set.
    JobItem.objects.filter(job=job, key="main").delete()
    for i in range(3):
        JobItem.objects.create(job=job, key=f"u{i}", position=i)
    Job.objects.filter(pk=job.pk).update(total_items=3)
    _run_job_body(job.pk)
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
    assert job.dispatch_pending is False
    assert job.completed_items == 3
    assert JobItem.objects.filter(job=job, status=JobItem.Status.SUCCEEDED).count() == 3


@pytest.mark.django_db
def test_run_job_finalization_recomputes_interrupted_progress(
    course: Course, instructor: User, kind: str
) -> None:
    """Recovery after a crash between item-terminal and progress-counter
    writes must not finalize with a stale authoritative completed count."""
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    item = JobItem.objects.get(job=job)
    Job.objects.filter(pk=job.pk).update(
        status=Job.Status.RUNNING,
        dispatch_pending=False,
        started_at=timezone.now(),
        completed_items=0,
    )
    JobItem.objects.filter(pk=item.pk).update(
        status=JobItem.Status.SUCCEEDED, claimed_at=None, updated_at=timezone.now()
    )

    assert _run_job_body(job.pk) is True
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
    assert job.completed_items == 1


@pytest.mark.django_db
def test_run_job_skips_terminal_and_duplicate(course: Course, instructor: User, kind: str) -> None:
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    _run_job_body(job.pk)
    job.refresh_from_db()
    first_finished = job.finished_at
    _run_job_body(job.pk)  # redelivery after success: no-op
    job.refresh_from_db()
    assert job.finished_at == first_finished


@pytest.mark.django_db
def test_run_job_cancellation_between_items(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    JobItem.objects.filter(job=job, key="main").delete()
    for i in range(3):
        JobItem.objects.create(job=job, key=f"u{i}", position=i)

    def _cancel_midway(item: JobItem, _job: Job) -> None:
        if item.key == "u0":
            Job.objects.filter(pk=job.pk).update(status=Job.Status.CANCELLED)

    registry.register_job_kind("test.cancel", _cancel_midway)
    try:
        Job.objects.filter(pk=job.pk).update(kind="test.cancel")
        _run_job_body(job.pk)
    finally:
        registry.unregister_job_kind("test.cancel")
    job.refresh_from_db()
    assert job.status == Job.Status.CANCELLED
    statuses = list(
        JobItem.objects.filter(job=job).order_by("position").values_list("status", flat=True)
    )
    assert statuses == [
        JobItem.Status.SUCCEEDED,
        JobItem.Status.SKIPPED,
        JobItem.Status.SKIPPED,
    ]


@pytest.mark.django_db
def test_run_job_cancelled_before_first_delivery_skips_pending(
    course: Course, instructor: User, kind: str
) -> None:
    """request_cancel on a pending job must still terminate its items.

    Without this, pending JobItems (and domain records behind them,
    e.g. export outcomes) would linger forever — a later job's item
    resolver could resurrect work nobody re-authorized.
    """
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    JobItem.objects.filter(job=job, key="main").delete()
    for i in range(2):
        JobItem.objects.create(job=job, key=f"u{i}", position=i)
    services.request_cancel(job)

    assert _run_job_body(job.pk) is True
    job.refresh_from_db()
    assert job.status == Job.Status.CANCELLED
    assert JobItem.objects.filter(job=job, status=JobItem.Status.SKIPPED).count() == 2
    assert JobItem.objects.filter(job=job, status=JobItem.Status.PENDING).count() == 0


@pytest.mark.django_db
def test_run_job_skips_fresh_claim_concurrent_delivery(course: Course, instructor: User) -> None:
    """A duplicate delivery must not execute an item claimed by a live worker."""
    calls: list[str] = []

    def _recording(item: JobItem, _job: Job) -> None:
        calls.append(item.key)

    registry.register_job_kind("test.claim", _recording)
    try:
        job = Job.objects.create(course=course, kind="test.claim", dedup_key="claim:1")
        item = JobItem.objects.create(job=job, key="u0", position=0)
        # Simulate another worker's in-flight claim.
        JobItem.objects.filter(pk=item.pk).update(
            status=JobItem.Status.RUNNING,
            claimed_at=timezone.now(),
            attempts=1,
        )
        assert _run_job_body(job.pk) is False  # unfinished: caller reschedules
    finally:
        registry.unregister_job_kind("test.claim")
    item.refresh_from_db()
    job.refresh_from_db()
    assert calls == []  # handler never ran for the claimed item
    assert item.status == JobItem.Status.RUNNING
    assert item.attempts == 1
    # Job must not be marked finished while a live claim is outstanding.
    assert job.status == Job.Status.RUNNING


@pytest.mark.django_db
def test_immediate_redelivery_recovers_after_worker_loss(course: Course, instructor: User) -> None:
    """Realistic worker-loss path: redelivery arrives while the dead
    worker's claim is still fresh → reschedules; once the lease expires
    a later delivery reclaims the item and the job finishes."""
    calls: list[str] = []

    def _recording(item: JobItem, _job: Job) -> None:
        calls.append(item.key)

    registry.register_job_kind("test.recovery", _recording)
    try:
        job, _ = services.create_job(course=course, kind="test.recovery", actor=instructor)
        JobItem.objects.filter(job=job, key="main").delete()
        item = JobItem.objects.create(job=job, key="u0", position=0)
        # Worker claimed the item, then died mid-handler.
        JobItem.objects.filter(pk=item.pk).update(
            status=JobItem.Status.RUNNING,
            claimed_at=timezone.now(),
            attempts=1,
        )
        # Sweeper/redelivered execution while the claim is still fresh:
        # nothing runs — but the delivery reports unfinished work.
        assert _run_job_body(job.pk) is False
        assert calls == []
        # Claim lease expires; the rescheduled/redelivered task reclaims.
        JobItem.objects.filter(pk=item.pk).update(claimed_at=timezone.now() - timedelta(minutes=20))
        assert _run_job_body(job.pk) is True
    finally:
        registry.unregister_job_kind("test.recovery")
    item.refresh_from_db()
    job.refresh_from_db()
    assert calls == ["u0"]
    assert item.status == JobItem.Status.SUCCEEDED
    assert item.attempts == 2
    assert job.status == Job.Status.SUCCEEDED


@pytest.mark.django_db
def test_run_job_reclaims_stale_claim(course: Course, instructor: User) -> None:
    """A claim older than the lease is treated as worker loss and retried."""
    calls: list[str] = []

    def _recording(item: JobItem, _job: Job) -> None:
        calls.append(item.key)

    registry.register_job_kind("test.stale", _recording)
    try:
        job = Job.objects.create(course=course, kind="test.stale", dedup_key="stale:1")
        item = JobItem.objects.create(job=job, key="u0", position=0)
        JobItem.objects.filter(pk=item.pk).update(
            status=JobItem.Status.RUNNING,
            claimed_at=timezone.now() - timedelta(minutes=20),
            attempts=1,
        )
        _run_job_body(job.pk)
    finally:
        registry.unregister_job_kind("test.stale")
    item.refresh_from_db()
    job.refresh_from_db()
    assert calls == ["u0"]
    assert item.status == JobItem.Status.SUCCEEDED
    assert item.attempts == 2
    assert item.claimed_at is None
    assert job.status == Job.Status.SUCCEEDED


# transaction=True: the heartbeat runs on its own DB connection and can
# only see committed rows, matching production autocommit behavior.
@pytest.mark.django_db(transaction=True)
def test_claim_heartbeat_renews_lease_during_long_handler(
    course: Course, instructor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A handler running past a single lease interval keeps its claim
    fresh via heartbeat, so it cannot be reclaimed mid-execution."""
    import time

    seen: list[Any] = []

    def _slow(item: JobItem, _job: Job) -> None:
        seen.append(JobItem.objects.get(pk=item.pk).claimed_at)  # ~claim time
        time.sleep(0.4)
        seen.append(JobItem.objects.get(pk=item.pk).claimed_at)  # after renewals

    registry.register_job_kind("test.beat", _slow)
    monkeypatch.setattr("apps.jobs.tasks.CLAIM_RENEW_INTERVAL", timedelta(milliseconds=50))
    # on_commit fires for real under transaction=True; don't hit a broker.
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: None)
    try:
        job, _ = services.create_job(course=course, kind="test.beat", actor=instructor)
        JobItem.objects.filter(job=job, key="main").delete()
        JobItem.objects.create(job=job, key="u0", position=0)
        _run_job_body(job.pk)
    finally:
        registry.unregister_job_kind("test.beat")
    assert len(seen) == 2 and all(t is not None for t in seen)
    # The claim observed late in the handler was renewed during execution.
    assert seen[1] > seen[0]
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED


def test_item_parallelism_registration_is_bounded() -> None:
    """Parallel execution is explicit per kind and clamped to the hard cap."""
    registry.register_job_kind("test.serial", _ok_handler)
    registry.register_job_kind("test.wide", _ok_handler, item_parallelism=999)
    try:
        assert registry.get_item_parallelism("test.serial") == 1
        assert registry.get_item_parallelism("test.wide") == registry.MAX_ITEM_PARALLELISM
        assert registry.get_item_parallelism("missing.kind") == 1
    finally:
        registry.unregister_job_kind("test.serial")
        registry.unregister_job_kind("test.wide")


@pytest.mark.django_db(transaction=True)
def test_parallel_kind_processes_independent_items_concurrently(
    course: Course, instructor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kind opted into parallelism overlaps independent item handlers.

    The barrier can only release when both items are in flight at once;
    under the default sequential runner it would time out instead.
    """
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: None)
    barrier = threading.Barrier(2)
    calls: list[str] = []

    def _parallel(item: JobItem, _job: Job) -> None:
        calls.append(item.key)
        barrier.wait(timeout=10)

    registry.register_job_kind("test.parallel", _parallel, item_parallelism=2)
    try:
        job, _ = services.create_job(course=course, kind="test.parallel", actor=instructor)
        JobItem.objects.filter(job=job, key="main").delete()
        for i in range(2):
            JobItem.objects.create(job=job, key=f"u{i}", position=i)
        assert _run_job_body(job.pk) is True
    finally:
        registry.unregister_job_kind("test.parallel")
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
    assert job.completed_items == 2
    assert sorted(calls) == ["u0", "u1"]
    assert JobItem.objects.filter(job=job, status=JobItem.Status.SUCCEEDED).count() == 2


@pytest.mark.django_db(transaction=True)
def test_parallel_kind_stops_scheduling_after_cancellation(
    course: Course, instructor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancellation is still cooperative between units in parallel mode.

    Items already claimed/in flight may finish, exactly as a sequential
    in-flight item may, but no additional pending units are started after
    the delivery observes the cancellation.
    """
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: None)
    barrier = threading.Barrier(2)
    calls: list[str] = []

    def _cancel_inside_first_batch(item: JobItem, _job: Job) -> None:
        calls.append(item.key)
        if item.key == "u0":
            Job.objects.filter(pk=job.pk).update(status=Job.Status.CANCELLED)
        barrier.wait(timeout=10)

    registry.register_job_kind(
        "test.parallel-cancel", _cancel_inside_first_batch, item_parallelism=2
    )
    try:
        job, _ = services.create_job(course=course, kind="test.parallel-cancel", actor=instructor)
        JobItem.objects.filter(job=job, key="main").delete()
        for i in range(4):
            JobItem.objects.create(job=job, key=f"u{i}", position=i)
        assert _run_job_body(job.pk) is True
    finally:
        registry.unregister_job_kind("test.parallel-cancel")
    job.refresh_from_db()
    assert job.status == Job.Status.CANCELLED
    assert sorted(calls) == ["u0", "u1"]
    statuses = dict(JobItem.objects.filter(job=job).values_list("key", "status"))
    assert statuses == {
        "u0": JobItem.Status.SUCCEEDED,
        "u1": JobItem.Status.SUCCEEDED,
        "u2": JobItem.Status.SKIPPED,
        "u3": JobItem.Status.SKIPPED,
    }


@pytest.mark.django_db
def test_run_job_aborts_when_requester_revoked(course: Course, instructor: User) -> None:
    """Removing/demoting the requester mid-job stops further units."""
    calls: list[str] = []

    def _revoke_midway(item: JobItem, _job: Job) -> None:
        calls.append(item.key)
        if item.key == "u0":
            CourseMember.objects.filter(course=course, user=instructor).delete()

    registry.register_job_kind("test.revoke", _revoke_midway)
    try:
        job, _ = services.create_job(course=course, kind="test.revoke", actor=instructor)
        JobItem.objects.filter(job=job, key="main").delete()
        for i in range(3):
            JobItem.objects.create(job=job, key=f"u{i}", position=i)
        _run_job_body(job.pk)
    finally:
        registry.unregister_job_kind("test.revoke")
    job.refresh_from_db()
    assert calls == ["u0"]  # only the first unit ran
    assert job.status == Job.Status.FAILED
    assert "no longer authorized" in job.error
    statuses = list(
        JobItem.objects.filter(job=job).order_by("position").values_list("status", flat=True)
    )
    assert statuses == [
        JobItem.Status.SUCCEEDED,
        JobItem.Status.SKIPPED,
        JobItem.Status.SKIPPED,
    ]


@pytest.mark.django_db
def test_run_job_item_failure_marks_job_failed(
    course: Course, instructor: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry.register_job_kind("test.boom", _boom_handler)
    try:
        job = Job.objects.create(course=course, kind="test.boom", dedup_key="boom:1")
        JobItem.objects.create(job=job, key="u0", position=0)
        _run_job_body(job.pk)
    finally:
        registry.unregister_job_kind("test.boom")
    job.refresh_from_db()
    assert job.status == Job.Status.FAILED
    item = JobItem.objects.get(job=job)
    assert item.status == JobItem.Status.FAILED
    # Stored error is sanitized: class name + redacted text only — the
    # credential-bearing URL query must not survive.
    assert item.error.startswith("RuntimeError:")
    assert "provider exploded" in item.error
    assert "token=abc" not in item.error
    assert "?" not in item.error.split("provider exploded")[0]


@pytest.mark.parametrize(
    ("exc", "must_not_contain", "must_contain"),
    [
        (
            RuntimeError("GET https://canvas.example.com/api/v1/x?token=SECRET123 failed"),
            ["SECRET123", "token="],
            ["RuntimeError", "https://canvas.example.com/api/v1/x"],
        ),
        (
            ValueError('auth failed password="hunter2" for user'),
            ["hunter2"],
            ["ValueError", "<redacted>"],
        ),
        (
            RuntimeError("ok message, no secrets"),
            [],
            ["RuntimeError", "ok message"],
        ),
        (
            RuntimeError("request failed: Authorization: Bearer abc.def.ghi-jwt"),
            ["abc.def.ghi-jwt", "Bearer abc"],
            ["RuntimeError", "<redacted>"],
        ),
        (
            RuntimeError(
                "download https://user:s3cr3t@files.example.com/p/report.pdf?sig=ZZZ failed"
            ),
            ["s3cr3t", "user:", "sig=ZZZ", "ZZZ"],
            ["RuntimeError", "https://files.example.com/p/report.pdf"],
        ),
    ],
)
def test_sanitize_error_redacts_secrets(
    exc: BaseException, must_not_contain: list[str], must_contain: list[str]
) -> None:
    result = services.sanitize_error(exc)
    for secret in must_not_contain:
        assert secret not in result
    for safe in must_contain:
        assert safe in result


@pytest.mark.django_db
def test_redelivery_finishes_failed_when_prior_delivery_failed_item(
    course: Course, instructor: User
) -> None:
    """A redelivery skips items another delivery already failed; final
    job status must derive from persisted item states, not the local
    any-failed flag of whichever delivery happens to finish."""

    def _flaky(item: JobItem, _job: Job) -> None:
        if item.key == "u0":
            raise RuntimeError("boom")

    registry.register_job_kind("test.flaky", _flaky)
    try:
        job, _ = services.create_job(course=course, kind="test.flaky", actor=instructor)
        JobItem.objects.filter(job=job, key="main").delete()
        JobItem.objects.create(job=job, key="u0", position=0)
        item1 = JobItem.objects.create(job=job, key="u1", position=1)
        # Delivery 1: u0 fails, u1 is claimed by another live worker, so
        # this delivery reports unfinished work and returns without
        # finishing the job.
        JobItem.objects.filter(pk=item1.pk).update(
            status=JobItem.Status.RUNNING, claimed_at=timezone.now()
        )
        assert _run_job_body(job.pk) is False
        job.refresh_from_db()
        assert job.status == Job.Status.RUNNING
        # Delivery 2 (redelivery/reschedule): u1's claim is now stale, so
        # it is reclaimed and succeeds; u0 stays failed. The job must
        # finish FAILED, not SUCCEEDED.
        JobItem.objects.filter(pk=item1.pk).update(
            claimed_at=timezone.now() - timedelta(minutes=20)
        )
        assert _run_job_body(job.pk) is True
    finally:
        registry.unregister_job_kind("test.flaky")
    job.refresh_from_db()
    assert job.status == Job.Status.FAILED
    assert "1 job item(s) failed" in job.error
    statuses = dict(JobItem.objects.filter(job=job).values_list("key", "status"))
    assert statuses == {"u0": JobItem.Status.FAILED, "u1": JobItem.Status.SUCCEEDED}


@pytest.mark.django_db(transaction=True)
def test_finish_serializes_against_concurrent_item_enqueue(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An item enqueued while a delivery finishes must not be orphaned.

    Regression for the finish race: the non-terminal check and job
    completion now hold the job row lock, so an item-adding path (the
    same ``select_for_update`` pattern every ``enqueue_*`` service
    uses) either lands before the check — deferring finish — or blocks
    until the job is terminal and then targets a fresh job. Without the
    lock a pending item could commit between the check and ``_finish``,
    leaving it stranded on a succeeded job forever.
    """
    # transaction=True fires on_commit for real; keep dispatch publishes
    # inert so the job stays queued for the delivery thread below.
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: None)
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    JobItem.objects.filter(job=job, key="main").delete()
    JobItem.objects.create(job=job, key="u0", position=0)

    in_finish = threading.Event()
    release_finish = threading.Event()
    real_finish = job_tasks._finish

    def _pausing_finish(j: Job, status: str) -> None:
        in_finish.set()
        release_finish.wait(timeout=30)
        real_finish(j, status)

    monkeypatch.setattr(job_tasks, "_finish", _pausing_finish)

    errors: list[BaseException] = []

    def _deliver() -> None:
        try:
            _run_job_body(job.pk)
        except BaseException as exc:
            errors.append(exc)
        finally:
            connections.close_all()

    def _enqueue_extra() -> None:
        """Mirror the enqueue_* pattern: reuse the active job when seen,
        otherwise fall through to a fresh job on the next attempt."""
        last_job: Job | None = None
        try:
            for _attempt in range(2):
                with transaction.atomic():
                    j, _created = services.create_job(kind=kind, actor=instructor, course=course)
                    locked = Job.objects.select_for_update().get(pk=j.pk)
                    last_job = locked
                    if locked.status in Job.ACTIVE_STATUSES:
                        JobItem.objects.get_or_create(
                            job=locked, key="extra", defaults={"position": 50}
                        )
                        enq_result["job"] = locked
                        return
            assert last_job is not None
            enq_result["job"] = last_job
        except BaseException as exc:
            enq_result["error"] = exc
        finally:
            connections.close_all()

    enq_result: dict[str, Any] = {}
    worker = threading.Thread(target=_deliver)
    enqueuer = threading.Thread(target=_enqueue_extra)
    try:
        worker.start()
        assert in_finish.wait(timeout=30), "delivery never reached finish"
        enqueuer.start()
        # The enqueuer must block on the job row lock held by the
        # finishing delivery — it cannot observe a half-finished state.
        time.sleep(1.0)
        assert enqueuer.is_alive()
        assert "job" not in enq_result
        release_finish.set()
        worker.join(timeout=30)
        enqueuer.join(timeout=30)
    finally:
        release_finish.set()
        worker.join(timeout=30)
        enqueuer.join(timeout=30)

    assert not errors
    assert "error" not in enq_result
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
    # The extra item never landed on the finished job.
    assert not JobItem.objects.filter(job=job, key="extra").exists()
    # It was re-homed onto a fresh active job instead of being orphaned.
    new_job = cast(Job, enq_result["job"])
    assert new_job.pk != job.pk
    assert JobItem.objects.filter(job=new_job, key="extra").exists()


@pytest.mark.django_db
def test_run_job_cancel_during_last_item_still_cancels(
    course: Course, instructor: User, kind: str
) -> None:
    """A cancel committed by the last item's handler is observed by the
    post-loop status refresh — the job ends CANCELLED, not SUCCEEDED."""
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    JobItem.objects.filter(job=job, key="main").delete()
    JobItem.objects.create(job=job, key="u0", position=0)
    JobItem.objects.create(job=job, key="u1", position=1)

    def _cancel_on_last(item: JobItem, _job: Job) -> None:
        if item.key == "u1":
            services.request_cancel(Job.objects.get(pk=job.pk))

    registry.register_job_kind("test.cancel-last", _cancel_on_last)
    try:
        Job.objects.filter(pk=job.pk).update(kind="test.cancel-last")
        assert _run_job_body(job.pk) is True
    finally:
        registry.unregister_job_kind("test.cancel-last")
    job.refresh_from_db()
    assert job.status == Job.Status.CANCELLED
    statuses = dict(JobItem.objects.filter(job=job).values_list("key", "status"))
    assert statuses == {"u0": JobItem.Status.SUCCEEDED, "u1": JobItem.Status.SUCCEEDED}


@pytest.mark.django_db
def test_run_job_cancel_before_finish_lock_wins(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancel landing between the post-loop refresh and the finish
    block's row read must be caught by the in-block recheck.

    ``Job.objects.select_for_update`` is taken twice per delivery — once
    at dispatch (PENDING→RUNNING) and once inside the finish block.
    Injecting the cancel on the second acquisition lands it in exactly
    the window the lock was added for: the job must end CANCELLED. The
    injected ``request_cancel`` runs on the same connection inside the
    finish transaction, so this pins the recheck branch; the committed
    cross-connection ordering is covered by the threaded test below.
    """
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    JobItem.objects.filter(job=job, key="main").delete()
    JobItem.objects.create(job=job, key="u0", position=0)

    real_select_for_update = Job.objects.select_for_update
    calls = 0

    def _cancel_on_finish_lock(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            services.request_cancel(Job.objects.get(pk=job.pk))
        return real_select_for_update(*args, **kwargs)

    monkeypatch.setattr(Job.objects, "select_for_update", _cancel_on_finish_lock)
    assert _run_job_body(job.pk) is True
    job.refresh_from_db()
    assert job.status == Job.Status.CANCELLED


@pytest.mark.django_db(transaction=True)
def test_run_job_cancel_during_finish_commit_loses_race(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancel that arrives while the finish block holds the job row
    lock blocks until commit, then finds the job terminal: it must
    surface ConflictError and leave the job SUCCEEDED — the two
    outcomes are serialized, never interleaved."""
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: None)
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    JobItem.objects.filter(job=job, key="main").delete()
    JobItem.objects.create(job=job, key="u0", position=0)

    in_finish = threading.Event()
    release_finish = threading.Event()
    real_finish = job_tasks._finish

    def _pausing_finish(j: Job, status: str) -> None:
        in_finish.set()
        release_finish.wait(timeout=30)
        real_finish(j, status)

    monkeypatch.setattr(job_tasks, "_finish", _pausing_finish)

    errors: list[BaseException] = []
    cancel_result: dict[str, Any] = {}

    def _deliver() -> None:
        try:
            _run_job_body(job.pk)
        except BaseException as exc:
            errors.append(exc)
        finally:
            connections.close_all()

    def _cancel() -> None:
        try:
            services.request_cancel(Job.objects.get(pk=job.pk))
        except BaseException as exc:
            cancel_result["error"] = exc
        else:
            cancel_result["cancelled"] = True
        finally:
            connections.close_all()

    worker = threading.Thread(target=_deliver)
    canceller = threading.Thread(target=_cancel)
    try:
        worker.start()
        assert in_finish.wait(timeout=30), "delivery never reached finish"
        canceller.start()
        # The cancel's UPDATE must block on the job row lock held by the
        # finishing delivery — it cannot slip in mid-commit.
        time.sleep(1.0)
        assert canceller.is_alive()
        release_finish.set()
        worker.join(timeout=30)
        canceller.join(timeout=30)
    finally:
        release_finish.set()
        worker.join(timeout=30)
        canceller.join(timeout=30)

    assert not errors
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
    # The blocked cancel re-evaluated its WHERE after commit, found no
    # active row, and raised ConflictError rather than reporting success.
    assert isinstance(cancel_result.get("error"), ConflictError)
    assert "cancelled" not in cancel_result


@pytest.mark.django_db
def test_run_job_cancelled_before_start_does_nothing(
    course: Course, instructor: User, kind: str
) -> None:
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    Job.objects.filter(pk=job.pk).update(status=Job.Status.CANCELLED)
    _run_job_body(job.pk)
    job.refresh_from_db()
    assert job.status == Job.Status.CANCELLED
    assert job.started_at is None


# --- dispatch sweep -----------------------------------------------------------


@pytest.mark.django_db
def test_sweep_republishes_stale_pending(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    Job.objects.filter(pk=job.pk).update(created_at=timezone.now() - timedelta(seconds=120))
    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 1
    assert published == [job.pk]
    job.refresh_from_db()
    assert job.recovery_published_at is not None


@pytest.mark.django_db
def test_sweep_throttles_successful_republication(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful recovery publish starts a per-job cooldown so a
    queued-but-not-yet-executed trigger is not duplicated every sweep."""
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    Job.objects.filter(pk=job.pk).update(created_at=timezone.now() - timedelta(seconds=120))
    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))

    assert sweep_dispatch() == 1
    assert sweep_dispatch() == 0
    assert published == [job.pk]

    Job.objects.filter(pk=job.pk).update(
        recovery_published_at=timezone.now() - timedelta(minutes=20)
    )
    assert sweep_dispatch() == 1
    assert published == [job.pk, job.pk]


@pytest.mark.django_db
def test_sweep_failed_republication_is_not_throttled(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A publication exception cannot create broker backlog, so it does
    not start the cooldown and the next sweep retries promptly."""
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    Job.objects.filter(pk=job.pk).update(created_at=timezone.now() - timedelta(seconds=120))

    def _boom(job_id: int) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", _boom)
    assert sweep_dispatch() == 0
    job.refresh_from_db()
    assert job.recovery_published_at is None

    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 1
    assert published == [job.pk]


@pytest.mark.django_db
def test_sweep_skips_fresh_and_running(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    services.create_job(course=course, kind=kind, actor=instructor)
    old = Job.objects.create(
        course=course,
        kind=kind,
        dedup_key="other:1",
        status=Job.Status.RUNNING,
    )
    Job.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(seconds=120))
    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 0
    assert published == []


@pytest.mark.django_db
def test_create_job_rollback_publishes_nothing(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rolled-back creation must leave no row and publish no message."""
    from django.db import transaction

    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    with pytest.raises(RuntimeError), transaction.atomic():
        services.create_job(course=course, kind=kind, actor=instructor)
        raise RuntimeError("rollback")
    assert Job.objects.count() == 0
    assert published == []


@pytest.mark.django_db
def test_sweep_republishes_stalled_running_job(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A running job with no item activity past the lease is republished
    (worker-loss backstop); a fresh in-flight claim is not."""
    stalled = Job.objects.create(
        course=course, kind=kind, dedup_key="stall:1", status=Job.Status.RUNNING
    )
    stalled_item = JobItem.objects.create(job=stalled, key="u0", position=0)
    old = timezone.now() - timedelta(minutes=20)
    JobItem.objects.filter(pk=stalled_item.pk).update(
        status=JobItem.Status.RUNNING, claimed_at=old, updated_at=old
    )

    active = Job.objects.create(
        course=course, kind=kind, dedup_key="active:1", status=Job.Status.RUNNING
    )
    active_item = JobItem.objects.create(job=active, key="u0", position=0)
    JobItem.objects.filter(pk=active_item.pk).update(
        status=JobItem.Status.RUNNING, claimed_at=timezone.now()
    )

    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 1
    assert published == [stalled.pk]


@pytest.mark.django_db
def test_sweep_stale_running_claim_is_not_masked_by_fresh_sibling(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Concurrent duplicate deliveries can hold disjoint items. A fresh
    sibling heartbeat must not hide another running item whose worker died."""
    job = Job.objects.create(
        course=course, kind=kind, dedup_key="partial-stall:1", status=Job.Status.RUNNING
    )
    stale_item = JobItem.objects.create(job=job, key="stale", position=0)
    fresh_item = JobItem.objects.create(job=job, key="fresh", position=1)
    old = timezone.now() - timedelta(minutes=20)
    JobItem.objects.filter(pk=stale_item.pk).update(
        status=JobItem.Status.RUNNING, claimed_at=old, updated_at=old
    )
    JobItem.objects.filter(pk=fresh_item.pk).update(
        status=JobItem.Status.RUNNING, claimed_at=timezone.now(), updated_at=timezone.now()
    )

    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 1
    assert published == [job.pk]


@pytest.mark.django_db
def test_sweep_stale_running_claim_is_not_masked_by_fresh_pending_items(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only a RUNNING item heartbeat proves live execution. A fresh
    pending row must not hide an abandoned claim from the sweeper."""
    job = Job.objects.create(
        course=course, kind=kind, dedup_key="masked-stall:1", status=Job.Status.RUNNING
    )
    running = JobItem.objects.create(job=job, key="running", position=0)
    JobItem.objects.create(job=job, key="pending", position=1)
    old = timezone.now() - timedelta(minutes=20)
    JobItem.objects.filter(pk=running.pk).update(
        status=JobItem.Status.RUNNING, claimed_at=old, updated_at=old
    )

    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 1
    assert published == [job.pk]


@pytest.mark.django_db
def test_sweep_no_open_claim_ignores_fresh_pending_item_activity(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no running item, a freshly appended PENDING row is queued
    work, not evidence of a live worker. It must not indefinitely mask
    worker loss before the item was ever claimed."""
    old = timezone.now() - timedelta(minutes=20)
    job = Job.objects.create(
        course=course,
        kind=kind,
        dedup_key="pending-mask:1",
        status=Job.Status.RUNNING,
        started_at=old,
    )
    Job.objects.filter(pk=job.pk).update(created_at=old)
    JobItem.objects.create(job=job, key="never-claimed", position=0)

    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 1
    assert published == [job.pk]


@pytest.mark.django_db
def test_sweep_republishes_interrupted_finalization(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker crash after the final item but before job finalization is
    recoverable once broker messages are acknowledged on receipt."""
    old = timezone.now() - timedelta(minutes=20)
    finalized = Job.objects.create(
        course=course,
        kind=kind,
        dedup_key="finalized-crash:1",
        status=Job.Status.RUNNING,
        started_at=old,
    )
    item = JobItem.objects.create(job=finalized, key="done", position=0)
    JobItem.objects.filter(pk=item.pk).update(
        status=JobItem.Status.SUCCEEDED, updated_at=old, claimed_at=None
    )
    Job.objects.filter(pk=finalized.pk).update(created_at=old)

    fresh = Job.objects.create(
        course=course,
        kind=kind,
        dedup_key="finalizing-live:1",
        status=Job.Status.RUNNING,
        started_at=timezone.now(),
    )
    fresh_item = JobItem.objects.create(job=fresh, key="done", position=0)
    JobItem.objects.filter(pk=fresh_item.pk).update(status=JobItem.Status.SUCCEEDED)

    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 1
    assert published == [finalized.pk]


@pytest.mark.django_db
def test_sweep_republishes_zero_item_interrupted_job(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A zero-item job acknowledged then lost before completion is not
    stranded merely because it has no item rows to measure."""
    old = timezone.now() - timedelta(minutes=20)
    job = Job.objects.create(
        course=course,
        kind=kind,
        dedup_key="zero-item-crash:1",
        status=Job.Status.RUNNING,
        started_at=old,
    )
    Job.objects.filter(pk=job.pk).update(created_at=old)

    published: list[int] = []
    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", lambda job_id: published.append(job_id))
    assert sweep_dispatch() == 1
    assert published == [job.pk]


@pytest.mark.django_db
def test_dispatch_failure_leaves_pending_for_sweep(
    course: Course, instructor: User, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(job_id: int) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr("apps.jobs.tasks.run_job.delay", _boom)
    job, _ = services.create_job(course=course, kind=kind, actor=instructor)
    assert job.dispatch_pending is True


def test_long_job_trigger_queues_are_isolated_from_late_acked_work() -> None:
    """ADR 0148 deployment guard: ordinary late-acked tasks must not share
    a queue/worker pool with potentially multi-hour acknowledged triggers."""
    routes = settings.CELERY_TASK_ROUTES
    assert routes["jobs.run_job"]["queue"] == "sync"
    assert routes["jobs.run_job_heavy"]["queue"] == "heavy"
    assert routes["jobs.run_job_runner"]["queue"] == "runner"
    assert routes["jobs.sweep_dispatch"]["queue"] == "celery"
    assert routes["accounts.*"]["queue"] == "celery"
    assert routes["lms.extract_page_texts"]["queue"] == "extract"
    resolved = {
        name: celery_app.amqp.router.route({}, name)["queue"].name
        for name in (
            "jobs.run_job",
            "jobs.run_job_heavy",
            "jobs.run_job_runner",
            "jobs.sweep_dispatch",
            "lms.extract_page_texts",
        )
    }
    assert resolved == {
        "jobs.run_job": "sync",
        "jobs.run_job_heavy": "heavy",
        "jobs.run_job_runner": "runner",
        "jobs.sweep_dispatch": "celery",
        "lms.extract_page_texts": "extract",
    }
    assert {queue.name for queue in settings.CELERY_TASK_QUEUES} >= {
        "celery",
        "sync",
        "heavy",
        "extract",
        "runner",
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("queue", ["sync", "heavy", "runner"])
def test_dispatch_publishes_id_only_task_messages(
    course: Course, instructor: User, monkeypatch: pytest.MonkeyPatch, queue: str
) -> None:
    """Published Celery messages carry only the job record id.

    TESTING.md's broker contract: task messages contain record IDs,
    never files, credentials, or domain payloads. ``delay`` is the
    publish seam — ``dispatch_job`` must call it with exactly the job
    id and nothing else, on every routed queue.
    """
    kind = f"test.queue.{queue}"
    registry.register_job_kind(kind, _ok_handler, queue=queue)
    published: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
    tasks = {
        "sync": job_tasks.run_job,
        "heavy": job_tasks.run_job_heavy,
        "runner": job_tasks.run_job_runner,
    }
    try:
        for task in tasks.values():
            monkeypatch.setattr(
                task,
                "delay",
                lambda *a, _t=task, **k: published.append((_t.name, a, k)),
            )
        job, created = services.create_job(course=course, kind=kind, actor=instructor)
    finally:
        registry.unregister_job_kind(kind)

    assert created
    assert len(published) == 1
    name, args, kwargs = published[0]
    assert (
        name
        == {
            "sync": "jobs.run_job",
            "heavy": "jobs.run_job_heavy",
            "runner": "jobs.run_job_runner",
        }[queue]
    )
    assert args == (job.pk,)
    assert kwargs == {}


# --- API ---------------------------------------------------------------------


@pytest.mark.django_db
def test_job_api_create_list_detail_cancel(
    csrf_client: Client, course: Course, instructor: User, kind: str
) -> None:
    _login(csrf_client, "instructor@example.com")
    url = f"/api/v1/courses/{course.pk}/jobs/"
    response = _send(csrf_client, "POST", url, {"kind": kind})
    assert response.status_code == 201
    body = _json(response)
    assert body["status"] == "pending"
    assert body["kind"] == kind

    # Duplicate create returns the active job (200), not a second row.
    response = _send(csrf_client, "POST", url, {"kind": kind})
    assert response.status_code == 200
    assert _json(response)["id"] == body["id"]

    listing = _json(csrf_client.get(url))
    assert len(listing["results"]) == 1

    detail = _json(csrf_client.get(f"{url}{body['id']}/"))
    # create_job expands kinds without a resolver into one default item.
    assert [i["key"] for i in detail["items"]] == ["main"]

    cancel = _send(csrf_client, "POST", f"{url}{body['id']}/cancel/")
    assert cancel.status_code == 200
    assert _json(cancel)["status"] == "cancelled"

    # Terminal job cannot be cancelled again.
    assert _send(csrf_client, "POST", f"{url}{body['id']}/cancel/").status_code == 409


@pytest.mark.django_db
def test_job_api_authorization(
    csrf_client: Client, course: Course, instructor: User, ta: User, outsider: User, kind: str
) -> None:
    CourseMember.objects.create(course=course, user=ta, role=CourseMember.Role.TA)
    url = f"/api/v1/courses/{course.pk}/jobs/"

    _login(csrf_client, "ta@example.com")
    assert _send(csrf_client, "POST", url, {"kind": kind}).status_code == 403
    assert csrf_client.get(url).status_code == 200  # members can read

    _login(csrf_client, "outsider@example.com")
    assert csrf_client.get(url).status_code == 404
    assert _send(csrf_client, "POST", url, {"kind": kind}).status_code == 404


@pytest.mark.django_db
def test_job_api_rejects_unknown_kind(
    csrf_client: Client, course: Course, instructor: User
) -> None:
    _login(csrf_client, "instructor@example.com")
    response = _send(
        csrf_client,
        "POST",
        f"/api/v1/courses/{course.pk}/jobs/",
        {"kind": "bogus"},
    )
    assert response.status_code == 400
    assert "kind" in _json(response)["field_errors"]
