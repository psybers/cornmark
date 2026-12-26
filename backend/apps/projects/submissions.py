"""Submission intake and durable execution (P16-02, PLAN.md §3/§6 Phase 16).

Intake validates the untrusted upload *before* any database write:
single source files (per the project's language adapter —
``apps.projects.languages``) are wrapped into a canonical ZIP, ZIPs first
have language-configured noise (OS metadata, caches, virtual environments,
dependency directories, and build artifacts) removed, then go through the
same member/path/link/bomb rules the runner enforces
(``cornmark_runner.archive``), wrapper directory prefixes shared by
every member are stripped by the language's ``normalize_archive``, and
the language's dependency manifest goes through its package-fetch policy
validator plus the instructor-mandate conflict check. Only validated
canonical bytes reach private storage; the ``CodeAttempt`` row then pins
the active ``ProjectVersion`` and records the client idempotency key.

Eligibility (approved learner enrollment link, published/open/due
state, attempt limit + cooldown) is enforced atomically under the
``CodeProject`` row lock, so simultaneous submissions serialize
correctly. Accepted attempts get a ``Job``/``JobItem`` on the dedicated
``runner`` queue: dispatch publishes after commit, ``dispatch_pending``
+ the sweeper recover lost publications, the claim lease recovers dead
workers, and the handler re-checks attempt/learner state before calling
the runner. Runner error codes map onto the attempt failure taxonomy —
``infrastructure`` and ``dependency_resolution`` failures never consume
attempts, and neither do deterministic ``compile_error`` failures (a
language's compilation stage rejected the archive before any test ran;
see ADR 0053).
"""

import base64
import hashlib
import io
import json
import logging
import uuid
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import PurePosixPath
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Max, Q, QuerySet
from django.http import Http404
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.models import CourseJoinRequest, User
from apps.courses import services as course_services
from apps.courses.models import Course
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import sanitize_text
from apps.lms.models import Enrollment
from apps.penalties import services as penalties_services
from apps.projects import envbuild, extensions, languages
from apps.projects.languages import ProjectLanguage
from apps.projects.models import (
    CodeAttempt,
    CodeProject,
    ProjectGroup,
    ProjectRelease,
    ProjectVersion,
    TestRun,
)
from apps.runner import services as runner_services
from apps.runner.client import RunnerClient, RunnerError, RunnerUnavailable
from apps.storage import UnsafeObjectKeyError, default_store
from config.exceptions import ConflictError
from cornmark_runner import archive as runner_archive
from cornmark_runner import requirements as runner_requirements

logger = logging.getLogger(__name__)

KIND_ATTEMPT_RUN = "projects.attempt_run"

# JobItem.key carries the attempt reference; keep it short and parseable.
_ITEM_KEY_PREFIX = "attempt:"

# Per-test result payloads are already bounded runner-side; anything
# larger than this is offloaded to private storage instead of the row.
MAX_INLINE_DETAILS_BYTES = 32 * 1024
MAX_FAILURE_DETAIL_CHARS = 2000
MAX_RESOLVED_REQUIREMENTS_CHARS = 256 * 1024


class AttemptRunFailed(Exception):
    """Raised after a classified runner failure is persisted on the attempt.

    Surfacing it marks the JobItem failed (and the job failed) so staff
    job views show the execution problem; the attempt itself already
    carries the authoritative failure taxonomy.
    """

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail[:200]}")
        self.kind = kind


@dataclass(frozen=True)
class PreparedSubmission:
    """Validated canonical submission ready for storage/attempt creation."""

    archive_bytes: bytes
    checksum: str
    requirements_text: str
    # True when the upload carried student-specified dependency lines —
    # the explicit field or a manifest member in the archive. The
    # ``allow_student_dependencies`` policy is enforced in
    # ``submit_attempt`` under the project lock so idempotent replay of
    # an already-accepted attempt still returns it.
    student_dependencies_present: bool = False


# --- Learner scope ---


def learner_enrollment_for(
    user: User, course: Course, request: object | None = None
) -> Enrollment | None:
    """The active self/observer enrollment authorized for this request.

    HTTP callers pass ``request`` so an explicit observer target is resolved
    with strict read-only method enforcement (ADR 0137). Internal non-HTTP
    callers omit it and retain the original self-registration boundary.
    ``None`` means no access — callers translate that to 404 so scope is
    never leaked.
    """
    if request is not None:
        return course_services.learner_enrollment_for_request(user, course, request)
    return course_services.learner_enrollment_for(user, course)


def _learner_enrollment_or_404(user: User, course: Course) -> Enrollment:
    enrollment = learner_enrollment_for(user, course)
    if enrollment is None:
        raise Http404
    return enrollment


# --- Upload validation / canonical archive ---


def _safe_basename(filename: str) -> str:
    """Reduce an untrusted upload name to a bare POSIX filename."""
    return PurePosixPath(filename.replace("\\", "/")).name.strip()


def _wrap_single_file(lang: ProjectLanguage, filename: str, data: bytes) -> bytes:
    """Wrap one source file into the canonical ZIP the runner consumes."""
    name = _safe_basename(filename)
    if not lang.is_source_filename(name) or name in ("", ".", ".."):
        raise exceptions.ValidationError({"file": lang.upload_error()})
    if len(data) > runner_archive.MAX_FILE_BYTES:
        raise exceptions.ValidationError(
            {
                "file": (
                    f"File exceeds the per-file limit of "
                    f"{runner_archive.human_size(runner_archive.MAX_FILE_BYTES)}."
                )
            }
        )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        # Fixed timestamp keeps the canonical archive deterministic.
        info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, data)
    return buffer.getvalue()


