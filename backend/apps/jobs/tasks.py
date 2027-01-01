"""Celery tasks for application jobs (P02-02, ADR 0017/0148).

``run_job`` executes a persisted Job: it acknowledges dispatch, guards
against duplicate/terminal delivery, then processes JobItems in position
order — checking cancellation between units and recording sanitized
per-item outcomes. Most kinds execute one item at a time; kinds that
explicitly opt in may overlap independent items under the bounded pool
recorded in ADR 0149. Broker messages are triggers acknowledged when Celery
constructs their consumer request, before ETA or pool queuing;
PostgreSQL Job/JobItem rows, claim leases, and the sweeper own recovery
so a multi-item job's duration cannot hit the broker's whole-delivery
acknowledgement timeout. Delivery remains at-least-once at the
application level; all state transitions are guarded DB writes so
redelivery is safe.

``sweep_dispatch`` is the beat-driven recovery for missed publication,
stalled in-flight work, and interrupted job finalization.
"""

import logging
import threading
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import timedelta
from typing import Any

from celery import shared_task
from django.db import connections, transaction
from django.db.models import Max
from django.utils import timezone

from apps.courses.models import CourseMember
from apps.jobs.celery_requests import AcknowledgeOnReceiptRequest
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import (
    DEFAULT_MEMBER_ROLES,
    get_abandoned_hook,
    get_handler,
    get_item_parallelism,
    get_member_roles,
    queue_for_kind,
)
from apps.jobs.services import sanitize_error

logger = logging.getLogger(__name__)

# Jobs younger than this are assumed to be mid-publish/queued; the
# sweeper only republishes older pending dispatches.
DISPATCH_GRACE = timedelta(seconds=60)

# A RUNNING item whose claim is older than this is presumed abandoned
# (worker loss) and may be reclaimed by a redelivered task. While a
# handler runs, a heartbeat thread renews the claim every
# CLAIM_RENEW_INTERVAL, so the lease bounds dead-worker detection — not
# handler duration. Kept short (ADR 0054) so a restarted worker's
# orphaned claims are reclaimed within minutes rather than a
# quarter-hour; handlers are idempotent, so a premature reclaim risks
# duplicate work, never double-counted outcomes.
ITEM_CLAIM_LEASE = timedelta(minutes=4)
CLAIM_RENEW_INTERVAL = ITEM_CLAIM_LEASE / 3

# Successful sweeper republications are throttled. The broker/consumer
# cannot tell the sweeper whether an earlier trigger is still queued, so
# without a cooldown a long outage or a busy worker could accumulate one
# duplicate trigger per sweep interval. The claim lease is already the
# system's worker-loss detection bound, making it the appropriate minimum
# recovery cadence; failed publishes are not stamped and are retried on
# the next sweep because they cannot create broker backlog.
RECOVERY_REPUBLISH_INTERVAL = ITEM_CLAIM_LEASE


def _renew_claim(item_id: int, interval: timedelta, stop: threading.Event) -> None:
    try:
        while not stop.wait(interval.total_seconds()):
            JobItem.objects.filter(pk=item_id, status=JobItem.Status.RUNNING).update(
                claimed_at=timezone.now(), updated_at=timezone.now()
            )
    finally:
        connections.close_all()


class _ClaimHeartbeat:
    """Daemon thread renewing an item's claim lease during handler execution.

    If the worker process dies, the thread dies with it and the claim
    goes stale after ITEM_CLAIM_LEASE — preserving worker-loss recovery
    without bounding how long a legitimate handler may run.
    """

    def __init__(self, item_id: int, interval: timedelta | None = None) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=_renew_claim,
            args=(item_id, interval or CLAIM_RENEW_INTERVAL, self._stop),
            daemon=True,
        )

    def __enter__(self) -> "_ClaimHeartbeat":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


TERMINAL_ITEM_STATUSES = (
    JobItem.Status.SUCCEEDED,
    JobItem.Status.FAILED,
    JobItem.Status.SKIPPED,
)


