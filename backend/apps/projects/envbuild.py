"""Prebuilt per-version environment images (ADR 0044).

Every published ``ProjectVersion`` gets a derived sandbox image on the
runner host: the version's instructor ``required_packages`` plus the
pinned pytest, installed inside the same gVisor + internal package
network + proxy isolation as per-attempt package stages, then
``docker commit``-ed to a content-hash tag. Attempts then send
``environment_image`` and only install *student-added* requirements —
or skip the package stage entirely.

Durability mirrors regrades/submissions: one ``projects.env_build``
``Job`` per course on the ``runner`` queue, one ``JobItem`` per
version, after-commit dispatch, and per-item failure tracking. Publish
enqueues a build; attempts lazily enqueue one when the version's
``environment`` field is unset (a version whose build recorded
``failed`` is deterministic — attempts fail ``dependency_resolution``
until the instructor republishes). ``projects.env_prune`` removes env
images no live version references.

The image tag is computed runner-side from the validated requirement
lines; the app only ever stores the tag the runner returns, so the two
sides cannot drift.
"""

import logging
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from apps.accounts.models import User
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import sanitize_error
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectVersion,
)
from apps.runner import services as runner_services
from apps.runner.client import RunnerClient, RunnerError

logger = logging.getLogger(__name__)

KIND_ENV_BUILD = "projects.env_build"
KIND_ENV_PRUNE = "projects.env_prune"

_ITEM_KEY_PREFIX = "envbuild:"
_MAX_RESOLVED_CHARS = 262144
_MAX_ERROR_CHARS = 500


class EnvironmentNotReady(RuntimeError):
    """The pinned version's environment image is not built yet.

    Raised by ``submissions._build_run_payload`` so attempt execution
    can classify the failure ``dependency_resolution`` (refunded,
    staff-retryable) instead of a silent per-attempt fallback — the
    lazy build enqueued alongside this exception serves the retry.
    """


# --- Environment document helpers ---


def _env_doc(version: ProjectVersion) -> dict[str, Any]:
    env = version.environment
    return env if isinstance(env, dict) else {}


def environment_image(version: ProjectVersion) -> str | None:
    """The built env image tag for ``version``, or ``None``."""
    env = _env_doc(version)
    if env.get("status") != "built":
        return None
    image = env.get("image")
    return image if isinstance(image, str) and image else None


def _needs_build(version: ProjectVersion) -> bool:
    """Whether a build should be (re)attempted for ``version``.

    ``failed`` is terminal for the version: the runner rejected the
    requirements deterministically, so rebuilding would fail the same
    way. Attempts on such versions fail ``dependency_resolution``
    until the instructor republishes (a new version gets a new build).
    """
    if _env_doc(version).get("status") == "failed":
        return False
    return environment_image(version) is None


def run_environment(version: ProjectVersion, student_requirements: str | None) -> tuple[str, str]:
    """Resolve ``(environment_image, requirements)`` for a run payload.

    Every version builds an env image (even with no instructor
    packages — the image still carries the pinned pytest), so a run
    always references one: ``requirements`` carries only the student's
    normalized additions and the runner skips or narrows its package
    stage accordingly. Raises :class:`EnvironmentNotReady` when no
    built image exists; the lazy build is enqueued first so the next
    attempt (or staff retry) succeeds.
    """
    image = environment_image(version)
    if image is None:
        ensure_env_build(version)
        raise EnvironmentNotReady("the grading environment for this project version is not ready")
    language, _runtime_version = _language_and_runtime(version)
    from apps.projects import languages

    lang = languages.get_language(language)
    if getattr(lang, "environment_uses_merged_requirements", False):
        # Languages whose dependency environments cannot be layered
        # (Cabal package environments — ADR 0087) resolve the full
        # instructor+student set per run instead of layering student
        # additions onto the committed image.
        configuration = _snapshot(version).get("configuration") or {}
        instructor_required = configuration.get("required_packages") or []
        return image, runner_services.merge_requirements(instructor_required, student_requirements)
    return image, student_requirements or ""


def _snapshot(version: ProjectVersion) -> dict[str, Any]:
    return version.snapshot if isinstance(version.snapshot, dict) else {}