def _zip_member_text(
    archive_bytes: bytes, member_name: str, *, field_label: str = "requirements"
) -> str | None:
    """Return a top-level text member of a validated ZIP, or None."""
    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
            try:
                info = zf.getinfo(member_name)
            except KeyError:
                return None
            if info.is_dir() or info.file_size > runner_archive.MAX_FILE_BYTES:
                return None
            raw = zf.read(info)
    except (zipfile.BadZipFile, OSError, RuntimeError):
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise exceptions.ValidationError(
            {field_label: f"{member_name} must be UTF-8 text."}
        ) from None


def _instructor_requirement_names(lang: ProjectLanguage, project: CodeProject) -> set[str]:
    """Normalized names of the instructor-mandated packages.

    Staff-entered ``required_packages`` are re-validated here so a bad
    draft cannot reach the runner; a policy violation is a project
    configuration problem surfaced to the submitter as a conflict.
    """
    try:
        lines = lang.validate_dependencies(
            "\n".join(str(p) for p in (project.required_packages or []))
        )
    except runner_requirements.RequirementsError as exc:
        raise ConflictError("This project's package requirements are misconfigured.") from exc
    return {name for line in lines if (name := lang.dependency_key(line))}


def _validate_student_requirements(
    lang: ProjectLanguage,
    text: str | None,
    instructor_names: set[str],
) -> str:
    """Policy-validate student requirements; return normalized text.

    Student requirements may only *add* packages: naming a project the
    instructor already mandates is rejected up front because the merged
    manifest could silently conflict at resolve time — an explicit
    ``dependency_resolution``-class rejection, not a resolver surprise.
    The ``allow_student_dependencies`` project setting is enforced in
    ``submit_attempt`` so the check runs under the project lock after
    idempotent replay.
    """
    try:
        lines = lang.validate_dependencies(text)
    except runner_requirements.RequirementsError as exc:
        raise exceptions.ValidationError({"requirements": str(exc)}) from None
    conflicts = sorted(
        name for line in lines if (name := lang.dependency_key(line)) in instructor_names
    )
    if conflicts:
        raise exceptions.ValidationError(
            {
                "requirements": (
                    "These packages are set by the instructor and cannot be "
                    f"re-specified: {', '.join(conflicts)}."
                )
            }
        )
    return lang.render_dependencies(lines)


def prepare_submission(
    *,
    project: CodeProject,
    filename: str,
    data: bytes,
    requirements_text: str | None = None,
) -> PreparedSubmission:
    """Validate an upload into canonical archive bytes + requirement text.

    ``requirements_text`` is the explicit form field; when absent, the
    archive's top-level dependency-manifest member (named by the
    project's language adapter) supplies the requirements. Raises
    ``ValidationError`` on any policy violation — nothing is persisted
    for rejected uploads. Student-specified dependencies are *flagged*
    on the result rather than rejected here: ``submit_attempt`` enforces
    ``allow_student_dependencies`` under the project lock so an
    idempotent replay of an already-accepted attempt still succeeds.
    """
    lang = languages.get_language(project.language)
    name = _safe_basename(filename)
    lowered = name.lower()
    if lang.is_source_filename(name):
        archive_bytes = _wrap_single_file(lang, name, data)
        embedded_requirements = None
    elif lowered.endswith(".zip"):
        try:
            filtered_data, members = runner_archive.validate_and_filter_archive(
                data,
                is_source_member=lang.is_source_member,
                language_label=lang.source_label,
                is_ignored_member=lang.is_ignored_archive_member,
            )
        except runner_archive.ArchiveError as exc:
            raise exceptions.ValidationError({"file": str(exc)}) from None
        archive_bytes = lang.normalize_archive(filtered_data, members)
        embedded_requirements = _zip_member_text(
            archive_bytes,
            lang.requirements_member_name(),
            field_label="requirements",
        )
    else:
        raise exceptions.ValidationError({"file": lang.upload_error()})

    student_requirements = (
        requirements_text if requirements_text is not None else (embedded_requirements)
    )
    normalized = _validate_student_requirements(
        lang, student_requirements, _instructor_requirement_names(lang, project)
    )
    student_dependencies_present = bool(normalized)
    if (
        not student_dependencies_present
        and not project.allow_student_dependencies
        and requirements_text is not None
        and embedded_requirements is not None
    ):
        # An explicit requirements field — even an empty one — masks the
        # archive's manifest member, so scan it too: a project with
        # student dependencies disabled rejects requirement lines from
        # either source.
        try:
            embedded_lines = lang.validate_dependencies(embedded_requirements)
        except runner_requirements.RequirementsError as exc:
            raise exceptions.ValidationError({"requirements": str(exc)}) from None
        student_dependencies_present = bool(embedded_lines)
    return PreparedSubmission(
        archive_bytes=archive_bytes,
        checksum=hashlib.sha256(archive_bytes).hexdigest(),
        requirements_text=normalized,
        student_dependencies_present=student_dependencies_present,
    )


# --- Eligibility ---


# Failure kinds that never consume a student's attempt (limit/cooldown)
# and are therefore eligible for staff retry: the immutable archive and
# requirements are re-executed, but the failure was environmental —
# ``infrastructure`` (PLAN.md §3) and ``dependency_resolution`` (package
# index/sandbox faults like the runner tmpfs fix, PR #216, can succeed on
# re-run) are both refunded per product decision.
REFUNDED_FAILURE_KINDS = (
    CodeAttempt.FailureKind.INFRASTRUCTURE,
    CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION,
)

# Failure kinds that never consume a student's attempt (limit/cooldown)
# but are NOT staff-retryable: ``compile_error`` is deterministic — the
# same immutable archive fails compilation identically, so a retry
# could never succeed (unlike the environmental refunded kinds, whose
# re-execution may succeed once the fault clears).
NON_CONSUMING_FAILURE_KINDS = (
    *REFUNDED_FAILURE_KINDS,
    CodeAttempt.FailureKind.COMPILE_ERROR,
)


