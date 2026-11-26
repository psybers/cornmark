"""Publish-triggered durable regrades (P17-02, PLAN.md §3 "Code projects").

Publishing a new ``ProjectVersion`` automatically regrades every
retained eligible attempt: completed attempts with a stored archive are
re-executed through the runner under the project's *current* active
version snapshot, and fresh ``TestRun`` rows pinned to that version are
appended. Manual scores/comments carry forward by ``stable_key`` for
unchanged criteria (see ``results._score_covers_criterion``); changed or
new criteria simply stay ungraded until staff score them.

Durability mirrors submission execution: one ``projects.regrade``
``Job`` per course on the dedicated ``runner`` queue, one ``JobItem``
per attempt, after-commit dispatch, the sweeper for missed
publications, the claim lease for worker loss, and per-item failure
tracking ("partial failures tracked"). Regrades never consume student
retries — they create no ``CodeAttempt`` and never touch attempt
limits, cooldowns, or state.

Item keys are ``regrade:<attempt_id>:v<version>``: the version suffix
keeps each publish's work items distinct inside a shared course job,
while the handler always targets the project's *current* active version
at execution time — so a stale item's run also satisfies a newer
publish, and the newer items no-op via the coverage check.
"""

import logging
from typing import Any

from django.db import transaction
from django.db.models import F, QuerySet

from apps.accounts.models import User
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import sanitize_error
from apps.projects import envbuild, submissions
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectVersion,
)
from apps.runner.client import RunnerClient, RunnerError, RunnerUnavailable

logger = logging.getLogger(__name__)

KIND_REGRADE = "projects.regrade"

_ITEM_KEY_PREFIX = "regrade:"


def _item_key(attempt: CodeAttempt, version: ProjectVersion) -> str:
    return f"{_ITEM_KEY_PREFIX}{attempt.pk}:v{version.version}"


def _attempt_from_key(key: str) -> CodeAttempt | None:
    if not key.startswith(_ITEM_KEY_PREFIX):
        return None
    try:
        attempt_id = int(key[len(_ITEM_KEY_PREFIX) :].split(":", 1)[0])
    except ValueError:
        return None
    return (
        CodeAttempt.objects.select_related("project", "project_version", "enrollment")
        .filter(pk=attempt_id)
        .first()
    )


# --- Eligibility ---


def _snapshot_specs(version: ProjectVersion) -> list[dict[str, Any]]:
    snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
    return [t for t in (snapshot.get("tests") or []) if isinstance(t, dict)]


def needs_regrade(attempt: CodeAttempt, version: ProjectVersion) -> bool:
    """Whether ``attempt`` lacks current-version automated coverage.

    Only ``completed`` attempts with a stored archive are eligible —
    pending attempts finish under their pinned version and regrade via
    the completion hook; failed/cancelled attempts produced no gradable
    results. Coverage means a ``TestRun`` exists for every test in the
    version snapshot (persist is atomic per version, so partial sets do
    not occur).
    """
    if attempt.state != CodeAttempt.State.COMPLETED or not attempt.archive_object_key:
        return False
    if attempt.project_version_id == version.id:
        return False
    return not submissions._runs_cover_version(attempt, version, _snapshot_specs(version))


def regrade_candidates(project: CodeProject, version: ProjectVersion) -> QuerySet[CodeAttempt]:
    """Completed retained attempts needing runs under ``version``."""
    return CodeAttempt.objects.filter(
        project=project,
        state=CodeAttempt.State.COMPLETED,
        archive_object_key__gt="",
    ).exclude(project_version=version)


def _eligible_attempts(project: CodeProject, version: ProjectVersion) -> list[CodeAttempt]:
    """Materialize candidates that actually lack coverage under ``version``."""
    specs = _snapshot_specs(version)
    out: list[CodeAttempt] = []
    for attempt in regrade_candidates(project, version).order_by("id"):
        if not submissions._runs_cover_version(attempt, version, specs):
            out.append(attempt)
    return out


# --- Enqueue ---


def _regrade_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """Resolver: every course project's currently-needy regrade items."""
    if course is None:
        return []
    keys: list[str] = []
    projects = (
        CodeProject.objects.filter(course=course, active_version__isnull=False)
        .select_related("active_version")
        .order_by("id")
    )
    for project in projects:
        version = project.active_version
        assert version is not None
        for attempt in _eligible_attempts(project, version):
            keys.append(_item_key(attempt, version))
    return keys


def _ensure_regrade_items(job: Job, project: CodeProject, version: ProjectVersion) -> int:
    """Append missing regrade JobItems for ``project`` to an active job.

    Mirrors ``grading.services._ensure_export_items``: the resolver only
    covers needs at job-creation time, so attempts published/enqueued
    later need explicit items; ``total_items`` stays consistent.
    """
    existing = set(JobItem.objects.filter(job=job).values_list("key", flat=True))
    max_pos = (
        JobItem.objects.filter(job=job)
        .order_by("-position")
        .values_list("position", flat=True)
        .first()
    )
    position = (max_pos or 0) + 1
    added = 0
    for attempt in _eligible_attempts(project, version):
        key = _item_key(attempt, version)
        if key in existing:
            continue
        JobItem.objects.create(job=job, key=key, position=position)
        position += 1
        added += 1
    if added:
        Job.objects.filter(pk=job.pk).update(total_items=F("total_items") + added)
    return added