def _language_and_runtime(version: ProjectVersion) -> tuple[str, str]:
    """``(language, runtime_version)`` for a version's env build/run.

    Delegates to the shared snapshot resolver; the project's current
    language is the fallback for snapshots published before the
    language field existed.
    """
    from apps.projects import languages

    return languages.snapshot_language_runtime(
        _snapshot(version), project_language=version.project.language
    )


def _requirements_text(version: ProjectVersion) -> str:
    """Instructor-mandated packages only — student additions vary per
    attempt and are installed on top of the image at run time."""
    configuration = _snapshot(version).get("configuration") or {}
    instructor_required = configuration.get("required_packages") or []
    return runner_services.merge_requirements(instructor_required, None)


# --- Enqueue ---


def _item_key(version: ProjectVersion) -> str:
    return f"{_ITEM_KEY_PREFIX}{version.pk}"


def _version_from_key(key: str) -> ProjectVersion | None:
    if not key.startswith(_ITEM_KEY_PREFIX):
        return None
    try:
        version_id = int(key[len(_ITEM_KEY_PREFIX) :])
    except ValueError:
        return None
    return ProjectVersion.objects.select_related("project__course").filter(pk=version_id).first()


def _live_versions_needing_build(course: Any) -> list[ProjectVersion]:
    """Versions that can still be executed against and lack an image.

    Mirrors ``_keep_image_tags`` exactly: active versions (new attempts
    + regrades pin them) plus versions pinned by in-flight or
    refunded-failed attempts (a staff retry re-executes under the
    pinned version even after it was superseded). Superseded versions
    with only terminal non-refunded attempts never rebuild — their
    image was pruned and nothing will request it again.
    """
    from apps.projects.submissions import REFUNDED_FAILURE_KINDS

    version_ids = set(
        CodeProject.objects.filter(course=course, active_version__isnull=False).values_list(
            "active_version_id", flat=True
        )
    )
    version_ids |= set(
        CodeAttempt.objects.filter(
            Q(project__course=course, state=CodeAttempt.State.PENDING)
            | Q(
                project__course=course,
                state=CodeAttempt.State.FAILED,
                failure_kind__in=REFUNDED_FAILURE_KINDS,
            )
        ).values_list("project_version_id", flat=True)
    )
    versions = ProjectVersion.objects.filter(pk__in=version_ids)
    return [v for v in versions if _needs_build(v)]


def _env_build_item_keys(course: Any, lms_connection: Any) -> list[str]:
    """Resolver: every live version of the course needing an env build."""
    if course is None:
        return []
    return [_item_key(v) for v in _live_versions_needing_build(course)]


def _ensure_env_build_item(job: Job, version: ProjectVersion) -> int:
    """Append a build item for ``version`` to an active job (dedup by key)."""
    existing = set(JobItem.objects.filter(job=job).values_list("key", flat=True))
    key = _item_key(version)
    if key in existing:
        return 0
    max_pos = (
        JobItem.objects.filter(job=job)
        .order_by("-position")
        .values_list("position", flat=True)
        .first()
    )
    JobItem.objects.create(job=job, key=key, position=(max_pos or 0) + 1)
    Job.objects.filter(pk=job.pk).update(total_items=F("total_items") + 1)
    return 1


def _enqueue(course: Any, actor: User | None, version: ProjectVersion) -> Job | None:
    """Attach a build item to the course's active env-build job (or a new one)."""
    from apps.jobs.services import create_job

    job: Job | None = None
    for _attempt in range(2):
        with transaction.atomic():
            job, _created = create_job(kind=KIND_ENV_BUILD, actor=actor, course=course)
            locked = Job.objects.select_for_update().get(pk=job.pk)
            if locked.status in Job.ACTIVE_STATUSES:
                _ensure_env_build_item(locked, version)
                return locked
            # Terminal job: loop so create_job makes a fresh one.
    return job


def enqueue_env_build(version: ProjectVersion, actor: User | None = None) -> Job | None:
    """Enqueue (or attach to) an env build for ``version``.

    Called inside ``publish_project``'s transaction and lazily from the
    attempt path; the job/items commit with the caller's transaction and
    dispatch after commit. No-op when the version already has a built
    image or a recorded deterministic failure.
    """
    fresh = ProjectVersion.objects.select_related("project__course").filter(pk=version.pk).first()
    if fresh is None or not _needs_build(fresh):
        return None
    return _enqueue(fresh.project.course, actor, fresh)