def _consuming_attempts_qs(attempts: QuerySet[CodeAttempt]) -> QuerySet[CodeAttempt]:
    return attempts.filter(consumes_attempt=True).exclude(
        Q(state=CodeAttempt.State.CANCELLED)
        | Q(state=CodeAttempt.State.FAILED, failure_kind__in=NON_CONSUMING_FAILURE_KINDS)
    )


def _scope_attempts(
    project: CodeProject, enrollment: Enrollment, group: ProjectGroup | None
) -> QuerySet[CodeAttempt]:
    """Attempts belonging to the submission scope (ADR 0064).

    A learner in a project group submits *as the group*: limit, cooldown,
    numbering, and idempotency all count the group's shared attempt
    history. Learners without a group keep the per-enrollment scope —
    and only their individual (``group``-null) attempts count there, so
    leaving a group never merges the two histories.
    """
    if group is not None:
        return CodeAttempt.objects.filter(project=project, group=group)
    return CodeAttempt.objects.filter(project=project, enrollment=enrollment, group__isnull=True)


def _consuming_attempts(
    project: CodeProject, enrollment: Enrollment, group: ProjectGroup | None = None
) -> QuerySet[CodeAttempt]:
    """Attempts that count toward the limit/cooldown.

    ``cancelled`` attempts, ``failed`` attempts whose ``failure_kind``
    is non-consuming (``infrastructure``, ``dependency_resolution``,
    ``compile_error``), and attempts flagged ``consumes_attempt=False``
    are excluded: refunded
    failures never consume attempts (PLAN.md §3, extended to dependency
    resolution by product decision), and a staff retry of such a failure
    keeps the refund permanently so the instructor's action never
    affects the learner's remaining attempts.
    """
    if group is None:
        group = _submission_group(project, enrollment)
    return _consuming_attempts_qs(_scope_attempts(project, enrollment, group))


def _submission_group(project: CodeProject, enrollment: Enrollment) -> ProjectGroup | None:
    """The learner's current group for submission scoping, if any.

    Disabling ``group_submissions`` returns everyone to individual
    submissions; existing groups and their attempt history are retained.
    """
    if not project.group_submissions:
        return None
    from apps.projects import groups

    return groups.group_for(project, enrollment)


def attempt_usage_by_project(
    projects: Sequence[CodeProject], enrollment: Enrollment
) -> dict[int, tuple[int, Any]]:
    """Per-project ``(consuming_count, latest_submitted_at)`` for one learner.

    Powers the learner-facing remaining-attempts/cooldown display; uses the
    same consuming rule and submission scope (group vs individual) as
    ``check_eligibility`` so the UI cannot disagree with enforcement.
    """
    if not projects:
        return {}
    from apps.projects.models import ProjectGroupMember

    memberships = {
        row["project_id"]: row["group_id"]
        for row in ProjectGroupMember.objects.filter(
            project__in=[p for p in projects if p.group_submissions],
            enrollment=enrollment,
        ).values("project_id", "group_id")
    }
    scope_q = Q()
    for project in projects:
        group_id = memberships.get(project.pk)
        if group_id is not None:
            scope_q |= Q(project=project, group_id=group_id)
        else:
            scope_q |= Q(project=project, enrollment=enrollment, group__isnull=True)
    rows = (
        _consuming_attempts_qs(CodeAttempt.objects.filter(scope_q))
        .values("project_id")
        .annotate(used=Count("id"), last=Max("submitted_at"))
    )
    return {row["project_id"]: (row["used"], row["last"]) for row in rows}


def check_eligibility(
    project: CodeProject,
    enrollment: Enrollment,
    group: ProjectGroup | None = None,
    *,
    staff_override: bool = False,
) -> None:
    """Enforce publish/open/due state, attempt limit, and cooldown.

    Called inside the project row lock so simultaneous submissions see a
    consistent attempt history. Attempt limit and cooldown apply to the
    submission scope — the learner's group when grouped, otherwise their
    individual attempts (ADR 0064). Raises ``ConflictError`` (409) — the
    submission is well-formed but not currently permitted.
    ``staff_override`` (ADR 0118) skips the acceptance deadline and the
    learner-facing post-release closure — staff on-behalf submissions are
    audited corrections. The open date, attempt limit, and cooldown still apply.
    """
    now = timezone.now()
    if project.state != CodeProject.State.PUBLISHED or project.active_version_id is None:
        raise ConflictError("This project is not currently accepting submissions.")
    if project.open_at is not None and now < project.open_at:
        raise ConflictError("Submissions for this project have not opened yet.")
    if not staff_override and ProjectRelease.objects.filter(project=project).exists():
        raise ConflictError("Grades have been released; submissions are closed.")
    # Resolve the submission scope the same way intake does so the
    # extension lookup and the attempt count always agree (ADR 0069).
    if group is None:
        group = _submission_group(project, enrollment)
    extension = extensions.extension_for_scope(project, enrollment, group)
    if not staff_override:
        due_at = extensions.effective_due_at(project, extension)
        acceptance = penalties_services.acceptance_deadline(
            due_at,
            allow_late=project.allow_late_submissions,
            cutoff=project.late_cutoff_at,
        )
        if acceptance is not None and now > acceptance:
            raise ConflictError("The submission deadline for this project has passed.")
    attempts = _consuming_attempts_qs(_scope_attempts(project, enrollment, group))
    attempt_limit = extensions.effective_attempt_limit(project, extension)
    if attempt_limit is not None and attempts.count() >= attempt_limit:
        raise ConflictError("The attempt limit for this project has been reached.")
    if project.cooldown is not None:
        last = (
            attempts.order_by("-submitted_at", "-id").values_list("submitted_at", flat=True).first()
        )
        if last is not None and now - last < project.cooldown:
            raise ConflictError("Please wait for the cooldown period before resubmitting.")


# --- Intake ---


def _next_attempt_number(
    project: CodeProject, enrollment: Enrollment, group: ProjectGroup | None
) -> int:
    top = (
        _scope_attempts(project, enrollment, group)
        .aggregate(Max("attempt_number"))
        .get("attempt_number__max")
    )
    return (top or 0) + 1