def _claim_item(item: JobItem) -> bool:
    """Claim an item for execution under a row lock.

    Returns True when this worker may run the handler: pending items and
    stale-running items (worker loss) are claimed; fresh-running items
    belong to another live worker and are skipped, as are terminal items.
    """
    with transaction.atomic():
        locked = JobItem.objects.select_for_update().get(pk=item.pk)
        if locked.status in TERMINAL_ITEM_STATUSES:
            return False
        now = timezone.now()
        if (
            locked.status == JobItem.Status.RUNNING
            and locked.claimed_at is not None
            and now - locked.claimed_at < ITEM_CLAIM_LEASE
        ):
            return False
        locked.status = JobItem.Status.RUNNING
        locked.attempts += 1
        locked.claimed_at = now
        locked.save(update_fields=["status", "attempts", "claimed_at", "updated_at"])
    return True


class JobAborted(Exception):
    """Raised by a handler when the job was cancelled mid-unit; the item
    is marked skipped rather than failed."""


def _still_authorized(job: Job) -> bool:
    """Recheck that the requester retains access for the job's scope.

    Course-scoped jobs require membership in one of the kind's
    registered roles (instructor by default; kinds like answer grouping
    also admit TAs per contract §6); connection-scoped jobs require
    ownership of the LMS connection. System-created jobs
    (``requested_by`` unset) are exempt.
    """
    if job.requested_by_id is None:
        return True
    if job.course_id is not None:
        return CourseMember.objects.filter(
            course_id=job.course_id,
            user_id=job.requested_by_id,
            role__in=get_member_roles(job.kind) or DEFAULT_MEMBER_ROLES,
        ).exists()
    if job.lms_connection_id is not None:
        from apps.lms.models import LmsConnection

        return LmsConnection.objects.filter(
            pk=job.lms_connection_id, owner_id=job.requested_by_id
        ).exists()
    return False


def _revoke(job: Job) -> None:
    Job.objects.filter(pk=job.pk, status=Job.Status.RUNNING).update(
        status=Job.Status.FAILED,
        error="Requester is no longer authorized for this course.",
        finished_at=timezone.now(),
    )
    _skip_remaining(job, reason="revoked")
    job.refresh_from_db()


def _finish(job: Job, status: str) -> None:
    Job.objects.filter(pk=job.pk, status=Job.Status.RUNNING).update(
        status=status, finished_at=timezone.now()
    )
    job.refresh_from_db()


def _skip_remaining(job: Job, *, reason: str) -> None:
    """Mark pending items skipped and notify the kind's abandonment hook.

    Domain records behind skipped items (e.g. export outcomes) must
    reach a terminal state — otherwise a later job's item resolver
    could resurrect work the instructor never re-authorized.
    """
    keys = list(
        JobItem.objects.filter(job=job, status=JobItem.Status.PENDING).values_list("key", flat=True)
    )
    JobItem.objects.filter(job=job, status=JobItem.Status.PENDING).update(
        status=JobItem.Status.SKIPPED, updated_at=timezone.now()
    )
    if keys:
        hook = get_abandoned_hook(job.kind)
        if hook is not None:
            try:
                hook(job, keys, reason)
            except Exception:
                logger.exception("Abandoned-items hook failed for job %s (%s)", job.pk, job.kind)


def _execute_claimed_item(
    item_id: int,
    job: Job,
    handler: Any,
    *,
    close_connection: bool = False,
) -> None:
    """Run one previously claimed item and persist its terminal state.

    Worker-thread executions close their own Django connection afterward;
    sequential executions keep the delivery thread's connection untouched.
    """
    locked = JobItem.objects.get(pk=item_id)
    try:
        try:
            with _ClaimHeartbeat(locked.pk):
                handler(locked, job)
        except JobAborted:
            JobItem.objects.filter(pk=locked.pk).update(
                status=JobItem.Status.SKIPPED,
                claimed_at=None,
                updated_at=timezone.now(),
            )
        except Exception as exc:  # per-item failure is data, not crash
            JobItem.objects.filter(pk=locked.pk).update(
                status=JobItem.Status.FAILED,
                error=sanitize_error(exc),
                claimed_at=None,
                updated_at=timezone.now(),
            )
        else:
            JobItem.objects.filter(pk=locked.pk).update(
                status=JobItem.Status.SUCCEEDED,
                claimed_at=None,
                updated_at=timezone.now(),
            )
    finally:
        if close_connection:
            connections.close_all()


