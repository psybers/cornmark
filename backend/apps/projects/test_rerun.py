"""Forced same-version re-execution for automated test disputes (P19-03,
ADR 0071).

A staff ``reexecute`` resolution on a test dispute re-runs the whole
attempt under the project's *current* published version through the
same runner/persist path as publish regrades — but bypasses the
``needs_regrade``/``_runs_cover_version`` coverage checks, since the
common dispute case is an attempt already covered under the current
version. There is never a manual override of automated scores.

Durability mirrors ``regrade.py``: one ``projects.test_rerun`` ``Job``
per course on the ``runner`` queue, one ``JobItem`` per re-execution
request (``testrerun:<request_id>:<event_id>``), after-commit dispatch,
the sweeper for missed publications, the claim lease for worker loss,
and per-item failure tracking. Each trigger snapshots every prior
``TestRun`` outcome for the attempt under the version about to be
re-run into the request's ``rerun`` event — ``update_or_create``
persistence overwrites those rows in place, so the event history is
the preserved record (ADR 0071).

When the run persists, the request resolves itself: ``adjusted`` when
the disputed test's score changed, ``upheld`` when identical — always
with the resolution note captured at trigger time. Non-disputed tests
may change too (nondeterministic programs); those incidental changes
are audited by the same ``results_revision`` bump as any regrade.
Requests whose target vanished from the published version are left
pending for staff to deny as moot.
"""

import logging
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import User
from apps.courses.models import CourseMember
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import sanitize_error
from apps.projects import envbuild, submissions
from apps.projects import export as project_export
from apps.projects import results as project_results
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectRegradeRequest,
    ProjectRegradeRequestEvent,
    ProjectVersion,
    TestRun,
)
from apps.runner.client import RunnerClient, RunnerError, RunnerUnavailable
from config.exceptions import ConflictError

logger = logging.getLogger(__name__)

KIND_TEST_RERUN = "projects.test_rerun"

_ITEM_KEY_PREFIX = "testrerun:"
_TERMINAL_ITEM_STATUSES = (
    JobItem.Status.SUCCEEDED,
    JobItem.Status.FAILED,
    JobItem.Status.SKIPPED,
)


def _item_key(request: ProjectRegradeRequest, event: ProjectRegradeRequestEvent) -> str:
    return f"{_ITEM_KEY_PREFIX}{request.pk}:{event.pk}"


def _request_id_from_key(key: str) -> int | None:
    if not key.startswith(_ITEM_KEY_PREFIX):
        return None
    try:
        return int(key[len(_ITEM_KEY_PREFIX) :].split(":", 1)[0])
    except ValueError:
        return None


def _latest_rerun_event(request: ProjectRegradeRequest) -> ProjectRegradeRequestEvent | None:
    return request.events.filter(kind=ProjectRegradeRequestEvent.Kind.RERUN).order_by("-id").first()


def _rerun_in_progress(request: ProjectRegradeRequest) -> bool:
    """Whether a triggered re-run has not yet reached a terminal item.

    ``rerun_item`` is null while a trigger waits on the env build — that
    still counts as in progress so a second trigger cannot stack events.
    """
    if request.status != ProjectRegradeRequest.Status.PENDING:
        return False
    if _latest_rerun_event(request) is None:
        return False
    item = request.rerun_item
    return item is None or item.status not in _TERMINAL_ITEM_STATUSES


def _prior_run_snapshot(attempt: CodeAttempt, version: ProjectVersion) -> list[dict[str, Any]]:
    """Compact outcome record for every ``TestRun`` about to be overwritten."""
    return [
        {
            "test_ref": run.test_ref,
            "name": run.name,
            "status": run.status,
            "score": str(run.score),
            "points": str(run.points) if run.points is not None else None,
        }
        for run in TestRun.objects.filter(attempt=attempt, project_version=version).order_by(
            "test_ref", "id"
        )
    ]