def _find_duplicate(
    project: CodeProject,
    enrollment: Enrollment,
    group: ProjectGroup | None,
    prepared: PreparedSubmission,
    key: str,
) -> CodeAttempt | None:
    """Locate the attempt an idempotent/conflicting submission maps to."""
    scope = _scope_attempts(project, enrollment, group)
    if key:
        existing = scope.filter(submission_key=key).first()
        if existing is not None:
            # Mirror the pre-insert replay check: a reused key with
            # different content is a conflict, not an idempotent replay.
            if existing.archive_checksum and existing.archive_checksum != prepared.checksum:
                raise ConflictError("This submission key was already used with different content.")
            return existing
    return scope.filter(
        state=CodeAttempt.State.PENDING,
        archive_checksum=prepared.checksum,
    ).first()


def _store_archive(project: CodeProject, archive_bytes: bytes) -> str:
    object_key = f"projects/{project.pk}/submissions/{uuid.uuid4().hex}.zip"
    default_store.put(object_key, archive_bytes)
    return object_key


def _publish_attempt_job(job_id: int) -> None:
    """Best-effort post-commit publish; failure leaves dispatch_pending."""
    from apps.jobs.registry import queue_for_kind
    from apps.jobs.tasks import dispatch_job

    try:
        kind = Job.objects.filter(pk=job_id).values_list("kind", flat=True).first()
        dispatch_job(int(job_id), queue_for_kind(kind or ""))
    except Exception:
        logger.exception("Attempt job %s dispatch publish failed; sweeper will retry", job_id)


def submit_attempt(
    *,
    user: User,
    project: CodeProject,
    prepared: PreparedSubmission,
    submission_key: str = "",
    enrollment: Enrollment | None = None,
    staff_override: bool = False,
    late_penalty_exempt: bool = False,
) -> tuple[CodeAttempt, bool]:
    """Accept a validated submission and dispatch durable execution.

    Returns ``(attempt, created)``; ``created=False`` marks an idempotent
    replay of an existing attempt. Eligibility is enforced under the
    project row lock; the Job/JobItem and dispatch intent commit
    atomically with the attempt and publish only after commit.

    ``enrollment`` + ``staff_override`` + ``late_penalty_exempt``
    implement the ADR 0118 staff on-behalf path: the caller passes the
    target learner's enrollment explicitly (instead of resolving the
    submitter's own), the acceptance deadline is bypassed, and the
    attempt records the acting user plus the optional penalty waiver.
    """
    if enrollment is None:
        enrollment = _learner_enrollment_or_404(user, project.course)
    key = (submission_key or "").strip()[:128]
    with transaction.atomic():
        locked = CodeProject.objects.select_for_update().get(pk=project.pk)
        # Resolve the submission scope under the project lock: membership
        # mutations take the same lock, so the group cannot change between
        # this read and the attempt insert (ADR 0064).
        group = _submission_group(locked, enrollment)

        # Idempotent replay is checked before eligibility: retrying the
        # same submission key must return the original attempt even when
        # a cooldown or the attempt limit would now reject a *new*
        # submission.
        if key:
            replay = _scope_attempts(locked, enrollment, group).filter(submission_key=key).first()
            if replay is not None:
                if replay.archive_checksum and replay.archive_checksum != prepared.checksum:
                    raise ConflictError(
                        "This submission key was already used with different content."
                    )
                return replay, False

        # Enforced under the project lock, after replay: retrying an
        # already-accepted submission key must still return the original
        # attempt even if the instructor disabled student dependencies
        # (or eligibility changed) since it was accepted.
        if prepared.student_dependencies_present and not locked.allow_student_dependencies:
            raise exceptions.ValidationError(
                {
                    "requirements": (
                        "This project does not allow students to specify "
                        "additional dependencies; remove them and resubmit."
                    )
                }
            )

        check_eligibility(locked, enrollment, group, staff_override=staff_override)
        assert locked.active_version_id is not None  # check_eligibility guarantees
        version = ProjectVersion.objects.get(pk=locked.active_version_id)

        object_key = _store_archive(locked, prepared.archive_bytes)
        try:
            with transaction.atomic():
                attempt = CodeAttempt.objects.create(
                    project=locked,
                    enrollment=enrollment,
                    group=group,
                    submitted_by=user,
                    project_version=version,
                    attempt_number=_next_attempt_number(locked, enrollment, group),
                    submission_key=key,
                    archive_object_key=object_key,
                    archive_checksum=prepared.checksum,
                    archive_size=len(prepared.archive_bytes),
                    requirements_text=prepared.requirements_text,
                    state=CodeAttempt.State.PENDING,
                    submitted_on_behalf=staff_override,
                    late_penalty_exempt=staff_override and late_penalty_exempt,
                )
        except IntegrityError:
            # Lost a race on the idempotency key or the pending-checksum
            # dedup index: return the winning attempt instead of a second
            # submission. The just-written archive object is orphaned —
            # private-store cleanup owns stray objects.
            existing = _find_duplicate(locked, enrollment, group, prepared, key)
            if existing is not None:
                return existing, False
            raise

        job = Job.objects.create(
            course=locked.course,
            kind=KIND_ATTEMPT_RUN,
            dedup_key=f"{KIND_ATTEMPT_RUN}:{attempt.pk}",
            requested_by=None,  # system work; learner authz is rechecked in the handler
            total_items=1,
        )
        JobItem.objects.create(job=job, key=f"{_ITEM_KEY_PREFIX}{attempt.pk}", position=0)
        attempt.job = job
        attempt.save(update_fields=["job"])
        transaction.on_commit(lambda: _publish_attempt_job(job.pk))
        if not staff_override:
            from apps.notifications import services as notification_services

            notification_services.learner_submission_received(
                user=user,
                submission_kind="code project",
                item_label=locked.assignment.name,
                source_key=f"project-attempt:{attempt.pk}",
            )
    return attempt, True