def _update_progress(job: Job) -> None:
    """Advance the user-visible completed counter without regressing it.

    Parallel/redelivered executions can finish items in either order. The
    conditional update keeps the persisted counter monotonic even when an
    older, smaller count is computed before another item becomes terminal.
    """
    completed = JobItem.objects.filter(job=job, status__in=TERMINAL_ITEM_STATUSES).count()
    Job.objects.filter(pk=job.pk, completed_items__lt=completed).update(completed_items=completed)


def _scheduling_allowed(job: Job) -> bool:
    """Refresh cancellation/authorization before starting another unit."""
    job.refresh_from_db(fields=["status"])
    if job.status == Job.Status.CANCELLED:
        _skip_remaining(job, reason="cancelled")
        return False
    if not _still_authorized(job):
        _revoke(job)
        return False
    return True


def _run_items_parallel(
    items: list[JobItem],
    job: Job,
    handler: Any,
    parallelism: int,
) -> None:
    """Execute independent items with a bounded in-delivery thread pool.

    Claims still use the same PostgreSQL row leases as sequential execution,
    and each item keeps its own heartbeat. The pool only changes how many
    independent units of this delivery are in flight; cancellation and
    authorization are rechecked before each additional unit is started.
    """
    pending = iter(items)
    active: dict[Future[None], int] = {}
    exhausted = False
    stopped = False
    with ThreadPoolExecutor(
        max_workers=parallelism,
        thread_name_prefix=f"job-{job.pk}-item",
    ) as pool:
        while active or (not exhausted and not stopped):
            while not exhausted and not stopped and len(active) < parallelism:
                try:
                    item = next(pending)
                except StopIteration:
                    exhausted = True
                    break
                if not _scheduling_allowed(job):
                    stopped = True
                    break
                if not _claim_item(item):
                    # Terminal, or claimed by another live worker — skip.
                    continue
                future = pool.submit(
                    _execute_claimed_item,
                    item.pk,
                    job,
                    handler,
                    close_connection=True,
                )
                active[future] = item.pk
            if not active:
                continue
            done, _pending_futures = wait(active.keys(), return_when=FIRST_COMPLETED)
            for future in done:
                active.pop(future)
                future.result()
                _update_progress(job)


def _run_job_body(job_id: int) -> bool:
    """Execute one job delivery. Returns True when no further delivery is
    needed; False when items remain non-terminal (claimed by another
    worker or awaiting lease expiry) so the caller can reschedule."""
    with transaction.atomic():
        try:
            job = Job.objects.select_for_update().get(pk=job_id)
        except Job.DoesNotExist:
            return True
        if job.status == Job.Status.CANCELLED:
            # Cancelled before this delivery ran (request_cancel lands
            # while the job is still pending): pending items must still
            # be skipped terminally or domain records behind them are
            # resurrected by a later job's resolver.
            _skip_remaining(job, reason="cancelled")
            return True
        if job.status in Job.TERMINAL_STATUSES:
            return True
        job.dispatch_pending = False
        if job.status == Job.Status.PENDING:
            job.status = Job.Status.RUNNING
            job.started_at = timezone.now()
            job.save(update_fields=["status", "started_at", "dispatch_pending"])
        else:
            job.save(update_fields=["dispatch_pending"])

    handler = get_handler(job.kind)
    if handler is None:
        job.error = f"Unknown job kind '{job.kind}'."
        _finish(job, Job.Status.FAILED)
        return True

    items = list(JobItem.objects.filter(job=job).order_by("position", "id"))
    parallelism = get_item_parallelism(job.kind)
    if parallelism > 1:
        _run_items_parallel(items, job, handler, parallelism)
    else:
        for item in items:
            if not _scheduling_allowed(job):
                return True
            if not _claim_item(item):
                # Terminal, or claimed by another live worker — skip.
                continue
            _execute_claimed_item(item.pk, job, handler)
            _update_progress(job)

    job.refresh_from_db(fields=["status"])
    if job.status == Job.Status.CANCELLED:
        _skip_remaining(job, reason="cancelled")
        return True
    # The unfinished check and the finish must be atomic under the job
    # row lock: item-adding paths (e.g. grouping enqueue_analysis) take
    # the same lock, so a concurrently enqueued PENDING item is either
    # observed here — deferring finish via a rescheduled delivery — or
    # forces the enqueuer onto a fresh job. Without the lock a pending
    # item could commit between the check and _finish, leaving it
    # orphaned on a succeeded job forever.
    with transaction.atomic():
        locked_job = Job.objects.select_for_update().get(pk=job.pk)
        if locked_job.status == Job.Status.CANCELLED:
            _skip_remaining(locked_job, reason="cancelled")
            return True
        # Do not finish while items are still claimed by another live
        # worker; report unfinished work so the caller reschedules.
        # Once the claim lease expires, a later delivery reclaims the
        # item and completes.
        if (
            JobItem.objects.filter(job=locked_job)
            .exclude(status__in=TERMINAL_ITEM_STATUSES)
            .exists()
        ):
            return False
        # Final status derives from persisted item states, not this
        # delivery's local view: a redelivery skips items another
        # delivery already failed, and must still finish the job as
        # failed.
        failed_items = JobItem.objects.filter(job=locked_job, status=JobItem.Status.FAILED).count()
        # Item terminal states and the progress counter are updated after
        # each item, but a worker can die between those writes. Finalization
        # is recovery-critical under ADR 0148, so recompute the authoritative
        # count under the job lock before committing the terminal job state.
        completed_items = JobItem.objects.filter(
            job=locked_job, status__in=TERMINAL_ITEM_STATUSES
        ).count()
        Job.objects.filter(pk=locked_job.pk, status=Job.Status.RUNNING).update(
            completed_items=completed_items
        )
        if failed_items:
            Job.objects.filter(pk=locked_job.pk, status=Job.Status.RUNNING).update(
                error=f"{failed_items} job item(s) failed."
            )
        _finish(locked_job, Job.Status.FAILED if failed_items else Job.Status.SUCCEEDED)
    return True


