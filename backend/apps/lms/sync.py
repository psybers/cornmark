"""LMS sync/import job handlers (P02-03 through P02-06).

Registered kinds:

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
- ``lms.roster_sync`` (course-scoped): full-fetch-then-write roster
  import into ``Student``/``Enrollment`` with reconciliation.
- ``lms.submission_import`` (course-scoped, one item per assignment):
  imports provider submission attempts into ``Submission``/
  ``SubmissionVersion``/``SubmissionFile`` records, then fans out a
  deduped ``lms.file_import`` job for pending files.
- ``lms.file_import`` (course-scoped, one item per assignment with
  pending files): downloads bytes via ``get_file``, validates PDFs
  (signature/limits/encryption/corruption), caches them under
  ``PRIVATE_FILE_ROOT`` with immutable checksums, and marks explicit
  failed/pending states (P02-06, ADR 0018).
"""

import hashlib
import time
from dataclasses import replace
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Max
from django.utils import timezone

from apps.courses import services as course_services
from apps.courses.models import (
    Course,
    CourseMember,
    CourseMemberRemoval,
    parse_term_name,
)
from apps.jobs.models import Job, JobItem
from apps.jobs.registry import register_job_kind
from apps.jobs.services import create_job, sanitize_error
from apps.jobs.tasks import JobAborted
from apps.lms.adapter import (
    LMSAuthError,
    LMSFileTooLargeError,
    LMSNotFoundError,
    LMSProviderError,
    LMSRateLimitError,
    ProviderRole,
    ProviderUser,
    ensure_point_precision,
)
from apps.lms.models import (
    Assignment,
    Enrollment,
    LmsConnection,
    StaffEnrollment,
    Student,
    Submission,
    SubmissionFile,
    SubmissionVersion,
)
from apps.lms.pdf import PdfValidationError, validate_pdf_bytes
from apps.lms.registry import adapter_for_connection
from apps.lms.roster_review import (
    append_review_changes_to_enrollments,
    review_change,
    update_enrollment_review_state,
)
from apps.projects.sync_prompts import record_assignment_changes
from apps.quizzes.sync_prompts import (
    record_assignment_changes as record_quiz_assignment_changes,
)
from apps.storage import default_store

KIND_COURSE = "lms.course_metadata"
KIND_CONNECTION = "lms.connection_metadata"
KIND_ROSTER = "lms.roster_sync"
KIND_SUBMISSION_IMPORT = "lms.submission_import"
KIND_FILE_IMPORT = "lms.file_import"
PER_PAGE = 50
MAX_RATE_LIMIT_RETRIES = 4
MAX_BACKOFF_SECONDS = 30
# Provider Retry-After guidance is honored but bounded so a hostile or
# buggy value cannot park a sync worker indefinitely.
MAX_PROVIDER_WAIT_SECONDS = 120.0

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
        except LMSRateLimitError as exc:
            if attempt == MAX_RATE_LIMIT_RETRIES:
                raise
            # Honor the provider's Retry-After when it sent one
            # (PLAN.md: respect provider throttling); otherwise fall
            # back to bounded exponential backoff.
            wait = exc.retry_after if exc.retry_after is not None else float(delay)
            time.sleep(min(max(wait, 0.0), MAX_PROVIDER_WAIT_SECONDS))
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
    page: int | str = 1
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
                # Capture pre-update values so code-project sync prompts can
                # tell which provider fields actually changed (ADR 0075).
                existing = Assignment.objects.filter(
                    course=course,
                    external_assignment_id=provider_assignment.provider_assignment_id,
                ).first()
                changed: dict[str, Any] = {}
                if existing is not None:
                    for attr, provider_value in (
                        ("points_possible", provider_assignment.points_possible),
                        ("unlock_at", provider_assignment.unlock_at),
                        ("due_at", provider_assignment.due_at),
                    ):
                        previous = getattr(existing, attr)
                        if previous != provider_value:
                            changed[attr] = previous
                # Upsert and prompt recording commit together: if prompt
                # recording failed after the row update, the next sync would
                # see no diff and the change would never be surfaced.
                with transaction.atomic():
                    assignment, _created = Assignment.objects.update_or_create(
                        course=course,
                        external_assignment_id=provider_assignment.provider_assignment_id,
                        defaults={
                            "name": provider_assignment.name,
                            "points_possible": provider_assignment.points_possible,
                            "published": provider_assignment.published,
                            "unlock_at": provider_assignment.unlock_at,
                            "due_at": provider_assignment.due_at,
                        },
                    )
                    if changed:
                        record_assignment_changes(
                            assignment=assignment,
                            provider_assignment=provider_assignment,
                            changed_fields=changed,
                        )
                        record_quiz_assignment_changes(
                            assignment=assignment,
                            provider_assignment=provider_assignment,
                            changed_fields=changed,
                        )
            except Exception as exc:  # per-record failure is data, not crash
                errors.append(sanitize_error(exc))
        if result.next_page is None:
            break
        page = result.next_page
    _record_sync_result(course, errors)
    if errors:
        JobItem.objects.filter(pk=item.pk).update(error="; ".join(errors)[:500])