# --- Staff retry of refunded (non-consuming) failures ---


def retry_attempt(*, attempt: CodeAttempt) -> CodeAttempt:
    """Re-dispatch a refunded-failure attempt's stored archive.

    Only refunded failure kinds qualify (``infrastructure`` and
    ``dependency_resolution`` — see ``REFUNDED_FAILURE_KINDS``):
    deterministic kinds (``invalid_source``, ``student_runtime``) would
    fail identically on the same immutable archive, and
    ``cancelled``/``completed``/``pending`` attempts have no retryable
    failure — all rejected with ``ConflictError`` (409). The SAME
    attempt row returns to ``pending`` (attempt number, archive,
    pinned version, and learner identity are immutable), so no new
    attempt is created. ``consumes_attempt`` is cleared so the retried
    attempt never counts toward the limit/cooldown in ANY state —
    refunded failures never consumed one, and a staff retry must not
    change the learner's remaining attempts whether it completes,
    fails deterministically, or is abandoned.

    Execution reuses the ``projects.attempt_run`` job machinery: a
    fresh Job/JobItem pair re-runs ``attempt:<pk>`` through
    ``run_attempt_item``, which no-ops unless the attempt is pending.
    ``requested_by`` stays null like ``submit_attempt``: the job's
    between-item authorization check defaults to instructor-only, and
    a TA-initiated retry must not be revoked mid-run.

    Because the retried attempt can never consume, no attempt-limit
    re-validation is needed — the instructor's retry cannot push the
    learner past ``attempt_limit`` — and cooldown is likewise not
    applied: it gates learner submissions, while a staff retry
    re-dispatches an existing non-consuming attempt. Only the attempt
    row lock is taken, so no lock cycle with ``submit_attempt`` exists.
    """
    with transaction.atomic():
        locked = (
            CodeAttempt.objects.select_for_update()
            .select_related("project", "enrollment")
            .get(pk=attempt.pk)
        )
        if locked.state != CodeAttempt.State.FAILED or locked.failure_kind not in (
            REFUNDED_FAILURE_KINDS
        ):
            raise ConflictError(
                "Only attempts that failed due to an infrastructure or "
                "dependency-resolution error can be retried."
            )
        try:
            with transaction.atomic():
                job = Job.objects.create(
                    course=locked.project.course,
                    kind=KIND_ATTEMPT_RUN,
                    dedup_key=f"{KIND_ATTEMPT_RUN}:{locked.pk}",
                    requested_by=None,  # system work; learner authz rechecked in handler
                    total_items=1,
                )
                JobItem.objects.create(job=job, key=f"{_ITEM_KEY_PREFIX}{locked.pk}", position=0)
        except IntegrityError:
            # The dedup key is unique only across *active* jobs, so this
            # means an orphaned active job still claims this attempt —
            # refuse rather than risk a duplicate execution.
            raise ConflictError("This attempt already has an active execution job.") from None
        locked.state = CodeAttempt.State.PENDING
        locked.failure_kind = None
        locked.failure_detail = ""
        locked.resolved_requirements = ""
        locked.finished_at = None
        locked.consumes_attempt = False
        locked.job = job
        locked.save(
            update_fields=[
                "state",
                "failure_kind",
                "failure_detail",
                "resolved_requirements",
                "finished_at",
                "consumes_attempt",
                "job",
            ]
        )
        transaction.on_commit(lambda: _publish_attempt_job(job.pk))
    return locked


# --- Execution handler ---


def _attempt_from_item(item: JobItem) -> CodeAttempt | None:
    key = item.key
    if not key.startswith(_ITEM_KEY_PREFIX):
        return None
    try:
        attempt_id = int(key[len(_ITEM_KEY_PREFIX) :])
    except ValueError:
        return None
    return (
        CodeAttempt.objects.select_related("project", "project_version", "enrollment")
        .filter(pk=attempt_id)
        .first()
    )


def _learner_still_eligible(attempt: CodeAttempt) -> bool:
    """Re-check the ADR 0038 learner link at execution time."""
    if attempt.submitted_by_id is None or attempt.enrollment.state != Enrollment.State.ACTIVE:
        return False
    return CourseJoinRequest.objects.filter(
        enrollment_id=attempt.enrollment_id,
        registration__user_id=attempt.submitted_by_id,
        status=CourseJoinRequest.Status.APPROVED,
    ).exists()


def _failure_detail(exc: BaseException | str) -> str:
    """Bounded, sanitized ``failure_detail`` text for an attempt.

    Runner diagnostics (pip output, tracebacks) put the actionable error
    at the END of the message, so the tail is kept within the field bound
    rather than the head. The result carries no exception-class wrapper:
    learners see this text verbatim for ``dependency_resolution``
    failures, and staff see the same sanitized detail.
    """
    text = exc if isinstance(exc, str) else (str(exc) or type(exc).__name__)
    return sanitize_text(text)[-MAX_FAILURE_DETAIL_CHARS:]


def _mark_attempt(
    attempt: CodeAttempt,
    *,
    state: str,
    failure_kind: str | None = None,
    failure_detail: str = "",
    resolved_requirements: str = "",
) -> None:
    CodeAttempt.objects.filter(pk=attempt.pk, state=CodeAttempt.State.PENDING).update(
        state=state,
        failure_kind=failure_kind,
        failure_detail=failure_detail[:MAX_FAILURE_DETAIL_CHARS],
        resolved_requirements=resolved_requirements[:MAX_RESOLVED_REQUIREMENTS_CHARS],
        finished_at=timezone.now(),
    )