def _ensure_rerun_item(
    *,
    request: ProjectRegradeRequest,
    event: ProjectRegradeRequestEvent,
    actor: User | None,
) -> None:
    """Attach this request's re-run item to the course's active job.

    Mirrors ``regrade._enqueue``/``_ensure_regrade_items``: one active
    ``projects.test_rerun`` job per course; the job row lock keeps the
    worker's finish-check from completing the job between item lookup
    and insert. Must run inside a transaction — the item and the
    request's ``rerun_item`` pointer commit atomically with the
    trigger event.
    """
    from apps.jobs.services import create_job

    project = request.project
    for _attempt in range(2):
        with transaction.atomic():
            job, _created = create_job(kind=KIND_TEST_RERUN, actor=actor, course=project.course)
            locked_job = Job.objects.select_for_update().get(pk=job.pk)
            if locked_job.status not in Job.ACTIVE_STATUSES:
                continue  # terminal job: loop so create_job makes a fresh one
            key = _item_key(request, event)
            item = JobItem.objects.filter(job=locked_job, key=key).first()
            if item is None:
                max_pos = (
                    JobItem.objects.filter(job=locked_job)
                    .order_by("-position")
                    .values_list("position", flat=True)
                    .first()
                )
                item = JobItem.objects.create(job=locked_job, key=key, position=(max_pos or 0) + 1)
                Job.objects.filter(pk=locked_job.pk).update(total_items=F("total_items") + 1)
            request.rerun_item = item
            request.save(update_fields=["rerun_item"])
            return


def request_test_rerun(*, request: ProjectRegradeRequest, actor: User, note: str) -> None:
    """Trigger forced re-execution for a pending test dispute.

    Called from ``resolve_project_regrade_request`` inside its atomic
    block with the request row locked. Records a ``rerun`` event —
    note, actor, and the prior-outcome snapshot — and enqueues the
    durable re-run item unless the active version's env image is still
    building (ADR 0044: ``envbuild`` funnels pending triggers once the
    image lands). The request stays ``pending``; the worker resolves
    it ``adjusted``/``upheld`` when the run persists.
    """
    if request.target_kind != ProjectRegradeRequest.TargetKind.TEST:
        raise exceptions.ValidationError(
            {"outcome": "Re-execution is only available for test disputes."}
        )
    if _rerun_in_progress(request):
        raise ConflictError("A re-run is already in progress for this request.")
    attempt = request.attempt
    project = request.project
    version = project.active_version
    if version is None:
        raise ConflictError("The project has no published version to re-run under.")
    if attempt.state != CodeAttempt.State.COMPLETED or not attempt.archive_object_key:
        raise ConflictError("There is no completed retained work to re-run.")
    if request.target_ref not in project_results._version_tests(version):
        raise ConflictError(
            "This test is no longer on the published version; deny the request as moot instead."
        )
    # The resolution note was validated/cleaned by the caller; keep it
    # on the event so the worker can record it when the run resolves.
    event = ProjectRegradeRequestEvent.objects.create(
        request=request,
        actor=actor,
        kind=ProjectRegradeRequestEvent.Kind.RERUN,
        payload={
            "note": note,
            "actor_id": actor.pk,
            "attempt_id": attempt.pk,
            "target_ref": request.target_ref,
            "version_id": version.pk,
            "version": version.version,
            "prior_runs": _prior_run_snapshot(attempt, version),
        },
    )
    if envbuild.environment_image(version) is None:
        # ADR 0044: defer item creation until the env build lands;
        # ``enqueue_pending_for_version`` picks this request up. Clear
        # ``rerun_item`` — it still points at the previous trigger's
        # terminal item, and the funnel selects on NULL. The latest
        # ``rerun`` event keeps the request "in progress" so a second
        # trigger cannot stack events while it waits.
        envbuild.ensure_env_build(version)
        if request.rerun_item_id is not None:
            request.rerun_item = None
            request.save(update_fields=["rerun_item"])
        return
    _ensure_rerun_item(request=request, event=event, actor=actor)