def ensure_env_build(version: ProjectVersion) -> None:
    """Lazy build trigger for the attempt/regrade path (ADR 0044).

    Enqueues a build when the version has no recorded outcome; the
    caller still fails the current attempt ``dependency_resolution`` —
    the build serves the retry. Never raises: a dispatch problem must
    not mask the attempt's own failure classification.
    """
    try:
        enqueue_env_build(version)
    except Exception:
        logger.exception("Env build enqueue failed for version %s", version.pk)


def note_image_unavailable(version: ProjectVersion, exc: BaseException) -> None:
    """Self-heal when the runner lost a recorded env image (ADR 0044).

    ``image_unavailable`` on a run that referenced the version's env
    image means the tag was pruned or lost on the runner host after
    the build was recorded. Reset the version's environment doc so the
    next attempt lazily rebuilds; the current attempt already failed
    ``infrastructure`` (refunded). No-op for other error codes and
    for versions without a recorded build.
    """
    if getattr(exc, "code", None) != "image_unavailable":
        return
    env = _env_doc(version)
    if env.get("status") != "built" or not env.get("image"):
        return
    try:
        # Keep the recorded freeze: a rebuild that cache-hits (image
        # still present despite the runner's report) preserves it.
        reset: dict[str, Any] = {}
        resolved = env.get("resolved_requirements")
        if isinstance(resolved, str) and resolved:
            reset["resolved_requirements"] = resolved
        updated = ProjectVersion.objects.filter(
            pk=version.pk, environment=version.environment
        ).update(environment=reset)
        if updated:
            ensure_env_build(version)
    except Exception:
        logger.exception("Env image reset failed for version %s", version.pk)


# --- Execution handlers ---


def _record_environment(version: ProjectVersion, doc: dict[str, Any]) -> None:
    doc = {**doc, "recorded_at": timezone.now().isoformat()}
    ProjectVersion.objects.filter(pk=version.pk).update(environment=doc)


def run_env_build_item(item: JobItem, job: Job) -> None:
    """JobItem handler: build one version's environment image.

    Idempotent under at-least-once delivery: built versions no-op, and
    the runner tags builds by content hash so a repeat build is a cache
    hit. Contract-level failures (bad requirements, pip resolution)
    are recorded on the version as ``failed`` — deterministic, so the
    item completes rather than burning job retries. Transport failures
    (including the runner's 503 ``build_timeout``) propagate so the
    item fails; the periodic ``sweep_env_builds`` beat task re-enqueues
    the build, and its completion funnels any deferred regrades.
    """
    version = _version_from_key(item.key)
    if version is None:
        return
    if not _needs_build(version):
        return
    language, runtime_version = _language_and_runtime(version)
    payload = {
        "request_id": f"envbuild-j{job.pk}-v{version.pk}",
        "language": language,
        "runtime_version": runtime_version,
        "requirements": _requirements_text(version),
    }
    # Env builds may run for RUNNER_ENV_BUILD_TIMEOUT_SECONDS; the
    # default client timeout only covers per-attempt runs.
    client = RunnerClient(timeout=float(settings.CODE_RUNNER_ENV_BUILD_TIMEOUT_SECONDS) + 30.0)
    try:
        response = client.build_environment(payload)
    finally:
        client.close()

    if response.get("status") == "error":
        error = response.get("error") or {}
        message = str(error.get("message") or "environment build failed")
        _record_environment(
            version,
            {
                "status": "failed",
                "error": sanitize_error(ValueError(message))[:_MAX_ERROR_CHARS],
            },
        )
        logger.warning(
            "Env build failed for version %s (%s); attempts and "
            "deferred regrades stay parked until the instructor republishes",
            version.pk,
            sanitize_error(ValueError(message))[:200],
        )
        return

    image = response.get("image")
    if not isinstance(image, str) or not image:
        raise RunnerError("bad_response", "environment build returned no image tag")
    resolved = response.get("resolved_requirements")
    if not isinstance(resolved, str):
        # Cache hit: the runner returns no freeze. Preserve the freeze
        # recorded by the original build so a self-heal reset +
        # rebuild does not lose it.
        prior = _env_doc(ProjectVersion.objects.only("environment").get(pk=version.pk))
        prior_resolved = prior.get("resolved_requirements")
        resolved = prior_resolved if isinstance(prior_resolved, str) else ""
    _record_environment(
        version,
        {
            "status": "built",
            "image": image,
            "language": payload["language"],
            "runtime_version": payload["runtime_version"],
            "resolved_requirements": resolved[:_MAX_RESOLVED_CHARS],
            "built_at": timezone.now().isoformat(),
        },
    )
    _enqueue_regrades_for_version(version)
    # A successful build may have superseded nothing, but pruning here
    # keeps disk bounded as versions roll forward (ADR 0044).
    enqueue_env_prune(version.project.course)