def _map_runner_code(code: str | None) -> str:
    """Runner contract error code → attempt failure taxonomy."""
    return {
        "invalid_source": CodeAttempt.FailureKind.INVALID_SOURCE,
        "invalid_requirements": CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION,
        "dependency_resolution": CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION,
        "execution_timeout": CodeAttempt.FailureKind.STUDENT_RUNTIME,
        "compile_error": CodeAttempt.FailureKind.COMPILE_ERROR,
    }.get(code or "", CodeAttempt.FailureKind.INFRASTRUCTURE)


def _build_run_payload(
    attempt: CodeAttempt, version: ProjectVersion | None = None
) -> dict[str, Any]:
    """Assemble the runner contract request for one attempt.

    Reads the immutable archive from private storage and merges the
    snapshot's instructor requirements with the student's normalized
    requirements. ``version`` defaults to the attempt's pinned version;
    P17-02 regrades pass the project's *active* version so retained
    attempts re-execute under the newly published configuration. No
    database transaction is held here — the store read and the runner
    call are both outside ``atomic``.
    """
    version = version or attempt.project_version
    snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
    # The pinned snapshot names the language; versions published before
    # the language field existed fall back to the project row, then the
    # registry default — always ``python`` today.
    language, runtime_version = languages.snapshot_language_runtime(
        snapshot, project_language=attempt.project.language
    )
    try:
        archive_bytes = default_store.open(attempt.archive_object_key).read()
    except (OSError, UnsafeObjectKeyError) as exc:
        raise RunnerUnavailable(
            "archive_missing", f"stored submission archive unreadable: {exc}"
        ) from exc
    # ADR 0044: runs always reference the version's prebuilt env image;
    # ``requirements`` then carries only the student's additions (the
    # instructor packages are baked into the image). Raises
    # EnvironmentNotReady — after lazily enqueueing the build — when
    # the image does not exist yet.
    environment_image, requirements_text = envbuild.run_environment(
        version, attempt.requirements_text
    )
    return runner_services.build_run_request(
        request_id=f"attempt-{attempt.pk}",
        kind="evaluate",
        language=language,
        runtime_version=runtime_version,
        archive_b64=base64.b64encode(archive_bytes).decode("ascii"),
        requirements_text=requirements_text,
        snapshot=snapshot,
        environment_image=environment_image,
    )


def _points_or_none(value: Any) -> Decimal | None:
    try:
        points = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return points if points.is_finite() else None