def enqueue_pending_for_version(version: ProjectVersion) -> int:
    """Create re-run items for triggered requests awaiting ``version``'s
    env image (called from the env-build completion funnel, ADR 0044)."""
    if envbuild.environment_image(version) is None:
        return 0
    created = 0
    for project in CodeProject.objects.filter(active_version=version).only("pk"):
        requests = (
            ProjectRegradeRequest.objects.filter(
                project=project,
                status=ProjectRegradeRequest.Status.PENDING,
                target_kind=ProjectRegradeRequest.TargetKind.TEST,
                rerun_item__isnull=True,
            )
            .filter(events__kind=ProjectRegradeRequestEvent.Kind.RERUN)
            .select_related("attempt", "project", "project__course")
            .distinct()
        )
        for request in requests:
            event = _latest_rerun_event(request)
            if event is None:
                continue
            try:
                actor_id = (event.payload or {}).get("actor_id")
                actor = User.objects.filter(pk=actor_id).first() if actor_id else None
                _ensure_rerun_item(request=request, event=event, actor=actor)
                created += 1
            except Exception:
                # One bad request must not strand the rest; the periodic
                # sweep retries whatever is still deferred.
                logger.exception("Deferred test re-run item failed for request %s", request.pk)
    return created


def sweep_pending() -> int:
    """Periodic recovery for deferred re-run triggers.

    ``enqueue_pending_for_version`` only runs inside the env-build
    completion funnel; a funnel exception or a lost delivery would
    otherwise strand requests forever (``rerun_item=NULL`` + latest
    ``rerun`` event blocks manual re-trigger). This attaches items for
    every still-deferred request whose version image now exists.
    """
    version_ids = (
        ProjectRegradeRequest.objects.filter(
            status=ProjectRegradeRequest.Status.PENDING,
            target_kind=ProjectRegradeRequest.TargetKind.TEST,
            rerun_item__isnull=True,
        )
        .filter(events__kind=ProjectRegradeRequestEvent.Kind.RERUN)
        .values_list("project__active_version", flat=True)
        .distinct()
    )
    total = 0
    for version_id in version_ids:
        if version_id is None:
            continue
        version = ProjectVersion.objects.filter(pk=version_id).first()
        if version is not None:
            total += enqueue_pending_for_version(version)
    return total


# --- Execution handler ---


def _decimal_or_none(value: Any) -> Decimal | None:
    try:
        points = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return points if points.is_finite() else None


def _resolve_after_rerun(
    request: ProjectRegradeRequest, *, version: ProjectVersion, item: JobItem
) -> None:
    """Settle a triggered request once its re-run persisted.

    ``adjusted`` when the disputed test's score differs from the
    trigger-time snapshot, ``upheld`` when identical. The note and
    actor come from the ``rerun`` event, not new input — the staff
    member's resolution decision was made at trigger time. Requests
    whose target produced no run row under the executed version stay
    pending for staff to deny as moot.
    """
    with transaction.atomic():
        locked = ProjectRegradeRequest.objects.select_for_update().get(pk=request.pk)
        if locked.status != ProjectRegradeRequest.Status.PENDING:
            return
        event = _latest_rerun_event(locked)
        if event is None:
            return
        payload = event.payload or {}
        if payload.get("version_id") != version.pk:
            # A publish landed between trigger and execution: the
            # ``prior_runs`` baseline was snapshotted under a different
            # version, so an adjusted/upheld verdict would compare
            # cross-version scores. The persisted runs are still valid
            # regrade data; leave the request pending for staff to
            # re-trigger (fresh snapshot) or deny as moot.
            return
        prior_runs = {
            str(r.get("test_ref")): r
            for r in (payload.get("prior_runs") or [])
            if isinstance(r, dict)
        }
        new_run = TestRun.objects.filter(
            attempt=locked.attempt, project_version=version, test_ref=locked.target_ref
        ).first()
        if new_run is None:
            return
        prior_score = _decimal_or_none(prior_runs.get(locked.target_ref, {}).get("score"))
        changed = prior_score != new_run.score
        outcome = (
            ProjectRegradeRequest.Status.ADJUSTED
            if changed
            else ProjectRegradeRequest.Status.UPHELD
        )
        note = str(payload.get("note") or "")
        actor_id = payload.get("actor_id")
        actor = User.objects.filter(pk=actor_id).first() if actor_id else None
        locked.status = outcome
        locked.resolution_note = note
        locked.resolved_by = actor
        locked.resolved_at = timezone.now()
        locked.save(
            update_fields=["status", "resolution_note", "resolved_by", "resolved_at", "updated_at"]
        )
        ProjectRegradeRequestEvent.objects.create(
            request=locked,
            actor=actor,
            kind=ProjectRegradeRequestEvent.Kind.RESOLVED,
            payload={
                "outcome": outcome,
                "note": note,
                "source": "rerun",
                "test_ref": locked.target_ref,
                "version": version.version,
                "prior_score": str(prior_score) if prior_score is not None else None,
                "new_score": str(new_run.score),
                "job_item_id": item.pk,
            },
        )
        from apps.notifications import services as notification_services

        notification_services.project_regrade_resolved(locked)