# How long run_job waits before rescheduling when items are still claimed
# elsewhere. Bounded retries are unnecessary: claims expire after
# ITEM_CLAIM_LEASE, after which a delivery reclaims and finishes the job.
# The retry countdown produces an ETA message, but job wrappers' custom
# request type acknowledges even ETA messages on consumer receipt (ADR 0148),
# so this scheduling convenience cannot recreate a broker ack timeout.
INFLIGHT_RETRY_COUNTDOWN = 60


def dispatch_job(job_id: int, queue: str = "sync") -> None:
    """Publish one job delivery to the queue its kind routes to.

    ``heavy`` kinds (CPU-bound PDF/OCR work, ADR 0017/0019) go to the
    job-only heavy queue via ``run_job_heavy``; ``runner`` kinds (M5
    code-project execution, ADR 0039) go to the dedicated runner queue
    via ``run_job_runner``; everything else uses ``run_job`` on the
    job-only sync queue.
    """
    if queue == "heavy":
        run_job_heavy.delay(job_id)
    elif queue == "runner":
        run_job_runner.delay(job_id)
    else:
        run_job.delay(job_id)


@shared_task(  # type: ignore[untyped-decorator]
    name="jobs.run_job",
    bind=True,
    # PostgreSQL owns recovery (ADR 0148); acknowledge the broker trigger
    # on receipt rather than after every item in the job has finished.
    acks_late=False,
    reject_on_worker_lost=False,
    Request=AcknowledgeOnReceiptRequest,
    max_retries=None,
)
def run_job(self: Any, job_id: int) -> None:
    """Execute one persisted job. Safe under duplicate/redelivered messages."""
    if not _run_job_body(job_id):
        # Items are claimed elsewhere (or their claim awaits expiry).
        # Reschedule rather than acking-and-forgetting: if the claiming
        # worker died, its fresh claim goes stale and a later delivery
        # reclaims it; if it is alive, it finishes the job itself. The
        # countdown ETA message is itself acknowledged on consumer
        # receipt by AcknowledgeOnReceiptRequest.
        self.retry(countdown=INFLIGHT_RETRY_COUNTDOWN)


@shared_task(  # type: ignore[untyped-decorator]
    name="jobs.run_job_heavy",
    bind=True,
    # PostgreSQL owns recovery (ADR 0148); acknowledge the broker trigger
    # on receipt rather than after every item in the job has finished.
    acks_late=False,
    reject_on_worker_lost=False,
    Request=AcknowledgeOnReceiptRequest,
    max_retries=None,
)
def run_job_heavy(self: Any, job_id: int) -> None:
    """Heavy-queue variant of ``run_job`` (OCR/PDF work)."""
    if not _run_job_body(job_id):
        self.retry(countdown=INFLIGHT_RETRY_COUNTDOWN)