def _enqueue(project: CodeProject, actor: User | None) -> Job | None:
    """Attach regrade items to the course's active regrade job (or a new one).

    Same dedup/ensure pattern as ``submissions.submit_attempt`` and
    ``grading.services._enqueue_export``: one active ``projects.regrade``
    job per course; creation and item appends commit atomically with
    after-commit dispatch.
    """
    from apps.jobs.services import create_job

    version = project.active_version
    if version is None:
        return None
    job: Job | None = None
    for _attempt in range(2):
        with transaction.atomic():
            job, _created = create_job(kind=KIND_REGRADE, actor=actor, course=project.course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                _ensure_regrade_items(locked, project, version)
                return locked
            # Terminal job: loop so create_job makes a fresh one (the
            # dedup constraint only covers active jobs).
    return job


def enqueue_regrade(project: CodeProject, actor: User | None = None) -> Job | None:
    """Enqueue regrades for every retained eligible attempt of ``project``.

    Called inside ``publish_project``'s transaction: the job/items commit
    with the publish and dispatch only after commit. Returns ``None``
    when the project is unpublished, has no eligible attempts, or — per
    ADR 0044 — while the active version's environment image is still
    building: every item would fail ``dependency_resolution``. In that
    case the env build is (re)ensured and ``envbuild`` funnels the
    regrade enqueue once the image lands.
    """
    version = project.active_version
    if version is None or not _eligible_attempts(project, version):
        return None
    if envbuild.environment_image(version) is None:
        envbuild.ensure_env_build(version)
        return None
    return _enqueue(project, actor)


def enqueue_attempt_regrade(project_id: int, attempt_id: int) -> Job | None:
    """Regrade one attempt that finished under a superseded version.

    Called after an attempt's initial run completes when the project's
    active version moved on mid-execution. No-op when the attempt is
    already covered or the project is unpublished.
    """
    project = (
        CodeProject.objects.select_related("active_version", "course").filter(pk=project_id).first()
    )
    if project is None or project.active_version is None:
        return None
    attempt = CodeAttempt.objects.filter(pk=attempt_id, project=project).first()
    if attempt is None or not needs_regrade(attempt, project.active_version):
        return None
    version = project.active_version
    if envbuild.environment_image(version) is None:
        # ADR 0044: defer until the env build completes; the funnel in
        # envbuild.run_env_build_item re-runs this project's regrade.
        envbuild.ensure_env_build(version)
        return None
    return _enqueue(project, actor=None)


# --- Execution handler ---


def run_regrade_item(item: JobItem, job: Job) -> None:
    """JobItem handler: re-execute one attempt under the active version.

    Idempotent under at-least-once delivery and safe under concurrent
    same-attempt items (different publishes share the course job): the
    coverage check runs again inside the persist transaction's attempt
    row lock, and ``TestRun`` writes are ``update_or_create``. The
    attempt's own state/failure fields are never touched — a failed
    regrade is tracked on the JobItem, leaving the attempt's last good
    results visible to staff.
    """
    attempt = _attempt_from_key(item.key)
    if attempt is None:
        return
    project = attempt.project
    version = project.active_version
    if version is None:
        return  # unpublished: pinned-version results remain the fallback
    if attempt.state != CodeAttempt.State.COMPLETED or not attempt.archive_object_key:
        return
    if not needs_regrade(attempt, version):
        return  # already covered (e.g. by a concurrent item's persist)
    try:
        payload = submissions._build_run_payload(attempt, version=version)
    except envbuild.EnvironmentNotReady as exc:
        # ADR 0044: the active version's env image is not built; the
        # lazy build was already enqueued by the payload builder. The
        # item fails visibly — a staff retry (or next publish) re-runs
        # it once the image exists.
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

    submissions._persist_regrade_results(attempt, version, response)


register_job_kind(
    KIND_REGRADE,
    run_regrade_item,
    item_keys=_regrade_item_keys,
    queue="runner",
)


# --- Progress reporting ---


def regrade_status(project: CodeProject) -> dict[str, Any]:
    """Regrade progress for the staff UI: latest course job + live needs."""
    version = project.active_version
    pending = len(_eligible_attempts(project, version)) if version is not None else 0
    job = (
        Job.objects.filter(course=project.course, kind=KIND_REGRADE)
        .order_by("-created_at", "-pk")
        .first()
    )
    doc: dict[str, Any] = {
        "pending_attempts": pending,
        "active": False,
        "job_id": None,
        "job_status": None,
        "total_items": 0,
        "completed_items": 0,
        "failed_items": 0,
    }
    if job is not None:
        doc.update(
            {
                "active": job.status in Job.ACTIVE_STATUSES,
                "job_id": job.pk,
                "job_status": job.status,
                "total_items": job.total_items,
                "completed_items": job.completed_items,
                "failed_items": job.items.filter(status=JobItem.Status.FAILED).count(),
            }
        )
    return doc


__all__ = [
    "KIND_REGRADE",
    "enqueue_attempt_regrade",
    "enqueue_regrade",
    "needs_regrade",
    "regrade_candidates",
    "regrade_status",
    "run_regrade_item",
]
