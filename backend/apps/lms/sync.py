"""LMS metadata sync job handlers (P02-03).

Two kinds registered here:

- ``lms.course_metadata`` (course-scoped): paginates the course's
  provider assignments and upserts ``Assignment`` rows. Upserts are
  idempotent and never delete absent records, so partial pagination
  failures and redelivery are retry-safe. Rate limits get bounded
  exponential backoff; cancellation is checked between pages.
- ``lms.connection_metadata`` (connection-scoped): discovers all
  provider courses visible to the connection, creates/updates
  ``Course`` rows, ensures the requester is an instructor member, then
  fans out per-course ``lms.course_metadata`` jobs (deduped, so repeat
  syncs/navigation never create duplicate jobs).
"""

import time
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Count
from django.utils import timezone

from apps.courses.models import Course, CourseMember, CourseMemberRemoval
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import create_job, sanitize_error
from apps.jobs.tasks import JobAborted
from apps.lms.adapter import (
    LMSAuthError,
    LMSProviderError,
    LMSRateLimitError,
    ensure_point_precision,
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
from apps.lms.registry import adapter_for_connection

KIND_COURSE = "lms.course_metadata"
KIND_CONNECTION = "lms.connection_metadata"
KIND_ROSTER = "lms.roster_sync"
KIND_SUBMISSION_IMPORT = "lms.submission_import"
PER_PAGE = 50
MAX_RATE_LIMIT_RETRIES = 4
MAX_BACKOFF_SECONDS = 30

# JobItem key prefix for per-assignment submission import units.
_ASSIGNMENT_ITEM_PREFIX = "assignment:"
# Provider workflow states that represent an actual attempt. "pending"/
# "unsubmitted"/"missing" produce no version; excused attempts are kept
# with the excused flag so eligibility metadata survives.
_SUBMITTED_STATES = {"submitted", "graded"}
_PDF_CONTENT_TYPE = "application/pdf"


def _with_rate_limit_backoff(fn: Any) -> Any:
    delay = 2
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        try:
            return fn()
        except LMSRateLimitError:
            if attempt == MAX_RATE_LIMIT_RETRIES:
                raise
            time.sleep(delay)
            delay = min(delay * 2, MAX_BACKOFF_SECONDS)
    raise AssertionError("unreachable")


def _ensure_not_cancelled(job: Job) -> None:
    if Job.objects.filter(pk=job.pk, status=Job.Status.CANCELLED).exists():
        raise JobAborted()


def _fetch_with_revocation_guard(connection: LmsConnection, fn: Any) -> Any:
    """Run a provider call; a 401/403 marks the connection revoked."""
    try:
        return _with_rate_limit_backoff(fn)
    except LMSAuthError:
        LmsConnection.objects.filter(pk=connection.pk).update(status=LmsConnection.Status.REVOKED)
        raise


def _record_sync_result(course: Course, errors: list[str]) -> None:
    Course.objects.filter(pk=course.pk).update(
        last_sync_at=timezone.now(),
        last_sync_error="; ".join(errors)[:500] if errors else "",
    )


def sync_course_metadata(item: JobItem, job: Job) -> None:
    if job.course_id is None:
        from apps.lms.adapter import LMSProviderError

        raise LMSProviderError("Course metadata job has no course scope.")
    course = Course.objects.select_related("lms_connection").get(pk=job.course_id)
    connection = course.lms_connection
    if connection is None or not course.external_course_id:
        from apps.lms.adapter import LMSProviderError

        raise LMSProviderError("Course is not linked to an LMS connection.")
    adapter = adapter_for_connection(connection)
    errors: list[str] = []
    page = 1
    while True:
        _ensure_not_cancelled(job)
        result = _fetch_with_revocation_guard(
            connection,
            lambda page=page: adapter.list_assignments(
                course.external_course_id, page=page, per_page=PER_PAGE
            ),
        )
        for provider_assignment in result.items:
            try:
                ensure_point_precision(provider_assignment.points_possible)
                Assignment.objects.update_or_create(
                    course=course,
                    external_assignment_id=provider_assignment.provider_assignment_id,
                    defaults={
                        "name": provider_assignment.name,
                        "points_possible": provider_assignment.points_possible,
                        "published": provider_assignment.published,
                    },
                )
            except Exception as exc:  # per-record failure is data, not crash
                errors.append(sanitize_error(exc))
        if result.next_page is None:
            break
        page = result.next_page
    _record_sync_result(course, errors)
    if errors:
        JobItem.objects.filter(pk=item.pk).update(error="; ".join(errors)[:500])


_PROVIDER_ROLE_MAP = {
    "teacher": CourseMember.Role.INSTRUCTOR,
    "ta": CourseMember.Role.TA,
}


def _owner_course_role(
    adapter: Any, connection: LmsConnection, provider_user_id: str, course_id: str
) -> str | None:
    """Return the owner's provider-verified role on a course, or None.

    Scans the course roster for the connection owner's enrollment — the
    provider is authoritative for whether they teach or merely assist.
    """
    page = 1
    while True:
        result = _fetch_with_revocation_guard(
            connection,
            lambda page=page: adapter.list_roster(course_id, page=page, per_page=PER_PAGE),
        )
        for user in result.items:
            if user.provider_user_id == provider_user_id:
                role: str = user.role
                return role
        if result.next_page is None:
            return None
        page = result.next_page


def _find_course(connection: LmsConnection, external_id: str) -> Course | None:
    """Institution-scoped lookup: dedup is by provider identity, not by
    connection, so two instructors syncing the same provider course share
    one Gradely course (PLAN.md)."""
    return Course.objects.filter(
        lms_provider=connection.provider,
        lms_institution=connection.base_url,
        external_course_id=external_id,
    ).first()


def _create_course(connection: LmsConnection, provider_course: Any) -> Course:
    """Create the course under this connection as designated sync
    connection. Only called for provider-verified instructors — importing
    a course requires an instructor connection (PLAN.md), and a later
    connection never silently replaces an existing designation."""
    try:
        return Course.objects.create(
            name=provider_course.name,
            lms_connection=connection,
            external_course_id=provider_course.provider_course_id,
            lms_provider=connection.provider,
            lms_institution=connection.base_url,
        )
    except IntegrityError:
        # Concurrent sync created it first; the unique constraint won.
        course = _find_course(connection, provider_course.provider_course_id)
        if course is None:
            raise
        return course


def sync_connection_metadata(item: JobItem, job: Job) -> None:
    connection = job.lms_connection
    if connection is None:
        from apps.lms.adapter import LMSProviderError

        raise LMSProviderError("Connection-scoped job has no LMS connection.")
    adapter = adapter_for_connection(connection)
    actor = job.requested_by
    provider_user_id = _fetch_with_revocation_guard(connection, adapter.get_self).provider_user_id
    errors: list[str] = []
    page = 1
    while True:
        _ensure_not_cancelled(job)
        result = _fetch_with_revocation_guard(
            connection,
            lambda page=page: adapter.list_courses(page=page, per_page=PER_PAGE),
        )
        for provider_course in result.items:
            _ensure_not_cancelled(job)
            try:
                member_role = (
                    _PROVIDER_ROLE_MAP.get(
                        _owner_course_role(
                            adapter,
                            connection,
                            provider_user_id,
                            provider_course.provider_course_id,
                        )
                        or ""
                    )
                    if actor is not None
                    else None
                )
                course = _find_course(connection, provider_course.provider_course_id)
                if course is None:
                    # Importing a course requires an instructor connection —
                    # a TA-visible or unverified course is not created and
                    # this connection never becomes its designated sync
                    # connection (PLAN.md).
                    if member_role != CourseMember.Role.INSTRUCTOR:
                        continue
                    course = _create_course(connection, provider_course)
                # Course mutations (name, sync freshness) require a
                # provider-verified instructor — a TA or unverified sync must
                # not alter shared course metadata or make cached data look
                # fresh (PLAN.md authorization rules).
                if member_role == CourseMember.Role.INSTRUCTOR:
                    if course.name != provider_course.name:
                        Course.objects.filter(pk=course.pk).update(name=provider_course.name)
                    Course.objects.filter(pk=course.pk).update(
                        last_sync_at=timezone.now(), last_sync_error=""
                    )
                # An instructor's explicit removal is preserved: sync must
                # not silently re-grant access (PLAN.md). Only an explicit
                # in-app re-add clears the tombstone.
                explicitly_removed = (
                    actor is not None
                    and CourseMemberRemoval.objects.filter(course=course, user=actor).exists()
                )
                # Only provider-verified staff get membership; an instructor
                # membership is never assumed. Existing memberships are left
                # alone — in-app role management wins after first sync.
                if member_role is not None and not explicitly_removed:
                    CourseMember.objects.get_or_create(
                        course=course,
                        user=actor,
                        defaults={"role": member_role},
                    )
                # Assignment and roster sync require instructor membership
                # (API + worker authorization), so only fan out for verified
                # instructors.
                if member_role == CourseMember.Role.INSTRUCTOR and not explicitly_removed:
                    create_job(kind=KIND_COURSE, actor=actor, course=course)
                    create_job(kind=KIND_ROSTER, actor=actor, course=course)
            except Exception as exc:  # per-course failure is data, not crash
                errors.append(sanitize_error(exc))
        if result.next_page is None:
            break
        page = result.next_page
    if errors:
        JobItem.objects.filter(pk=item.pk).update(error="; ".join(errors)[:500])


def sync_course_roster(item: JobItem, job: Job) -> None:
    """Sync the course roster into Student/Enrollment cache (P02-04).

    The full roster is fetched across all pages *before* any write, so a
    partial pagination failure leaves prior data untouched — reconciliation
    (marking absent enrollments inactive) only runs after a successful full
    sync. Upserts are idempotent; identity-field or state changes set
    ``Enrollment.needs_review`` for instructor review. Learner records never
    create login users. Empty rosters are valid and reconcile everyone out.
    """
    if job.course_id is None:
        from apps.lms.adapter import LMSProviderError

        raise LMSProviderError("Roster sync job has no course scope.")
    course = Course.objects.select_related("lms_connection").get(pk=job.course_id)
    connection = course.lms_connection
    if connection is None or not course.external_course_id:
        from apps.lms.adapter import LMSProviderError

        raise LMSProviderError("Course is not linked to an LMS connection.")
    adapter = adapter_for_connection(connection)

    # Phase 1: fetch every roster page first — no writes until complete.
    roster: dict[str, Any] = {}
    page = 1
    while True:
        _ensure_not_cancelled(job)
        result = _fetch_with_revocation_guard(
            connection,
            lambda page=page: adapter.list_roster(
                course.external_course_id, page=page, per_page=PER_PAGE
            ),
        )
        for provider_user in result.items:
            if provider_user.role == "student":
                roster[provider_user.provider_user_id[:255]] = provider_user
        if result.next_page is None:
            break
        page = result.next_page

    # Phase 2: apply upserts + reconcile atomically.
    now = timezone.now()
    with transaction.atomic():
        for provider_user in roster.values():
            student, created = Student.objects.get_or_create(
                connection=connection,
                provider_user_id=provider_user.provider_user_id[:255],
                defaults={
                    "name": provider_user.name[:255],
                    "sis_user_id": (provider_user.sis_user_id or "")[:255] or None,
                    "login_id": (provider_user.login_id or "")[:255] or None,
                },
            )
            identity_changed = False
            if not created:
                identity_changed = (
                    student.name != provider_user.name[:255]
                    or (student.sis_user_id or "")
                    != ((provider_user.sis_user_id or "")[:255] or "")
                    or (student.login_id or "") != ((provider_user.login_id or "")[:255] or "")
                )
                if identity_changed:
                    Student.objects.filter(pk=student.pk).update(
                        name=provider_user.name[:255],
                        sis_user_id=(provider_user.sis_user_id or "")[:255] or None,
                        login_id=(provider_user.login_id or "")[:255] or None,
                    )
                    # Student identity is shared across this connection's
                    # courses; flag every enrollment so other courses' rosters
                    # surface the change even though their sync already ran.
                    Enrollment.objects.filter(student=student).update(needs_review=True)
            enrollment, _ecreated = Enrollment.objects.get_or_create(
                course=course,
                student=student,
                defaults={"state": Enrollment.State.ACTIVE, "last_synced_at": now},
            )
            updates: dict[str, Any] = {"last_synced_at": now}
            if enrollment.state != Enrollment.State.ACTIVE:
                updates["state"] = Enrollment.State.ACTIVE
                updates["needs_review"] = True
            if identity_changed:
                updates["needs_review"] = True
            Enrollment.objects.filter(pk=enrollment.pk).update(**updates)
        # Reconcile only this connection's students: active enrollments
        # absent from the full roster become inactive and flagged.
        Enrollment.objects.filter(
            course=course,
            state=Enrollment.State.ACTIVE,
            student__connection=connection,
        ).exclude(student__provider_user_id__in=roster.keys()).update(
            state=Enrollment.State.INACTIVE, needs_review=True
        )
        # Roster freshness is tracked separately — assignment-metadata
        # last_sync_at/last_sync_error must not be refreshed or cleared by
        # a roster sync.
        Course.objects.filter(pk=course.pk).update(last_roster_sync_at=now)


# --- submission import (P02-05) ---------------------------------------------


def _submission_import_item_keys(
    course: Course | None, lms_connection: LmsConnection | None
) -> list[str]:
    """One JobItem per synced Assignment in the course."""
    assert course is not None
    return [
        f"{_ASSIGNMENT_ITEM_PREFIX}{a.pk}"
        for a in Assignment.objects.filter(course=course).order_by("pk")
    ]


def _assignment_pk_from_item_key(key: str) -> int | None:
    if not key.startswith(_ASSIGNMENT_ITEM_PREFIX):
        return None
    try:
        return int(key[len(_ASSIGNMENT_ITEM_PREFIX) :])
    except ValueError:
        return None


def _is_pdf(content_type: str) -> bool:
    return content_type.strip().lower() == _PDF_CONTENT_TYPE


def _import_provider_file(version: SubmissionVersion, provider_file: Any, position: int) -> None:
    """Upsert the ordered file record for one attempt.

    Bytes are not downloaded in this slice (P02-06 owns caching, PDF
    validation, checksums, and serving), so ``object_key``/``sha256``
    stay null and PDF files are PENDING. Non-PDF attachments are
    UNSUPPORTED and are never downloaded. ``status`` is set once at
    creation and never changed by re-import — it records our pipeline
    state, not provider metadata, so a refreshed content type cannot
    downgrade an already-imported or failed file. Re-imports refresh
    mutable provider metadata only and never clear stored
    object/checksum fields.
    """
    unsupported = not _is_pdf(provider_file.content_type)
    submission_file, created = SubmissionFile.objects.get_or_create(
        version=version,
        provider_file_id=provider_file.provider_file_id[:255],
        defaults={
            "position": position,
            "filename": provider_file.filename[:255],
            "content_type": provider_file.content_type[:255],
            "size_bytes": provider_file.size_bytes,
            "status": (
                SubmissionFile.Status.UNSUPPORTED if unsupported else SubmissionFile.Status.PENDING
            ),
        },
    )
    if created:
        return
    SubmissionFile.objects.filter(pk=submission_file.pk).update(
        position=position,
        filename=provider_file.filename[:255],
        content_type=provider_file.content_type[:255],
        size_bytes=provider_file.size_bytes,
    )


def _mark_import_error(
    submission: Submission,
    exc: BaseException,
    errors: list[str],
    failed_submissions: set[int],
) -> None:
    """Record a sanitized per-submission failure without touching history."""
    message = sanitize_error(exc)[:500]
    errors.append(message)
    failed_submissions.add(submission.pk)
    Submission.objects.filter(pk=submission.pk).update(import_error=message)


def _import_provider_submission(
    provider_submission: Any,
    *,
    assignment: Assignment,
    students: dict[str, Student],
    enrollments: dict[int, Enrollment],
    errors: list[str],
    failed_submissions: set[int],
) -> None:
    """Upsert one provider attempt record into Submission/Version/File.

    Expected per-record problems (unknown roster user, point precision,
    attempt-number conflict) are recorded as data errors; unexpected
    failures propagate so the whole item rolls back and retries.
    """
    student = students.get(provider_submission.user_id[:255])
    enrollment = enrollments.get(student.pk) if student is not None else None
    if enrollment is None:
        errors.append(
            "submission "
            f"{provider_submission.provider_submission_id[:64]}: "
            "no course enrollment for provider user."
        )
        return
    submission, _created = Submission.objects.get_or_create(
        assignment=assignment,
        enrollment=enrollment,
        defaults={"state": Submission.State.MISSING},
    )
    excused = provider_submission.excused or provider_submission.workflow_state == "excused"
    has_attempt = provider_submission.workflow_state in _SUBMITTED_STATES or excused
    if not has_attempt:
        # pending/unsubmitted/missing: no attempt to store; the missing
        # reconciliation below owns the logical state.
        return
    try:
        score = (
            ensure_point_precision(provider_submission.score)
            if provider_submission.score is not None
            else None
        )
    except LMSProviderError as exc:
        _mark_import_error(submission, exc, errors, failed_submissions)
        return
    provider_submission_id = provider_submission.provider_submission_id[:255]
    version = SubmissionVersion.objects.filter(
        submission=submission, provider_submission_id=provider_submission_id
    ).first()
    if version is None:
        conflicting = submission.versions.filter(attempt=provider_submission.attempt).exists()
        if conflicting:
            _mark_import_error(
                submission,
                LMSProviderError(
                    f"Attempt {provider_submission.attempt} conflicts with a "
                    "different provider submission ID."
                ),
                errors,
                failed_submissions,
            )
            return
        try:
            version = SubmissionVersion.objects.create(
                submission=submission,
                attempt=provider_submission.attempt,
                source_type=SubmissionVersion.SourceType.CANVAS,
                provider_submission_id=provider_submission_id,
                submitted_at=provider_submission.submitted_at,
                score=score,
                excused=excused,
            )
        except IntegrityError:
            # A concurrent import won the race; re-read the winner.
            version = SubmissionVersion.objects.get(
                submission=submission, provider_submission_id=provider_submission_id
            )
    else:
        # A known provider submission ID must keep its attempt number —
        # attempts are immutable history, so a changed attempt is a
        # per-record conflict, not an update.
        if version.attempt != provider_submission.attempt:
            _mark_import_error(
                submission,
                LMSProviderError(
                    f"Provider submission {provider_submission_id[:64]} changed "
                    f"attempt from {version.attempt} to {provider_submission.attempt}."
                ),
                errors,
                failed_submissions,
            )
            return
        # Attempts are immutable, but provider metadata can arrive late
        # (e.g. score appears when the submission is graded). Refresh
        # mutable fields only — files and history are never rewritten.
        updates: dict[str, Any] = {}
        if version.score != score:
            updates["score"] = score
        if version.excused != excused:
            updates["excused"] = excused
        if version.submitted_at != provider_submission.submitted_at:
            updates["submitted_at"] = provider_submission.submitted_at
        if updates:
            SubmissionVersion.objects.filter(pk=version.pk).update(**updates)
    for position, provider_file in enumerate(provider_submission.files):
        _import_provider_file(version, provider_file, position)
    # Only upgrade missing → submitted; an instructor EXCLUDED record is
    # never silently reopened by an import.
    if submission.state == Submission.State.MISSING:
        Submission.objects.filter(pk=submission.pk).update(state=Submission.State.SUBMITTED)


def sync_submission_import(item: JobItem, job: Job) -> None:
    """Import Canvas submission attempts for one assignment (P02-05).

    All provider submission pages are fetched before any write so a
    partial pagination failure leaves prior data untouched. Upserts are
    idempotent: repeated imports create no duplicates, preserve attempt
    history, and keep ordered attachment records with provider
    identities, statuses, and (once P02-06 caches bytes) checksums.
    """
    if job.course_id is None:
        raise LMSProviderError("Submission import job has no course scope.")
    course = Course.objects.select_related("lms_connection").get(pk=job.course_id)
    connection = course.lms_connection
    if connection is None or not course.external_course_id:
        raise LMSProviderError("Course is not linked to an LMS connection.")
    assignment_pk = _assignment_pk_from_item_key(item.key)
    if assignment_pk is None:
        raise LMSProviderError("Unrecognized submission-import item key.")
    assignment = Assignment.objects.filter(pk=assignment_pk, course=course).first()
    if assignment is None:
        # Assignment removed after job creation — nothing to import.
        return
    adapter = adapter_for_connection(connection)

    # Phase 1: fetch every submission page before writing anything.
    provider_submissions: list[Any] = []
    page = 1
    while True:
        _ensure_not_cancelled(job)
        result = _fetch_with_revocation_guard(
            connection,
            lambda page=page: adapter.list_submissions(
                course.external_course_id,
                assignment.external_assignment_id,
                page=page,
                per_page=PER_PAGE,
            ),
        )
        provider_submissions.extend(result.items)
        if result.next_page is None:
            break
        page = result.next_page

    students = {s.provider_user_id: s for s in Student.objects.filter(connection=connection)}
    enrollments = {
        e.student_id: e
        for e in Enrollment.objects.filter(course=course, student__connection=connection)
    }
    errors: list[str] = []
    failed_submissions: set[int] = set()
    with transaction.atomic():
        for provider_submission in provider_submissions:
            _ensure_not_cancelled(job)
            _import_provider_submission(
                provider_submission,
                assignment=assignment,
                students=students,
                enrollments=enrollments,
                errors=errors,
                failed_submissions=failed_submissions,
            )
        # Missing reconciliation runs only after a complete fetch: every
        # active enrollment without a submission record is missing work.
        # Inactive enrollments are not expected to submit and get no row.
        existing_enrollments = set(
            Submission.objects.filter(assignment=assignment).values_list("enrollment_id", flat=True)
        )
        for enrollment in Enrollment.objects.filter(course=course, state=Enrollment.State.ACTIVE):
            if enrollment.pk not in existing_enrollments:
                Submission.objects.create(
                    assignment=assignment,
                    enrollment=enrollment,
                    state=Submission.State.MISSING,
                )
        # A newer attempt alongside preserved history means the active
        # attempt change awaits instructor acknowledgment (P06 owns the
        # clearing flow); flag it once and never auto-clear.
        (
            Submission.objects.filter(assignment=assignment)
            .annotate(version_count=Count("versions"))
            .filter(version_count__gt=1, pending_replacement=False)
            .update(pending_replacement=True)
        )
        # Clear stale import errors only for submissions that had no
        # failure in this complete run — a partial failure stays visible.
        Submission.objects.filter(assignment=assignment, import_error__isnull=False).exclude(
            pk__in=failed_submissions
        ).update(import_error=None)
    if errors:
        JobItem.objects.filter(pk=item.pk).update(error="; ".join(errors)[:500])


register_job_kind(KIND_COURSE, sync_course_metadata)
register_job_kind(KIND_CONNECTION, sync_connection_metadata)
register_job_kind(KIND_ROSTER, sync_course_roster)
register_job_kind(
    KIND_SUBMISSION_IMPORT, sync_submission_import, item_keys=_submission_import_item_keys
)