@shared_task(  # type: ignore[untyped-decorator]
    name="jobs.run_job_runner",
    bind=True,
    # PostgreSQL owns recovery (ADR 0148); acknowledge the broker trigger
    # on receipt rather than after every item in the job has finished.
    acks_late=False,
    reject_on_worker_lost=False,
    Request=AcknowledgeOnReceiptRequest,
    max_retries=None,
)
def run_job_runner(self: Any, job_id: int) -> None:
    """Runner-queue variant of ``run_job`` (M5 code-project execution).

    Dedicated queue/concurrency per ADR 0039 so long sandbox waits
    cannot starve routine or heavy work.
    """
    if not _run_job_body(job_id):
        self.retry(countdown=INFLIGHT_RETRY_COUNTDOWN)


@shared_task(name="jobs.sweep_dispatch")  # type: ignore[untyped-decorator]
def sweep_dispatch() -> int:
    """Republish jobs needing recovery, throttled per job.

    Three cases: (1) pending jobs whose dispatch intent outlived the
    grace period (missed publication), (2) running jobs whose claimed
    items have seen no heartbeat activity for longer than the claim
    lease — the signature of worker loss — and (3) running jobs with no
    open claim whose execution was interrupted before startup, between
    items, or during finalization.
    Republished deliveries are safe: fresh claims are skipped, stale
    claims are reclaimed, and terminal items are not re-executed.

    Successful sweeper publications update ``recovery_published_at`` so
    repeated sweeps do not accumulate duplicate triggers faster than the
    recovery cadence while an earlier trigger may still be queued.
    Publication failures are not stamped, so a broker outage is retried
    on the next sweep without creating broker backlog.
    """
    now = timezone.now()
    recovery_cutoff = now - RECOVERY_REPUBLISH_INTERVAL

    def _recently_republished(job: Job) -> bool:
        return (
            job.recovery_published_at is not None and job.recovery_published_at >= recovery_cutoff
        )

    stale: list[int] = []
    for job in Job.objects.filter(
        dispatch_pending=True,
        status=Job.Status.PENDING,
        created_at__lt=now - DISPATCH_GRACE,
    ):
        if not _recently_republished(job):
            stale.append(job.pk)

    stalled_cutoff = now - ITEM_CLAIM_LEASE
    for job in Job.objects.filter(status=Job.Status.RUNNING):
        if _recently_republished(job):
            continue
        job_items = JobItem.objects.filter(job=job)
        running_items = job_items.filter(status=JobItem.Status.RUNNING)
        if running_items.exists():
            # A fresh sibling heartbeat does not prove that every claimed
            # item is live: duplicate deliveries may process disjoint items
            # concurrently, and one abandoned claim must still be recovered.
            # Pending rows likewise do not show progress.
            if running_items.filter(updated_at__lt=stalled_cutoff).exists():
                stale.append(job.pk)
            continue
        # No item currently holds a claim. This is normally a momentary
        # state between items or during finalization; use the newest
        # worker-generated item update or job start/creation as the last
        # signs of life. Pending rows are deliberately excluded: adding
        # work to a job is not evidence that a worker is alive, and
        # otherwise continual item insertion could indefinitely mask a
        # dead worker. If all remaining evidence is older than the lease,
        # the worker either died between items, died before expanding a
        # zero-item job, or died after the final item before marking the
        # job finished. The broker message — acknowledged on receipt
        # under ADR 0148 — cannot return on its own, so republish for a
        # worker to resume/finalize.
        latest_item_activity = job_items.exclude(status=JobItem.Status.PENDING).aggregate(
            latest=Max("updated_at")
        )["latest"]
        activity = max(
            value
            for value in (latest_item_activity, job.started_at, job.created_at)
            if value is not None
        )
        if activity < stalled_cutoff:
            stale.append(job.pk)
    count = 0
    for job_id in stale:
        try:
            kind = Job.objects.filter(pk=job_id).values_list("kind", flat=True).first()
            dispatch_job(int(job_id), queue_for_kind(kind or ""))
        except Exception:
            logger.exception("Dispatch sweep failed to republish job %s", job_id)
            continue
        Job.objects.filter(pk=job_id, status__in=Job.ACTIVE_STATUSES).update(
            recovery_published_at=now
        )
        count += 1
    return count