def run_test_rerun_item(item: JobItem, job: Job) -> None:
    """JobItem handler: re-execute one disputed attempt under the active
    version, then settle the request from the before/after score.

    Idempotent under at-least-once delivery: a resolved request or a
    stale item (``rerun_item`` pointing at a newer trigger) no-ops
    before any runner call. The whole attempt re-runs — every test in
    the version snapshot — so non-disputed outcomes may change; the
    persist path audits them via ``results_revision`` exactly like a
    publish regrade. The attempt's own state is never touched.
    """
    request_id = _request_id_from_key(item.key)
    if request_id is None:
        return
    request = (
        ProjectRegradeRequest.objects.select_related(
            "attempt", "attempt__project", "project", "project__course", "rerun_item"
        )
        .filter(pk=request_id, target_kind=ProjectRegradeRequest.TargetKind.TEST)
        .first()
    )
    if request is None or request.rerun_item_id != item.pk:
        return  # unknown key or superseded by a newer trigger
    if request.status != ProjectRegradeRequest.Status.PENDING:
        return  # already resolved (e.g. denied while the run was queued)
    attempt = request.attempt
    project = request.project
    version = project.active_version
    if version is None:
        return
    if attempt.state != CodeAttempt.State.COMPLETED or not attempt.archive_object_key:
        return
    if request.target_ref not in project_results._version_tests(version):
        return  # target superseded: staff deny as moot; nothing to run
    try:
        payload = submissions._build_run_payload(attempt, version=version)
    except envbuild.EnvironmentNotReady as exc:
        raise submissions.AttemptRunFailed("dependency_resolution", str(exc)) from exc
    except RunnerUnavailable as exc:
        envbuild.note_image_unavailable(version, exc)
        raise submissions.AttemptRunFailed("infrastructure", str(exc)) from exc
    except Exception as exc:
        raise submissions.AttemptRunFailed("infrastructure", sanitize_error(exc)) from exc

    client = RunnerClient()
    try:
        response = client.run(payload)
    except RunnerUnavailable as exc:
        envbuild.note_image_unavailable(version, exc)
        raise submissions.AttemptRunFailed("runner", sanitize_error(exc)) from exc
    except RunnerError as exc:
        raise submissions.AttemptRunFailed("runner", sanitize_error(exc)) from exc
    finally:
        client.close()

    if response.get("status") == "error":
        error = response.get("error") or {}
        message = str(error.get("message") or "runner reported an error")
        raise submissions.AttemptRunFailed("runner", message[:500])

    submissions._persist_version_runs(attempt, version, response, finish_attempt=False, force=True)
    _resolve_after_rerun(request, version=version, item=item)
    # ADR 0072: the re-run may have changed any of the attempt's test
    # scores (not just the disputed one), so flag stale accepted export
    # items whenever the persisted totals diverge from what the LMS got.
    # Net-same totals mark nothing.
    project_export.mark_reexport_if_changed(project=project, attempt=attempt)


def _no_item_keys(_course: Any, _lms_connection: Any) -> list[str]:
    """Items are attached per-trigger under the job row lock; a fresh
    job starts empty and ``_ensure_rerun_item`` fills it atomically."""
    return []


register_job_kind(
    KIND_TEST_RERUN,
    run_test_rerun_item,
    item_keys=_no_item_keys,
    queue="runner",
    member_roles=(CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA),
)


__all__ = [
    "KIND_TEST_RERUN",
    "enqueue_pending_for_version",
    "request_test_rerun",
    "run_test_rerun_item",
    "sweep_pending",
]