# Normalized provider staff roles → course membership roles. Learner
# (``student``) and unmodeled (``other``) provider roles never produce
# membership (PLAN.md: learners are not login users).
_MEMBER_ROLE_MAP: dict[ProviderRole, CourseMember.Role] = {
    "instructor": CourseMember.Role.INSTRUCTOR,
    "ta": CourseMember.Role.TA,
}


def _owner_course_role(
    adapter: Any, connection: LmsConnection, provider_user_id: str, course_id: str
) -> ProviderRole | None:
    """Return the owner's normalized provider role on a course, or None.

    Scans the course roster for the connection owner's enrollment — the
    provider is authoritative for whether they teach or merely assist.
    Roles arrive already normalized (``ProviderRole``); only staff roles
    map onto ``CourseMember.Role``.
    """
    page: int | str = 1
    while True:
        result = _fetch_with_revocation_guard(
            connection,
            lambda page=page: adapter.list_roster(course_id, page=page, per_page=PER_PAGE),
        )
        for user in result.items:
            if user.provider_user_id == provider_user_id:
                role: ProviderRole = user.role
                return role
        if result.next_page is None:
            return None
        page = result.next_page


def _find_course(connection: LmsConnection, external_id: str) -> Course | None:
    """Institution-scoped lookup: dedup is by provider identity, not by
    connection, so two instructors syncing the same provider course share
    one CornMark course (PLAN.md)."""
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
    term, year = parse_term_name(provider_course.term_name)
    try:
        return Course.objects.create(
            name=provider_course.name,
            lms_connection=connection,
            external_course_id=provider_course.provider_course_id,
            lms_provider=connection.provider,
            lms_institution=connection.base_url,
            lms_time_zone=provider_course.time_zone,
            lms_description=provider_course.description or "",
            lms_term=term,
            lms_year=year,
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
    page: int | str = 1
    while True:
        _ensure_not_cancelled(job)
        result = _fetch_with_revocation_guard(
            connection,
            lambda page=page: adapter.list_courses(page=page, per_page=PER_PAGE),
        )
        for provider_course in result.items:
            _ensure_not_cancelled(job)
            try:
                owner_role = (
                    _owner_course_role(
                        adapter,
                        connection,
                        provider_user_id,
                        provider_course.provider_course_id,
                    )
                    if actor is not None
                    else None
                )
                member_role = _MEMBER_ROLE_MAP.get(owner_role) if owner_role else None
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
                    # Only the LMS-sourced defaults (``lms_*``/``name``)
                    # are refreshed — instructor settings overrides are
                    # never touched by sync.
                    term, year = parse_term_name(provider_course.term_name)
                    updates: dict[str, Any] = {}
                    if course.name != provider_course.name:
                        updates["name"] = provider_course.name
                    if course.lms_time_zone != provider_course.time_zone:
                        updates["lms_time_zone"] = provider_course.time_zone
                    lms_description = provider_course.description or ""
                    if course.lms_description != lms_description:
                        updates["lms_description"] = lms_description
                    if course.lms_term != term:
                        updates["lms_term"] = term
                    if course.lms_year != year:
                        updates["lms_year"] = year
                    if updates:
                        Course.objects.filter(pk=course.pk).update(**updates)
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
    LmsConnection.objects.filter(pk=connection.pk).update(last_synced_at=timezone.now())
    if errors:
        JobItem.objects.filter(pk=item.pk).update(error="; ".join(errors)[:500])


def _select_locked_roster_student(
    connection: LmsConnection, provider_user_id: str
) -> Student | None:
    return (
        Student.objects.select_for_update()
        .filter(connection=connection, provider_user_id=provider_user_id)
        .first()
    )


def _get_or_create_locked_roster_student(
    connection: LmsConnection, provider_user: ProviderUser
) -> tuple[Student, bool]:
    """Return the provider student with its row lock held, creating it if absent.

    Roster deletion can remove an orphaned shared ``Student``. Locking the row
    before the enrollment write means a deletion either waits until this sync's
    enrollment exists or commits first, in which case sync re-creates the
    provider-backed identity as the re-import documented by ADR 0131.
    """
    provider_user_id = provider_user.provider_user_id[:255]
    student = _select_locked_roster_student(connection, provider_user_id)
    if student is not None:
        return student, False
    defaults = {
        "name": provider_user.name[:255],
        "sis_user_id": (provider_user.sis_user_id or "")[:255] or None,
        "login_id": (provider_user.login_id or "")[:255] or None,
    }
    try:
        # Nested atomic is a savepoint: an insert racing another sync can be
        # retried as a locked select without aborting the outer roster write.
        with transaction.atomic():
            return (
                Student.objects.create(
                    connection=connection,
                    provider_user_id=provider_user_id,
                    **defaults,
                ),
                True,
            )
    except IntegrityError:
        student = _select_locked_roster_student(connection, provider_user_id)
        if student is None:
            raise
        return student, False


def sync_course_roster(item: JobItem, job: Job) -> None:
    """Sync the course roster into Student/Enrollment cache (P02-04).

    The full roster is fetched across all pages *before* any write, so a
    partial pagination failure leaves prior data untouched — reconciliation
    (marking absent enrollments inactive) only runs after a successful full
    sync. Upserts are idempotent; identity-field or state changes set
    ``Enrollment.needs_review`` for instructor review. Learner records never
    create login users. Explicit provider observer roles are the ADR 0137/0143
    exception: when their login ID is a valid email, synchronization reuses
    or creates a passwordless login account and an untargeted read-only
    observer grant; course instructors separately select observable students.
    Provider-reported instructor/TA rows are cached as
    ``StaffEnrollment`` for the roster page — provider roster state only,
    never login users or ``CourseMember`` rows. Empty rosters are valid and
    reconcile everyone out.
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
    staff: dict[str, Any] = {}
    observers: dict[str, Any] = {}
    page: int | str = 1
    while True:
        _ensure_not_cancelled(job)
        result = _fetch_with_revocation_guard(
            connection,
            lambda page=page: adapter.list_roster(
                course.external_course_id, page=page, per_page=PER_PAGE
            ),
        )
        for provider_user in result.items:
            if provider_user.is_observer:
                observers[provider_user.provider_user_id[:255]] = provider_user
            if provider_user.role == "student":
                key = provider_user.provider_user_id[:255]
                existing_user = roster.get(key)
                if existing_user is not None:
                    # A user can appear on multiple roster pages (one row
                    # per section enrollment); union their sections so the
                    # last write doesn't drop earlier pages' labels.
                    # ``None`` (provider reports no sections) stays None
                    # unless another page reported some. Other fields keep
                    # the previous last-page-wins behavior.
                    if existing_user.sections is None and provider_user.sections is None:
                        merged_sections = None
                    else:
                        merged_sections = tuple(
                            dict.fromkeys(
                                (
                                    *(existing_user.sections or ()),
                                    *(provider_user.sections or ()),
                                )
                            )
                        )
                    provider_user = replace(provider_user, sections=merged_sections)
                roster[key] = provider_user
            elif provider_user.role in _MEMBER_ROLE_MAP:
                staff[provider_user.provider_user_id[:255]] = provider_user
        if result.next_page is None:
            break
        page = result.next_page
    # Staff wins if a provider reports the same user id under both a
    # learner and a staff enrollment across pages.
    for provider_user_id in staff:
        roster.pop(provider_user_id, None)

    # Phase 2: apply upserts + reconcile atomically. Lock the course before
    # touching any roster child rows: roster edit/delete mutations use that
    # same parent-first order, so taking the lock here prevents row/course
    # lock-order inversion deadlocks (ADR 0131 follow-up).
    now = timezone.now()
    with transaction.atomic():
        Course.objects.select_for_update().get(pk=course.pk)
        absent_enrollments = list(
            Enrollment.objects.select_related("student")
            .filter(
                course=course,
                state=Enrollment.State.ACTIVE,
                student__connection=connection,
            )
            .exclude(student__provider_user_id__in=roster.keys())
            .order_by("student__provider_user_id", "pk")
        )
        absent_provider_ids = {
            enrollment.student.provider_user_id for enrollment in absent_enrollments
        }
        # Provider students can be shared with other courses synchronizing at
        # the same time. Lock the union of present and reconciled students in
        # provider-id order before touching any enrollment rows. Reconciliation
        # must not become a multi-row enrollment update that acquires those
        # child locks in database order: identity propagation can update the
        # same shared students' enrollments in another course.
        students_by_provider_id: dict[str, Student] = {}
        created_provider_ids: set[str] = set()
        for provider_user_id in sorted(set(roster) | absent_provider_ids):
            provider_user = roster.get(provider_user_id)
            if provider_user is None:
                student = _select_locked_roster_student(connection, provider_user_id)
                if student is None:
                    raise Student.DoesNotExist("Roster student disappeared during sync.")
                created = False
            else:
                student, created = _get_or_create_locked_roster_student(connection, provider_user)
            students_by_provider_id[provider_user_id] = student
            if created:
                created_provider_ids.add(provider_user_id)

        for provider_user_id in sorted(roster):
            provider_user = roster[provider_user_id]
            student = students_by_provider_id[provider_user_id]
            created = provider_user_id in created_provider_ids
            identity_changes = []
            if not created:
                new_name = provider_user.name[:255]
                new_sis_user_id = (provider_user.sis_user_id or "")[:255] or None
                new_login_id = (provider_user.login_id or "")[:255] or None
                identity_changes = [
                    change
                    for change in (
                        review_change("name", student.name, new_name),
                        review_change("sis_user_id", student.sis_user_id, new_sis_user_id),
                        review_change("login_id", student.login_id, new_login_id),
                    )
                    if change is not None
                ]
                if identity_changes:
                    Student.objects.filter(pk=student.pk).update(
                        name=new_name,
                        sis_user_id=new_sis_user_id,
                        login_id=new_login_id,
                    )
            # ``sections is None`` means the provider doesn't report
            # sections (e.g. LTI/NRPS) — never clear a section an LTI
            # launch claim may have set (ADR 0103).
            section_text = (
                ", ".join(provider_user.sections)[:255]
                if provider_user.sections is not None
                else None
            )
            enrollment, _ecreated = Enrollment.objects.get_or_create(
                course=course,
                student=student,
                defaults={
                    "state": Enrollment.State.ACTIVE,
                    "last_synced_at": now,
                    "section": section_text or "",
                },
            )
            updates: dict[str, Any] = {"last_synced_at": now}
            changes = list(identity_changes)
            if enrollment.state != Enrollment.State.ACTIVE:
                updates["state"] = Enrollment.State.ACTIVE
                state_change = review_change("state", enrollment.state, Enrollment.State.ACTIVE)
                if state_change is not None:
                    changes.append(state_change)
            if section_text is not None and enrollment.section != section_text:
                updates["section"] = section_text
                section_change = review_change("section", enrollment.section, section_text)
                if section_change is not None:
                    changes.append(section_change)
            update_enrollment_review_state(
                enrollment_id=enrollment.pk,
                updates=updates,
                changes=changes,
            )
            if identity_changes:
                # Student identity is shared across this connection's
                # courses; flag every other enrollment so other courses'
                # rosters surface the change even though their sync already ran.
                other_ids = list(
                    Enrollment.objects.filter(student=student)
                    .exclude(pk=enrollment.pk)
                    .order_by("course_id", "pk")
                    .values_list("pk", flat=True)
                )
                append_review_changes_to_enrollments(
                    enrollment_ids=other_ids,
                    changes=identity_changes,
                )
        # Reconcile only this connection's students: active enrollments
        # absent from the full roster become inactive and flagged. Rows are
        # updated in the deterministic order fetched above so each can carry
        # its accumulated review evidence without a bulk overwrite.
        for enrollment in absent_enrollments:
            state_change = review_change("state", enrollment.state, Enrollment.State.INACTIVE)
            update_enrollment_review_state(
                enrollment_id=enrollment.pk,
                updates={"state": Enrollment.State.INACTIVE},
                changes=[state_change] if state_change is not None else [],
            )
        # Provider staff rows mirror the same full-fetch-then-write
        # discipline: upsert every reported instructor/TA, then mark
        # active rows absent from the roster inactive.
        for provider_user in staff.values():
            StaffEnrollment.objects.update_or_create(
                course=course,
                connection=connection,
                provider_user_id=provider_user.provider_user_id[:255],
                defaults={
                    "name": provider_user.name[:255],
                    "sis_user_id": (provider_user.sis_user_id or "")[:255] or None,
                    "login_id": (provider_user.login_id or "")[:255] or None,
                    "role": provider_user.role,
                    "state": StaffEnrollment.State.ACTIVE,
                    "last_synced_at": now,
                },
            )
        StaffEnrollment.objects.filter(
            course=course,
            connection=connection,
            state=StaffEnrollment.State.ACTIVE,
        ).exclude(provider_user_id__in=staff.keys()).update(state=StaffEnrollment.State.INACTIVE)
        # Observer grants are independent of coarse staff/student collapse:
        # a provider user can simultaneously be staff and an observer. A full
        # successful fetch is authoritative for provider-backed rows only;
        # manual observer grants are never reconciled here.
        usable_observer_ids: set[str] = set()
        for provider_user in observers.values():
            if course_services.sync_provider_observer(
                course=course, connection=connection, provider_user=provider_user, now=now
            ):
                usable_observer_ids.add(provider_user.provider_user_id[:255])
        from apps.courses.models import CourseObserverEvent, CourseObserverGrant

        stale_observer_grants = list(
            CourseObserverGrant.objects.filter(
                course=course,
                connection=connection,
                source=CourseObserverGrant.Source.PROVIDER,
                state=CourseObserverGrant.State.ACTIVE,
            ).exclude(provider_user_id__in=usable_observer_ids)
        )
        for stale_grant in stale_observer_grants:
            stale_grant.state = CourseObserverGrant.State.INACTIVE
            stale_grant.updated_at = now
            stale_grant.save(update_fields=["state", "updated_at"])
            CourseObserverEvent.objects.create(
                grant=stale_grant,
                actor=None,
                action=CourseObserverEvent.Action.REVOKED,
                target_enrollment_ids=list(
                    stale_grant.targets.values_list("enrollment_id", flat=True)
                ),
            )
        # Roster freshness is tracked separately — assignment-metadata
        # last_sync_at/last_sync_error must not be refreshed or cleared by
        # a roster sync.
        Course.objects.filter(pk=course.pk).update(last_roster_sync_at=now)


# --- submission import (P02-05) ---------------------------------------------


def _submission_import_item_keys(
    course: Course | None, lms_connection: LmsConnection | None
) -> list[str]:
    """One JobItem per LMS-submission Assignment in the course.

    Assignments whose ``ingestion_mode`` is not ``lms_submissions``
    (uploaded exam scans, student PDF uploads) get their work from
    CornMark-side flows, never from provider submission imports.
    """
    assert course is not None
    return [
        f"{_ASSIGNMENT_ITEM_PREFIX}{a.pk}"
        for a in Assignment.objects.filter(
            course=course, ingestion_mode="lms_submissions", lms_linked=True
        )
        # Quiz-linked assignments (M8) collect answers through the quiz
        # flow, never through LMS submission import.
        .exclude(quiz__isnull=False)
        .order_by("pk")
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
) -> bool:
    """Record a sanitized per-submission failure without touching history.

    Returns True when the row transitions into the import-failed state;
    rewriting the details of an existing failure does not change review
    counts and therefore does not require a grading-revision bump.
    """
    message = sanitize_error(exc)[:500]
    errors.append(message)
    failed_submissions.add(submission.pk)
    had_error = Submission.objects.filter(pk=submission.pk, import_error__isnull=False).exists()
    Submission.objects.filter(pk=submission.pk).update(import_error=message)
    return not had_error


def _import_provider_submission(
    provider_submission: Any,
    *,
    assignment: Assignment,
    students: dict[str, Student],
    enrollments: dict[int, Enrollment],
    errors: list[str],
    failed_submissions: set[int],
) -> bool:
    """Upsert one provider attempt record into Submission/Version/File.

    Returns True when the import changed review/export-visible grading
    state: a new submission or attempt, excused eligibility, submission
    state, or a transition into import failure. Provider score/receipt
    metadata refreshes and file metadata upserts do not by themselves
    alter the authoritative grading results snapshot.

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
        return False
    submission, submission_created = Submission.objects.get_or_create(
        assignment=assignment,
        enrollment=enrollment,
        defaults={"state": Submission.State.MISSING},
    )
    grading_state_changed = submission_created
    excused = provider_submission.excused or provider_submission.workflow_state == "excused"
    has_attempt = provider_submission.workflow_state in _SUBMITTED_STATES or excused
    if not has_attempt:
        # pending/unsubmitted/missing: no attempt to store; the missing
        # reconciliation below owns the logical state.
        return grading_state_changed
    try:
        score = (
            ensure_point_precision(provider_submission.score)
            if provider_submission.score is not None
            else None
        )
    except LMSProviderError as exc:
        grading_state_changed |= _mark_import_error(submission, exc, errors, failed_submissions)
        return grading_state_changed
    provider_submission_id = provider_submission.provider_submission_id[:255]
    version = SubmissionVersion.objects.filter(
        submission=submission, provider_submission_id=provider_submission_id
    ).first()
    if version is None:
        conflicting = submission.versions.filter(attempt=provider_submission.attempt).exists()
        if conflicting:
            grading_state_changed |= _mark_import_error(
                submission,
                LMSProviderError(
                    f"Attempt {provider_submission.attempt} conflicts with a "
                    "different provider submission ID."
                ),
                errors,
                failed_submissions,
            )
            return grading_state_changed
        try:
            version = SubmissionVersion.objects.create(
                submission=submission,
                attempt=provider_submission.attempt,
                source_type=SubmissionVersion.SourceType.LMS,
                provider_submission_id=provider_submission_id,
                submitted_at=provider_submission.submitted_at,
                score=score,
                excused=excused,
            )
            grading_state_changed = True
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
            grading_state_changed |= _mark_import_error(
                submission,
                LMSProviderError(
                    f"Provider submission {provider_submission_id[:64]} changed "
                    f"attempt from {version.attempt} to {provider_submission.attempt}."
                ),
                errors,
                failed_submissions,
            )
            return grading_state_changed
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
            # ``excused`` controls whether the active attempt is eligible
            # for grading/export. Provider score and submitted-at refreshes
            # are preserved metadata but do not alter CornMark's review
            # totals for LMS-imported work.
            grading_state_changed |= "excused" in updates
    for position, provider_file in enumerate(provider_submission.files):
        _import_provider_file(version, provider_file, position)
    # Only upgrade missing → submitted; an instructor EXCLUDED record is
    # never silently reopened by an import.
    if submission.state == Submission.State.MISSING:
        Submission.objects.filter(pk=submission.pk).update(state=Submission.State.SUBMITTED)
        grading_state_changed = True
    return grading_state_changed


def sync_submission_import(item: JobItem, job: Job) -> None:
    """Import LMS submission attempts for one assignment (P02-05).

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
    page: int | str = 1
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
    grading_state_changed = False
    with transaction.atomic():
        # Re-check eligibility under the assignment lock: a quiz profile
        # may have been created after the job's item keys were computed.
        from apps.quizzes.models import Quiz

        locked_assignment = Assignment.objects.select_for_update().get(pk=assignment.pk)
        if (
            locked_assignment.ingestion_mode != "lms_submissions"
            or not locked_assignment.lms_linked
            or Quiz.objects.filter(assignment=locked_assignment).exists()
        ):
            return
        for provider_submission in provider_submissions:
            _ensure_not_cancelled(job)
            grading_state_changed |= _import_provider_submission(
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
                grading_state_changed = True
        # A newer attempt alongside preserved history means the active
        # attempt change awaits instructor acknowledgment (P06 owns the
        # clearing flow). Once an instructor has acknowledged, only an
        # attempt created after that acknowledgment is a new replacement;
        # otherwise every idempotent re-import would incorrectly reflag
        # the same already-acknowledged history.
        replacement_rows = (
            Submission.objects.filter(assignment=assignment)
            .annotate(
                version_count=Count("versions"),
                newest_version_at=Max("versions__created_at"),
            )
            .filter(version_count__gt=1, pending_replacement=False)
            .values("pk", "attempt_acknowledged_at", "newest_version_at")
        )
        replacement_ids = [
            row["pk"]
            for row in replacement_rows
            if row["attempt_acknowledged_at"] is None
            or (
                row["newest_version_at"] is not None
                and row["newest_version_at"] > row["attempt_acknowledged_at"]
            )
        ]
        pending_updates = Submission.objects.filter(
            pk__in=replacement_ids, pending_replacement=False
        ).update(pending_replacement=True)
        grading_state_changed |= pending_updates > 0
        # Clear stale import errors only for submissions that had no
        # failure in this complete run — a partial failure stays visible.
        cleared_import_errors = (
            Submission.objects.filter(assignment=assignment, import_error__isnull=False)
            .exclude(pk__in=failed_submissions)
            .update(import_error=None)
        )
        grading_state_changed |= cleared_import_errors > 0
        if grading_state_changed:
            # The assignment row is already locked above. A single bump
            # invalidates review approval/export freshness whenever this
            # complete re-import changed the attempt set, eligibility,
            # or review-visible submission state; idempotent re-imports
            # leave the revision untouched.
            Assignment.objects.filter(pk=assignment.pk).update(
                grading_revision=F("grading_revision") + 1
            )
    if errors:
        JobItem.objects.filter(pk=item.pk).update(error="; ".join(errors)[:500])
    # Newly pending files get their own download job so cached PDFs are
    # servable without a second manual trigger. create_job dedups against
    # any active file-import job, and its resolver yields no items when
    # nothing is pending.
    if SubmissionFile.objects.filter(
        version__submission__assignment=assignment,
        status=SubmissionFile.Status.PENDING,
    ).exists():
        create_job(kind=KIND_FILE_IMPORT, actor=job.requested_by, course=course)


# --- private PDF file import (P02-06) ----------------------------------------


def _file_import_item_keys(
    course: Course | None, lms_connection: LmsConnection | None
) -> list[str]:
    """One JobItem per assignment that has PENDING (metadata-only) files."""
    assert course is not None
    assignment_ids = (
        SubmissionFile.objects.filter(
            status=SubmissionFile.Status.PENDING,
            version__submission__assignment__course=course,
        )
        .values_list("version__submission__assignment_id", flat=True)
        .distinct()
    )
    return [
        f"{_ASSIGNMENT_ITEM_PREFIX}{pk}"
        for pk in Assignment.objects.filter(course=course, pk__in=assignment_ids)
        .order_by("pk")
        .values_list("pk", flat=True)
    ]


def _prefetch_provider_file_urls(
    adapter: Any, connection: LmsConnection, course: Course, assignment: Assignment, job: Job
) -> None:
    """Page through the assignment's submissions to populate the adapter's
    file-URL map. Canvas resolves download URLs during ``list_submissions``
    and ``get_file`` requires a prior listing on the same adapter instance;
    the returned records themselves are not needed here. Adapters whose
    ``get_file`` needs no prior listing set ``requires_file_prefetch =
    False`` to skip this extra paging pass."""
    if not getattr(adapter, "requires_file_prefetch", True):
        return
    page: int | str = 1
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
        if result.next_page is None:
            return
        page = result.next_page


def _mark_file_failed(submission_file: SubmissionFile, message: str, errors: list[str]) -> None:
    SubmissionFile.objects.filter(pk=submission_file.pk).update(
        status=SubmissionFile.Status.FAILED, import_error=message[:500]
    )
    errors.append(f"file {submission_file.pk}: {message}")


def _cache_submission_file(
    submission_file: SubmissionFile, data: bytes, *, course: Course, assignment: Assignment
) -> None:
    """Validate bytes and atomically cache them under a server-generated key.

    ``object_key``/``sha256``/``page_count`` are written once and never
    rewritten: the storage put is atomic and the row update follows it, so
    a crash between the two leaves the file PENDING and a retry simply
    rewrites the same deterministic key.
    """
    page_count = validate_pdf_bytes(data)
    object_key = f"imports/{course.pk}/{assignment.pk}/{submission_file.pk}.pdf"
    default_store.put(object_key, data)
    SubmissionFile.objects.filter(pk=submission_file.pk).update(
        object_key=object_key,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        page_count=page_count,
        status=SubmissionFile.Status.IMPORTED,
        import_error=None,
    )


def sync_file_import(item: JobItem, job: Job) -> None:
    """Download, validate, and cache pending submission PDFs (P02-06).

    Permanent problems — the provider file is gone, or the bytes fail PDF
    validation (signature/MIME mismatch, size/page limits, encrypted or
    corrupt) — mark the file FAILED with a sanitized reason. Transient
    provider errors leave the file PENDING with the last error recorded so
    a later run retries; auth failures revoke the connection and rate
    limits propagate for item-level retry. IMPORTED files are immutable
    and skipped, and provider metadata re-imports never clear their
    object key or checksum.
    """
    if job.course_id is None:
        raise LMSProviderError("File import job has no course scope.")
    course = Course.objects.select_related("lms_connection").get(pk=job.course_id)
    connection = course.lms_connection
    if connection is None or not course.external_course_id:
        raise LMSProviderError("Course is not linked to an LMS connection.")
    assignment_pk = _assignment_pk_from_item_key(item.key)
    if assignment_pk is None:
        raise LMSProviderError("Unrecognized file-import item key.")
    assignment = Assignment.objects.filter(pk=assignment_pk, course=course).first()
    if assignment is None:
        # Assignment removed after job creation — nothing to download.
        return
    pending = list(
        SubmissionFile.objects.filter(
            status=SubmissionFile.Status.PENDING,
            version__submission__assignment=assignment,
        ).order_by("version__submission_id", "position", "id")
    )
    if not pending:
        return
    adapter = adapter_for_connection(connection)
    _prefetch_provider_file_urls(adapter, connection, course, assignment, job)
    errors: list[str] = []
    for submission_file in pending:
        _ensure_not_cancelled(job)
        try:
            data = _fetch_with_revocation_guard(
                connection,
                lambda sf=submission_file: adapter.get_file(
                    course.external_course_id,
                    sf.provider_file_id,
                    max_bytes=settings.LMS_MAX_FILE_BYTES,
                ),
            )
        except LMSNotFoundError as exc:
            _mark_file_failed(submission_file, sanitize_error(exc), errors)
            continue
        except LMSFileTooLargeError as exc:
            # The byte cap is enforced during download, before the body is
            # fully buffered — an oversized file is a permanent failure.
            _mark_file_failed(submission_file, sanitize_error(exc), errors)
            continue
        except LMSProviderError as exc:
            # Transient/unclassified provider failure: keep the file
            # PENDING so a later run retries; record the sanitized reason.
            message = sanitize_error(exc)
            SubmissionFile.objects.filter(pk=submission_file.pk).update(import_error=message[:500])
            errors.append(f"file {submission_file.pk}: {message}")
            continue
        try:
            _cache_submission_file(submission_file, data, course=course, assignment=assignment)
        except PdfValidationError as exc:
            _mark_file_failed(submission_file, str(exc), errors)
    if errors:
        JobItem.objects.filter(pk=item.pk).update(error="; ".join(errors)[:500])


register_job_kind(KIND_COURSE, sync_course_metadata)
register_job_kind(KIND_CONNECTION, sync_connection_metadata)
register_job_kind(KIND_ROSTER, sync_course_roster)
register_job_kind(
    KIND_SUBMISSION_IMPORT, sync_submission_import, item_keys=_submission_import_item_keys
)
register_job_kind(KIND_FILE_IMPORT, sync_file_import, item_keys=_file_import_item_keys)