def _enqueue_regrades_for_version(version: ProjectVersion) -> None:
    """Funnel deferred regrades once ``version``'s image exists (ADR 0044).

    ``regrade.enqueue_regrade`` refuses to enqueue while the active
    version's environment is unbuilt (its items would all fail
    ``dependency_resolution``); publish and the attempt-completion hook
    call it anyway, and this is where the deferred work lands. Lazy
    import: ``regrade`` already imports this module.
    """
    from apps.projects import regrade, test_rerun

    for project in CodeProject.objects.filter(active_version=version).only("pk"):
        try:
            regrade.enqueue_regrade(project, actor=None)
        except Exception:
            logger.exception("Deferred regrade enqueue failed for project %s", project.pk)
    try:
        # P19-03: test-dispute re-runs triggered while this version's
        # env image was still building get their items now.
        test_rerun.enqueue_pending_for_version(version)
    except Exception:
        logger.exception("Deferred test re-run enqueue failed for version %s", version.pk)


def _keep_image_tags() -> list[str]:
    """Env image tags still referenced by executable versions.

    Keeps the active version of every project plus the pinned version
    of any attempt that is pending or failed with a refunded kind
    (staff-retryable — the retry re-executes under that version).
    Completed/cancelled attempts never run again under a superseded
    version: regrades always target the *active* version.
    """
    from apps.projects.submissions import REFUNDED_FAILURE_KINDS

    version_ids = set(
        CodeProject.objects.filter(active_version__isnull=False).values_list(
            "active_version_id", flat=True
        )
    )
    version_ids |= set(
        CodeAttempt.objects.filter(
            Q(state=CodeAttempt.State.PENDING)
            | Q(state=CodeAttempt.State.FAILED, failure_kind__in=REFUNDED_FAILURE_KINDS)
        ).values_list("project_version_id", flat=True)
    )
    keep: list[str] = []
    for version in ProjectVersion.objects.filter(pk__in=version_ids):
        image = environment_image(version)
        if image:
            keep.append(image)
    return keep


def enqueue_env_prune(course: Any, actor: User | None = None) -> Job | None:
    """Enqueue a runner-side env image prune for ``course``'s scope.

    The keep-set is global (all live versions across courses), but job
    scope requires a course; dedup keeps at most one active prune job
    per course.
    """
    from apps.jobs.services import create_job

    job, _created = create_job(kind=KIND_ENV_PRUNE, actor=actor, course=course)
    return job


def run_env_prune_item(item: JobItem, job: Job) -> None:
    """JobItem handler: delete env images no live version references."""
    client = RunnerClient()
    try:
        client.prune_environments(_keep_image_tags())
    finally:
        client.close()


register_job_kind(
    KIND_ENV_BUILD,
    run_env_build_item,
    item_keys=_env_build_item_keys,
    queue="runner",
)
register_job_kind(
    KIND_ENV_PRUNE,
    run_env_prune_item,
    queue="runner",
)


__all__ = [
    "KIND_ENV_BUILD",
    "KIND_ENV_PRUNE",
    "EnvironmentNotReady",
    "enqueue_env_build",
    "enqueue_env_prune",
    "ensure_env_build",
    "environment_image",
    "note_image_unavailable",
    "run_env_build_item",
    "run_env_prune_item",
    "run_environment",
]