def _test_score(points: Decimal | None, status: str, result: dict[str, Any]) -> Decimal:
    """Score for one test run.

    When the runner reported per-case outcomes, credit is proportional
    to the number of cases that passed — every reported case (passed,
    failed, error, skipped) counts in the denominator, so partial
    credit cannot be inflated by skipped cases. Tests without case
    detail keep the all-or-nothing rule, and infrastructure ``error``
    runs never score (they are refunded anyway).
    """
    if points is None or status == TestRun.Status.ERROR:
        return Decimal("0")
    cases = [c for c in (result.get("cases") or []) if isinstance(c, dict)]
    if cases:
        passed = sum(1 for c in cases if c.get("status") == "passed")
        return (points * passed / len(cases)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return points if status == TestRun.Status.PASSED else Decimal("0")


# Stream tails kept inline when a test's full details offload to private
# storage, so student-visible "output" reveals degrade gracefully.
_OFFLOAD_STREAM_TAIL_CHARS = 2000


def _offload_summary(result: dict[str, Any], size: int) -> dict[str, Any]:
    """Bounded inline stand-in for an offloaded ``details`` payload.

    Preserves what student serialization needs (per-case index/status/
    error_code and small unit-test stream tails); the full payload stays
    behind ``output_object_key`` for staff. Revealed per-case fields are
    absent here, so offloaded runs show case outcomes without detail —
    the same fields the reveal flags would gate anyway.
    """
    summary: dict[str, Any] = {"truncated": True, "bytes": size}
    for key in ("status", "error_code", "exit_code", "truncated"):
        if key in result:
            summary[key] = result[key]
    cases = result.get("cases")
    if isinstance(cases, list):
        summary["cases"] = [
            {k: case[k] for k in ("index", "name", "status", "error_code") if k in case}
            for case in cases
            if isinstance(case, dict)
        ]
    # Stream tails are emitted whether or not the result carries cases:
    # unit-test evals now always include ``cases`` AND top-level
    # stdout/stderr (the "output" reveal), while cli/function results
    # simply have no top-level streams to tail.
    for key in ("stdout", "stderr"):
        value = result.get(key)
        if isinstance(value, str):
            summary[key] = (
                value[-_OFFLOAD_STREAM_TAIL_CHARS:]
                if len(value) > _OFFLOAD_STREAM_TAIL_CHARS
                else value
            )
    return summary


def _bounded_details(
    attempt: CodeAttempt, test_ref: str, result: dict[str, Any]
) -> tuple[dict[str, Any], str]:
    """Return (inline details, output_object_key) for one test result."""
    try:
        encoded = json.dumps(result, default=str).encode("utf-8")
    except (TypeError, ValueError):
        return {"unserializable": True}, ""
    if len(encoded) <= MAX_INLINE_DETAILS_BYTES:
        return result, ""
    object_key = f"projects/{attempt.project_id}/attempts/{attempt.pk}/runs/{test_ref}.json"
    default_store.put(object_key, encoded)
    return _offload_summary(result, len(encoded)), object_key


def _persist_version_runs(
    attempt: CodeAttempt,
    version: ProjectVersion,
    response: dict[str, Any],
    *,
    finish_attempt: bool,
    force: bool = False,
) -> None:
    """Write per-test ``TestRun`` rows for ``version`` atomically.

    ``finish_attempt=True`` is the initial execution path: the attempt
    must still be ``pending`` and transitions to ``completed``.
    ``finish_attempt=False`` is the P17-02 regrade path: the attempt is
    already terminal, only ``TestRun`` rows pinned to ``version`` are
    written (``update_or_create`` keeps redelivery idempotent), and the
    project's ``results_revision`` still bumps so approvals/exports go
    stale. ``force=True`` (P19-03 test-dispute re-execution) skips the
    coverage short-circuit so an already-covered attempt re-runs under
    the same version; prior outcomes are preserved by the caller in
    request event history before this overwrites them in place.
    Automated regrades never touch attempt state, limits, or
    cooldowns — they never consume student retries (PLAN.md §3).
    """
    snapshot = version.snapshot or {}
    specs = [t for t in (snapshot.get("tests") or []) if isinstance(t, dict)]
    results = {str(t.get("id")): t for t in (response.get("tests") or []) if isinstance(t, dict)}
    resolved = response.get("resolved_requirements")
    resolved_text = resolved if isinstance(resolved, str) else ""
    with transaction.atomic():
        locked = (
            CodeAttempt.objects.select_for_update()
            .select_related("project_version")
            .get(pk=attempt.pk)
        )
        expected = CodeAttempt.State.PENDING if finish_attempt else CodeAttempt.State.COMPLETED
        if locked.state != expected:
            return
        if not finish_attempt and not force and _runs_cover_version(locked, version, specs):
            return  # idempotent redelivery: coverage already persisted
        for spec in specs:
            test_ref = str(spec.get("id"))
            result = results.get(test_ref) or {}
            raw_status = str(result.get("status") or "")
            status = raw_status if raw_status in TestRun.Status.values else TestRun.Status.ERROR
            points = _points_or_none(spec.get("points"))
            score = _test_score(points, status, result)
            details, object_key = _bounded_details(locked, test_ref, result)
            TestRun.objects.update_or_create(
                attempt=locked,
                project_version=version,
                test_ref=test_ref,
                defaults={
                    "name": str(spec.get("name") or "")[:200],
                    "kind": str(spec.get("kind") or "")[:20],
                    "points": points,
                    "status": status,
                    "score": score,
                    "details": details,
                    "output_object_key": object_key,
                },
            )
        update_fields = ["resolved_requirements"]
        if finish_attempt:
            locked.state = CodeAttempt.State.COMPLETED
            locked.finished_at = timezone.now()
            update_fields += ["state", "finished_at"]
        locked.resolved_requirements = resolved_text[:MAX_RESOLVED_REQUIREMENTS_CHARS]
        locked.save(update_fields=update_fields)
        CodeProject.objects.filter(pk=locked.project_id).update(
            results_revision=F("results_revision") + 1
        )


def _runs_cover_version(
    attempt: CodeAttempt, version: ProjectVersion, specs: list[dict[str, Any]] | None = None
) -> bool:
    """Whether ``attempt`` already has a ``TestRun`` for every snapshot test."""
    if specs is None:
        snapshot = version.snapshot if isinstance(version.snapshot, dict) else {}
        specs = [t for t in (snapshot.get("tests") or []) if isinstance(t, dict)]
    test_refs = {str(t.get("id")) for t in specs}
    if not test_refs:
        # A test-less version is trivially covered; manual criteria
        # still gate completeness in the totals.
        return True
    prefetched = getattr(attempt, "_prefetched_objects_cache", {})
    if "runs" in prefetched:
        # Staff attempt triage already prefetches runs for selection/totals.
        # Reusing that cache avoids one coverage query for every retained row
        # immediately after a publish, when most attempts need regrading.
        existing = {
            str(run.test_ref) for run in attempt.runs.all() if run.project_version_id == version.id
        }
    else:
        existing = set(
            TestRun.objects.filter(attempt=attempt, project_version=version).values_list(
                "test_ref", flat=True
            )
        )
    return test_refs <= existing


def _persist_results(attempt: CodeAttempt, response: dict[str, Any]) -> None:
    """Write per-test ``TestRun`` rows and complete the attempt atomically."""
    _persist_version_runs(attempt, attempt.project_version, response, finish_attempt=True)


def _persist_regrade_results(
    attempt: CodeAttempt, version: ProjectVersion, response: dict[str, Any]
) -> None:
    """Persist regrade ``TestRun`` rows under ``version`` without touching
    the completed attempt's state (P17-02)."""
    _persist_version_runs(attempt, version, response, finish_attempt=False)


def run_attempt_item(item: JobItem, job: Job) -> None:
    """Job handler: execute one pending attempt through the runner.

    Idempotent under at-least-once delivery: terminal attempts no-op, and
    the claim lease guarantees only one live worker runs an item. The
    runner call happens with no DB transaction held; all persistence is
    a single short atomic block afterwards. Any unexpected failure is
    classified ``infrastructure`` so the attempt never consumes the
    student's limit — a stranded consuming ``pending`` attempt would.
    """
    attempt = _attempt_from_item(item)
    if attempt is None:
        return
    try:
        attempt.refresh_from_db(fields=["state"])
        if attempt.state != CodeAttempt.State.PENDING:
            return  # completed/failed/cancelled by an earlier delivery
        _execute_attempt(attempt)
    except AttemptRunFailed:
        raise
    except Exception as exc:
        # Last-resort classification for paths the inner handlers do not
        # cover (client construction, contract violations, bugs): the
        # attempt must reach a terminal state or it would stay ``pending``
        # forever — consuming pending attempts count the limit and cooldown.
        kind = CodeAttempt.FailureKind.INFRASTRUCTURE.value
        try:
            _mark_attempt(
                attempt,
                state=CodeAttempt.State.FAILED,
                failure_kind=kind,
                failure_detail=_failure_detail(exc),
            )
        except Exception:
            logger.exception("Could not mark attempt %s failed", attempt.pk)
        raise AttemptRunFailed(kind, str(exc)) from exc


def _execute_attempt(attempt: CodeAttempt) -> None:
    """Run one pending attempt through the runner and persist results."""
    if not _learner_still_eligible(attempt):
        _mark_attempt(
            attempt,
            state=CodeAttempt.State.CANCELLED,
            failure_detail="Learner enrollment link is no longer active.",
        )
        return
    try:
        payload = _build_run_payload(attempt)
    except envbuild.EnvironmentNotReady as exc:
        # ADR 0044: the version's env image is not built (or failed
        # deterministically). Refunded like any dependency failure —
        # ensure_env_build already queued a rebuild for the retry.
        kind = CodeAttempt.FailureKind.DEPENDENCY_RESOLUTION.value
        _mark_attempt(
            attempt,
            state=CodeAttempt.State.FAILED,
            failure_kind=kind,
            failure_detail=_failure_detail(exc),
        )
        raise AttemptRunFailed(kind, str(exc)) from exc
    except RunnerUnavailable as exc:
        kind = CodeAttempt.FailureKind.INFRASTRUCTURE.value
        _mark_attempt(
            attempt,
            state=CodeAttempt.State.FAILED,
            failure_kind=kind,
            failure_detail=_failure_detail(exc),
        )
        envbuild.note_image_unavailable(attempt.project_version, exc)
        raise AttemptRunFailed(kind, str(exc)) from exc
    except Exception as exc:
        # Unexpected payload-build failure (storage, snapshot shape):
        # classify infrastructure so the attempt never consumes the
        # student's limit, then surface the item failure.
        kind = CodeAttempt.FailureKind.INFRASTRUCTURE.value
        _mark_attempt(
            attempt,
            state=CodeAttempt.State.FAILED,
            failure_kind=kind,
            failure_detail=_failure_detail(exc),
        )
        raise AttemptRunFailed(kind, str(exc)) from exc

    client = RunnerClient()
    try:
        response = client.run(payload)
    except RunnerUnavailable as exc:
        kind = CodeAttempt.FailureKind.INFRASTRUCTURE.value
        _mark_attempt(
            attempt,
            state=CodeAttempt.State.FAILED,
            failure_kind=kind,
            failure_detail=_failure_detail(exc),
        )
        envbuild.note_image_unavailable(attempt.project_version, exc)
        raise AttemptRunFailed(kind, str(exc)) from exc
    except RunnerError as exc:
        kind = _map_runner_code(exc.code)
        _mark_attempt(
            attempt,
            state=CodeAttempt.State.FAILED,
            failure_kind=kind,
            failure_detail=_failure_detail(exc),
        )
        raise AttemptRunFailed(kind, str(exc)) from exc
    finally:
        client.close()

    if response.get("status") == "error":
        error = response.get("error") or {}
        code = str(error.get("code") or "")
        message = str(error.get("message") or "runner reported an error")
        kind = _map_runner_code(code)
        _mark_attempt(
            attempt,
            state=CodeAttempt.State.FAILED,
            failure_kind=kind,
            failure_detail=_failure_detail(message),
        )
        raise AttemptRunFailed(kind, message)

    try:
        _persist_results(attempt, response)
    except Exception as exc:
        # Persistence broke after a successful run: classify as
        # infrastructure so the attempt never consumes the student's
        # limit, then surface the item failure for operator visibility.
        kind = CodeAttempt.FailureKind.INFRASTRUCTURE.value
        _mark_attempt(
            attempt,
            state=CodeAttempt.State.FAILED,
            failure_kind=kind,
            failure_detail=_failure_detail(exc),
        )
        raise AttemptRunFailed(kind, str(exc)) from exc
    try:
        _maybe_enqueue_regrade(attempt)
    except Exception:
        # A regrade-enqueue failure must not fail the completed attempt;
        # the next publish or the manual regrade trigger recovers it.
        logger.exception("Regrade enqueue failed for attempt %s", attempt.pk)


def _maybe_enqueue_regrade(attempt: CodeAttempt) -> None:
    """P17-02: regrade when a newer version published mid-execution.

    The attempt ran against its pinned ``project_version``; if the
    project's ``active_version`` has since moved on, those results do
    not count ("only current-version scores count") — enqueue a durable
    regrade so the attempt is re-executed under the current snapshot.
    """
    active_id = (
        CodeProject.objects.filter(pk=attempt.project_id)
        .values_list("active_version_id", flat=True)
        .first()
    )
    if active_id is None or active_id == attempt.project_version_id:
        return
    from apps.projects import regrade

    regrade.enqueue_attempt_regrade(attempt.project_id, attempt.pk)


def _abandon_attempt_items(job: Job, keys: Sequence[str], reason: str) -> None:
    """Terminal-state attempts behind items skipped without running.

    Job cancellation skips pending items; the attempts they point at must
    not linger ``pending`` forever — consuming pending attempts count the
    student's limit/cooldown and identical-content resubmissions dedupe
    onto them. Mark them ``cancelled`` so the learner can submit again.
    """
    attempt_ids: list[int] = []
    for key in keys:
        if not key.startswith(_ITEM_KEY_PREFIX):
            continue
        try:
            attempt_ids.append(int(key[len(_ITEM_KEY_PREFIX) :]))
        except ValueError:
            continue
    if not attempt_ids:
        return
    CodeAttempt.objects.filter(pk__in=attempt_ids, state=CodeAttempt.State.PENDING).update(
        state=CodeAttempt.State.CANCELLED,
        failure_detail=f"Execution {reason} before the attempt ran.",
        finished_at=timezone.now(),
    )


register_job_kind(
    KIND_ATTEMPT_RUN,
    run_attempt_item,
    queue="runner",
    on_abandoned=_abandon_attempt_items,
)


__all__ = [
    "KIND_ATTEMPT_RUN",
    "REFUNDED_FAILURE_KINDS",
    "AttemptRunFailed",
    "PreparedSubmission",
    # P17-02 regrade plumbing (used by apps.projects.regrade).
    "_build_run_payload",
    "_persist_regrade_results",
    "_runs_cover_version",
    "check_eligibility",
    "learner_enrollment_for",
    "prepare_submission",
    "retry_attempt",
    "run_attempt_item",
    "submit_attempt",
]
