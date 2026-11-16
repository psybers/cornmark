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
from django.utils import timezone

from apps.courses.models import Course, CourseMember, CourseMemberRemoval
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import create_job, sanitize_error
from apps.jobs.tasks import JobAborted
from apps.lms.adapter import LMSAuthError, LMSRateLimitError, ensure_point_precision
from apps.lms.models import Assignment, Enrollment, LmsConnection, Student
from apps.lms.registry import adapter_for_connection

KIND_COURSE = "lms.course_metadata"
KIND_CONNECTION = "lms.connection_metadata"
KIND_ROSTER = "lms.roster_sync"
PER_PAGE = 50
MAX_RATE_LIMIT_RETRIES = 4
MAX_BACKOFF_SECONDS = 30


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


register_job_kind(KIND_COURSE, sync_course_metadata)
register_job_kind(KIND_CONNECTION, sync_connection_metadata)
register_job_kind(KIND_ROSTER, sync_course_roster)
