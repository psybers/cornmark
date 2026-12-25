"""Email notification service.

Recipients are resolved here; each domain call site invokes the matching
``*_fired``/``*_released``/``*_resolved`` helper inside its own
transaction so the dedupe claim and the domain write commit or roll
back together. Actual SMTP delivery is deferred to ``transaction.
on_commit`` and is best-effort: failures are logged and the dedupe
claim released so a later trigger can retry.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from apps.accounts.models import CourseJoinRequest, User
from apps.notifications.models import (
    NotificationDelivery,
    NotificationOutbox,
    NotificationPreference,
)

if TYPE_CHECKING:
    from apps.courses.models import Course
    from apps.grading.models import ExamRegradeRequest
    from apps.lms.models import Assignment, Enrollment
    from apps.pdfassignments.models import PdfAssignment, PdfAssignmentRegradeRequest
    from apps.projects.models import CodeProject, ProjectRegradeRequest
    from apps.quizzes.models import Quiz, QuizRegradeRequest

logger = logging.getLogger(__name__)

# Notification "kinds" double as ``NotificationPreference`` field names.
KIND_STAFF_JOIN_REQUEST = "staff_join_request"
KIND_STAFF_REGRADE_REQUEST = "staff_regrade_request"
KIND_STAFF_GRADE_RELEASE = "staff_grade_release"
KIND_LEARNER_ASSIGNMENT_OPEN = "learner_assignment_open"
KIND_LEARNER_GRADE_RELEASE = "learner_grade_release"
KIND_LEARNER_REGRADE_REQUEST = "learner_regrade_request"
KIND_LEARNER_SUBMISSION_RECEIPT = "learner_submission_receipt"
KIND_LEARNER_DEADLINE_REMINDER = "learner_deadline_reminder"
DIGEST_FREQUENCY_FIELD = "learner_digest_frequency"

BOOLEAN_PREFERENCE_FIELDS = (
    KIND_STAFF_JOIN_REQUEST,
    KIND_STAFF_REGRADE_REQUEST,
    KIND_STAFF_GRADE_RELEASE,
    KIND_LEARNER_ASSIGNMENT_OPEN,
    KIND_LEARNER_GRADE_RELEASE,
    KIND_LEARNER_REGRADE_REQUEST,
    KIND_LEARNER_SUBMISSION_RECEIPT,
    KIND_LEARNER_DEADLINE_REMINDER,
)

PREFERENCE_FIELDS = (
    *BOOLEAN_PREFERENCE_FIELDS,
    DIGEST_FREQUENCY_FIELD,
)

DIGEST_FREQUENCIES = ("off", "daily", "weekly")

# Most kinds default on so a missing preference row means enabled; the
# deadline reminder is opt-in (ADR 0141), so a missing row means disabled.
OPT_IN_PREFERENCE_FIELDS = frozenset({KIND_LEARNER_DEADLINE_REMINDER})

# The open-window sweep re-scans this far back each run; the dedupe key
# (which embeds the effective open timestamp) makes overlap safe.
OPEN_SWEEP_LOOKBACK = timedelta(minutes=15)
OUTBOX_DISPATCH_BACKOFF = timedelta(minutes=5)
OUTBOX_PROCESSING_LEASE = timedelta(minutes=5)
OUTBOX_MAX_SEND_ATTEMPTS = 5
OUTBOX_TERMINAL_RETENTION = timedelta(days=90)


def preference_for(user: User) -> NotificationPreference:
    preference, _created = NotificationPreference.objects.get_or_create(user=user)
    return preference


def preferences_document(user: User) -> dict[str, Any]:
    preference = preference_for(user)
    document: dict[str, Any] = {
        field: bool(getattr(preference, field)) for field in BOOLEAN_PREFERENCE_FIELDS
    }
    document[DIGEST_FREQUENCY_FIELD] = str(preference.learner_digest_frequency)
    return document


def audience_flags(user: User) -> dict[str, bool]:
    """Which notification audiences ``user`` can actually receive mail for.

    Mirrors the recipient rules used by the event helpers at role
    granularity: staff means an instructor/TA ``CourseMember`` row in
    at least one course (join-request mail itself is instructor-only,
    so a TA-only user still sees that toggle); learner means an
    approved join request backed by an ACTIVE roster enrollment (the
    same gate as ``learner_enrollment_for``). A user can hold both.
    """
    if not user.is_active:
        return {"staff": False, "learner": False}
    from apps.courses.models import CourseMember
    from apps.lms.models import Enrollment

    staff = CourseMember.objects.filter(
        user=user,
        role__in=(CourseMember.Role.INSTRUCTOR, CourseMember.Role.TA),
    ).exists()
    learner = Enrollment.objects.filter(
        state=Enrollment.State.ACTIVE,
        join_requests__registration__user=user,
        join_requests__status=CourseJoinRequest.Status.APPROVED,
    ).exists()
    return {"staff": staff, "learner": learner}


def preferences_payload(user: User) -> dict[str, Any]:
    """GET/PATCH response: toggles plus the caller's notification audiences."""
    return {**preferences_document(user), "audiences": audience_flags(user)}


def update_preferences(user: User, *, data: dict[str, Any]) -> dict[str, Any]:
    preference = preference_for(user)
    for field in BOOLEAN_PREFERENCE_FIELDS:
        if field in data:
            setattr(preference, field, bool(data[field]))
    if DIGEST_FREQUENCY_FIELD in data:
        frequency = str(data[DIGEST_FREQUENCY_FIELD])
        if frequency in DIGEST_FREQUENCIES:
            preference.learner_digest_frequency = frequency
    preference.save(update_fields=[*PREFERENCE_FIELDS])
    return preferences_document(user)


def queue_outbox_email(
    *,
    kind: str,
    dedupe_key: str,
    recipient_email: str,
    subject: str,
    body: str,
    recipient_user: User | None = None,
    context: dict[str, Any] | None = None,
) -> bool:
    """Persist one email intent and publish it only after its transaction commits."""
    try:
        with transaction.atomic():
            message = NotificationOutbox.objects.create(
                kind=kind,
                dedupe_key=dedupe_key,
                recipient_user=recipient_user,
                recipient_email=recipient_email,
                subject=subject[:255],
                body=body,
                context=context,
            )
    except IntegrityError:
        # The unique key is the durable idempotency claim. In particular,
        # client retries and replayed submission keys cannot queue a second
        # receipt.
        return False
    transaction.on_commit(lambda: dispatch_outbox_email(message.pk))
    return True


def dispatch_outbox_email(outbox_id: int) -> bool:
    """Publish an ID-only Celery message; the periodic sweep recovers failures."""
    now = timezone.now()
    with transaction.atomic():
        message = NotificationOutbox.objects.select_for_update().filter(pk=outbox_id).first()
        if (
            message is None
            or not message.dispatch_pending
            or message.sent_at is not None
            or message.failed_at is not None
            or message.suppressed_at is not None
            or (message.next_retry_at is not None and message.next_retry_at > now)
        ):
            return False
        message.last_dispatch_at = now
        message.save(update_fields=["last_dispatch_at"])
    try:
        from apps.notifications.tasks import deliver_outbox_email

        deliver_outbox_email.delay(outbox_id)
    except Exception:
        # Keep the persisted intent pending. The beat sweep republishes it
        # after the backoff without putting email content on the broker.
        logger.exception("notification email dispatch failed (outbox_id=%s)", outbox_id)
        return False
    return True


def _recheck_outbox_eligibility(message: NotificationOutbox) -> bool:
    """Worker-side re-check for scheduled kinds (ADR 0141).

    Event-driven kinds are not re-checked: their content is fixed by the
    domain event. Scheduled kinds (deadline reminders, digests) are
    queued ahead of delivery, so the worker re-verifies enrollment,
    preference, and deadline currency from the row's ``context``.
    """
    if message.kind == "learner_deadline_reminder":
        from apps.notifications import deadlines

        return deadlines.recheck_deadline_reminder(message)
    if message.kind == "learner_digest":
        from apps.notifications import deadlines

        return deadlines.recheck_digest(message)
    return True


def process_outbox_email(outbox_id: int, *, processing_task_id: str | None = None) -> bool:
    """Deliver one queued message with a task-fenced processing lease."""
    now = timezone.now()
    task_id = processing_task_id or f"sync-{uuid.uuid4().hex}"
    with transaction.atomic():
        message = NotificationOutbox.objects.select_for_update().filter(pk=outbox_id).first()
        if (
            message is None
            or message.sent_at is not None
            or message.failed_at is not None
            or message.suppressed_at is not None
        ):
            return False
        if message.next_retry_at is not None and message.next_retry_at > now:
            return False
        if (
            message.processing_started_at is not None
            and message.processing_started_at >= now - OUTBOX_PROCESSING_LEASE
        ):
            return False
        message.processing_started_at = now
        message.processing_task_id = task_id
        message.save(update_fields=["processing_started_at", "processing_task_id"])
        subject = message.subject
        body = message.body
        recipient_email = message.recipient_email

    # Re-check outside the lease transaction so the eligibility reads see
    # committed state; suppression is terminal and never retried.
    if not _recheck_outbox_eligibility(message):
        logger.info("notification email suppressed as ineligible (outbox_id=%s)", outbox_id)
        with transaction.atomic():
            message = NotificationOutbox.objects.select_for_update().filter(pk=outbox_id).first()
            if message is None or message.processing_task_id != task_id:
                return False
            message.suppressed_at = timezone.now()
            message.dispatch_pending = False
            message.processing_started_at = None
            message.processing_task_id = ""
            message.next_retry_at = None
            message.save(
                update_fields=[
                    "suppressed_at",
                    "dispatch_pending",
                    "processing_started_at",
                    "processing_task_id",
                    "next_retry_at",
                ]
            )
        return False

    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [recipient_email])
    except Exception:
        logger.exception("notification email delivery failed (outbox_id=%s)", outbox_id)
        failed_at = timezone.now()
        with transaction.atomic():
            message = NotificationOutbox.objects.select_for_update().filter(pk=outbox_id).first()
            if message is None or message.processing_task_id != task_id:
                return False
            attempts = message.send_attempts + 1
            message.send_attempts = attempts
            message.processing_started_at = None
            message.processing_task_id = ""
            if attempts >= OUTBOX_MAX_SEND_ATTEMPTS:
                message.failed_at = failed_at
                message.dispatch_pending = False
                message.next_retry_at = None
            else:
                message.next_retry_at = failed_at + OUTBOX_DISPATCH_BACKOFF
            message.save(
                update_fields=[
                    "send_attempts",
                    "processing_started_at",
                    "processing_task_id",
                    "failed_at",
                    "dispatch_pending",
                    "next_retry_at",
                ]
            )
        return False

    with transaction.atomic():
        message = NotificationOutbox.objects.select_for_update().filter(pk=outbox_id).first()
        if message is None or message.processing_task_id != task_id:
            return False
        message.sent_at = timezone.now()
        message.dispatch_pending = False
        message.processing_started_at = None
        message.processing_task_id = ""
        message.next_retry_at = None
        message.save(
            update_fields=[
                "sent_at",
                "dispatch_pending",
                "processing_started_at",
                "processing_task_id",
                "next_retry_at",
            ]
        )
    return True


def sweep_outbox_dispatches() -> int:
    """Recover queued mail after publication failure or a lost worker."""
    now = timezone.now()
    NotificationOutbox.objects.filter(
        Q(sent_at__lt=now - OUTBOX_TERMINAL_RETENTION)
        | Q(failed_at__lt=now - OUTBOX_TERMINAL_RETENTION)
        | Q(suppressed_at__lt=now - OUTBOX_TERMINAL_RETENTION)
    ).delete()
    retry_due = Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)
    dispatch_stale = Q(last_dispatch_at__isnull=True) | Q(
        last_dispatch_at__lt=now - OUTBOX_DISPATCH_BACKOFF
    )
    lease_stale = Q(processing_started_at__isnull=True) | Q(
        processing_started_at__lt=now - OUTBOX_PROCESSING_LEASE
    )
    message_ids = list(
        NotificationOutbox.objects.filter(
            dispatch_pending=True,
            sent_at__isnull=True,
            failed_at__isnull=True,
            suppressed_at__isnull=True,
        )
        .filter(retry_due & dispatch_stale & lease_stale)
        .order_by("created_at", "pk")
        .values_list("pk", flat=True)[:100]
    )
    return sum(1 for message_id in message_ids if dispatch_outbox_email(message_id))


def user_allows(user: User, kind: str) -> bool:
    """Effective preference for ``kind``; a missing row means the default.

    Most kinds default on (missing row = enabled); opt-in kinds in
    ``OPT_IN_PREFERENCE_FIELDS`` default off (ADR 0141). Read-only lookup
    (no ``get_or_create``) so hot paths like the open-window sweep never
    write preference rows as a side effect.
    """
    preference = (
        NotificationPreference.objects.filter(user=user).only(*BOOLEAN_PREFERENCE_FIELDS).first()
    )
    if preference is None:
        return kind not in OPT_IN_PREFERENCE_FIELDS
    return bool(getattr(preference, kind))


def notify(
    user: User | None,
    *,
    kind: str,
    subject: str,
    body: str,
    dedupe_key: str | None = None,
) -> bool:
    """Queue one email for ``user`` if enabled; returns True when claimed.

    With ``dedupe_key`` the send is at-most-once per key: the claim row
    is created in the caller's transaction (rolled back with it) and a
    duplicate key short-circuits before any send is scheduled.
    """
    if user is None or not user.is_active or not user_allows(user, kind):
        return False
    if dedupe_key is not None:
        try:
            with transaction.atomic():
                NotificationDelivery.objects.create(kind=kind, dedupe_key=dedupe_key, user=user)
        except IntegrityError:
            return False
    transaction.on_commit(
        lambda: _deliver(user=user, subject=subject, body=body, dedupe_key=dedupe_key)
    )
    return True


def notify_users(
    users: Iterable[User],
    *,
    kind: str,
    subject: str,
    body: str,
    dedupe_prefix: str,
) -> int:
    """Notify each distinct active user; per-user dedupe keys."""
    sent = 0
    seen: set[int] = set()
    for user in users:
        if user.pk in seen:
            continue
        seen.add(user.pk)
        if notify(
            user,
            kind=kind,
            subject=subject,
            body=body,
            dedupe_key=f"{dedupe_prefix}:{user.pk}",
        ):
            sent += 1
    return sent


def _deliver(*, user: User, subject: str, body: str, dedupe_key: str | None) -> None:
    try:
        send_mail(subject, body, settings.DEFAULT_FROM_EMAIL, [user.email])
    except Exception:
        logger.exception("notification email failed (kind delivery dedupe_key=%s)", dedupe_key)
        if dedupe_key is not None:
            # Release the claim so a retried trigger can send again.
            try:
                NotificationDelivery.objects.filter(dedupe_key=dedupe_key).delete()
            except Exception:
                logger.exception("failed to release notification claim (dedupe_key=%s)", dedupe_key)


# --- recipient resolution -------------------------------------------------


def course_instructors(course: Course) -> QuerySet[User]:
    from apps.courses.models import CourseMember

    return User.objects.filter(
        course_memberships__course=course,
        course_memberships__role=CourseMember.Role.INSTRUCTOR,
        is_active=True,
    ).distinct()


def course_staff(course: Course) -> QuerySet[User]:
    from apps.courses.models import CourseMember

    return User.objects.filter(
        course_memberships__course=course,
        course_memberships__role__in=(
            CourseMember.Role.INSTRUCTOR,
            CourseMember.Role.TA,
        ),
        is_active=True,
    ).distinct()


def users_for_enrollments(enrollment_ids: Iterable[int]) -> QuerySet[User]:
    """Login users whose approved join backs one of these enrollments.

    Inactive roster enrollments are excluded up front so the multi-valued
    ``join_requests`` join cannot match state on a different row.
    """
    from apps.lms.models import Enrollment

    ids = {pk for pk in enrollment_ids if pk is not None}
    if not ids:
        return User.objects.none()
    ids &= set(
        Enrollment.objects.filter(id__in=ids, state=Enrollment.State.ACTIVE).values_list(
            "id", flat=True
        )
    )
    if not ids:
        return User.objects.none()
    return User.objects.filter(
        student_registration__join_requests__enrollment_id__in=ids,
        student_registration__join_requests__status=CourseJoinRequest.Status.APPROVED,
        is_active=True,
    ).distinct()


def course_learners(course: Course) -> QuerySet[User]:
    """Login users with an approved, active enrollment in ``course``."""
    from apps.lms.models import Enrollment

    return users_for_enrollments(
        Enrollment.objects.filter(course=course, state=Enrollment.State.ACTIVE).values_list(
            "id", flat=True
        )
    )


def learner_user_for_enrollment(enrollment: Enrollment) -> User | None:
    from apps.lms.models import Enrollment

    if enrollment.state != Enrollment.State.ACTIVE:
        return None
    join = (
        CourseJoinRequest.objects.filter(
            enrollment=enrollment, status=CourseJoinRequest.Status.APPROVED
        )
        .select_related("registration__user")
        .first()
    )
    if join is None:
        return None
    return join.registration.user


# --- event helpers ---------------------------------------------------------


def _course_label(course: Course) -> str:
    return f"{course.name}"


def join_request_pending(join_request: CourseJoinRequest) -> None:
    """Staff notice for a newly pending (non-auto-approved) join request."""
    if join_request.status != CourseJoinRequest.Status.PENDING:
        return
    from apps.accounts.models import StudentRegistration

    registration = StudentRegistration.objects.select_related("user").get(
        pk=join_request.registration_id
    )
    course = join_request.course
    subject = f"New access request — {_course_label(course)}"
    body = (
        f"{registration.email} ({registration.name}) requested access to "
        f"{_course_label(course)}. Review the pending join requests for this "
        "course to approve or reject it."
    )
    notify_users(
        course_instructors(course),
        kind=KIND_STAFF_JOIN_REQUEST,
        subject=subject,
        body=body,
        dedupe_prefix=f"join-request:{join_request.pk}",
    )


def join_request_decided(join_request: CourseJoinRequest) -> None:
    """Send a private plain-language outcome to the address on the request."""
    if join_request.status not in (
        CourseJoinRequest.Status.APPROVED,
        CourseJoinRequest.Status.REJECTED,
    ):
        return
    from apps.accounts.models import StudentRegistration

    registration = StudentRegistration.objects.select_related("user").get(
        pk=join_request.registration_id
    )
    course_label = _course_label(join_request.course)
    if join_request.status == CourseJoinRequest.Status.APPROVED:
        subject = f"Course access approved — {course_label}"
        body = (
            f"Your request to join {course_label} was approved. You can now sign "
            "in to CornMark with the email address and password you registered "
            "with. If you need a new password, choose Forgot password on the "
            "sign-in page. If you cannot access the course, contact its "
            "instructor."
        )
    else:
        subject = f"Course access request update — {course_label}"
        body = (
            f"Your request to join {course_label} was not approved. This request "
            "did not create a new login account. If you still need access, contact "
            "the course instructor for guidance and a current invite code."
        )
    queue_outbox_email(
        kind="learner_join_decision",
        dedupe_key=f"join-decision:{join_request.pk}:{join_request.status}",
        recipient_email=registration.email,
        recipient_user=registration.user,
        subject=subject,
        body=body,
    )


def learner_submission_received(
    *,
    user: User | None,
    submission_kind: str,
    item_label: str,
    source_key: str,
) -> bool:
    """Queue a minimal receipt; never include work contents or grade data."""
    if user is None or not user.is_active or not user_allows(user, KIND_LEARNER_SUBMISSION_RECEIPT):
        return False
    return queue_outbox_email(
        kind=KIND_LEARNER_SUBMISSION_RECEIPT,
        dedupe_key=f"submission-receipt:{source_key}:{user.pk}",
        recipient_email=user.email,
        recipient_user=user,
        subject=f"Submission received — {item_label}",
        body=(
            f"We received your {submission_kind} submission for {item_label}. "
            "Sign in to CornMark to review its status. This email does not "
            "include your answers or grades."
        ),
    )


def join_request_cancelled(join_request: CourseJoinRequest) -> None:
    """Staff notice when a registrant withdraws their pending join request."""
    if join_request.status != CourseJoinRequest.Status.CANCELLED:
        return
    registration = join_request.registration
    course = join_request.course
    subject = f"Access request withdrawn — {_course_label(course)}"
    body = (
        f"{registration.email} ({registration.name}) withdrew their access "
        f"request to {_course_label(course)}. No action is needed."
    )
    notify_users(
        course_instructors(course),
        kind=KIND_STAFF_JOIN_REQUEST,
        subject=subject,
        body=body,
        dedupe_prefix=f"join-request-cancelled:{join_request.pk}",
    )


def _grade_release(
    *,
    course: Course,
    item_label: str,
    actor: User,
    learner_users: QuerySet[User],
    release_key: str,
) -> None:
    """Shared staff + learner fan-out for a grade-release event."""
    subject = f"Grades released — {item_label}"
    staff_body = f"Grades for {item_label} in {_course_label(course)} were released to learners."
    notify_users(
        (u for u in course_staff(course) if u.pk != actor.pk),
        kind=KIND_STAFF_GRADE_RELEASE,
        subject=subject,
        body=staff_body,
        dedupe_prefix=f"staff-release:{release_key}",
    )
    learner_body = (
        f"Grades for {item_label} in {_course_label(course)} are now "
        "available. Sign in to review them."
    )
    # The releasing actor is excluded from staff mail above; mirror that
    # for the learner fan-out in case they are also an enrolled learner.
    notify_users(
        learner_users.exclude(pk=actor.pk),
        kind=KIND_LEARNER_GRADE_RELEASE,
        subject=subject,
        body=learner_body,
        dedupe_prefix=f"learner-release:{release_key}",
    )


def exam_grades_released(*, assignment: Assignment, actor: User) -> None:
    from apps.lms.models import Submission

    course = assignment.course
    label = f"exam '{assignment.name}'"
    enrollment_ids = Submission.objects.filter(
        assignment=assignment, state=Submission.State.SUBMITTED
    ).values_list("enrollment_id", flat=True)
    _grade_release(
        course=course,
        item_label=label,
        actor=actor,
        learner_users=users_for_enrollments(enrollment_ids),
        release_key=f"exam:{assignment.pk}",
    )


def quiz_grades_released(*, quiz: Quiz, actor: User) -> None:
    from apps.quizzes.models import QuizAttempt

    course = quiz.course
    label = f"quiz '{quiz.assignment.name}'"
    enrollment_ids = QuizAttempt.objects.filter(
        quiz=quiz, state=QuizAttempt.State.SUBMITTED
    ).values_list("enrollment_id", flat=True)
    _grade_release(
        course=course,
        item_label=label,
        actor=actor,
        learner_users=users_for_enrollments(enrollment_ids),
        release_key=f"quiz:{quiz.pk}",
    )


def project_grades_released(*, project: CodeProject, actor: User) -> None:
    from apps.projects.models import CodeAttempt, ProjectGroupMember

    course = project.course
    label = f"project '{project.assignment.name}'"
    # Group attempts share one result set across current members
    # (ADR 0064), so notify every member enrollment plus individual
    # attempt submitters.
    enrollment_ids = set(
        CodeAttempt.objects.filter(project=project).values_list("enrollment_id", flat=True)
    )
    enrollment_ids.update(
        ProjectGroupMember.objects.filter(group__attempts__project=project).values_list(
            "enrollment_id", flat=True
        )
    )
    _grade_release(
        course=course,
        item_label=label,
        actor=actor,
        learner_users=users_for_enrollments(enrollment_ids),
        release_key=f"project:{project.pk}",
    )


def pdf_grades_released(*, pdf: PdfAssignment, actor: User) -> None:
    """Fan out a PDF-assignment grade release (ADR 0115).

    Learners are the submitters of record: individual submissions cover
    their enrollment, group submissions cover every current group
    member — the same fan-out rule as ``project_grades_released``.
    """
    from apps.lms.models import Submission
    from apps.pdfassignments.models import PdfAssignmentGroupMember

    course = pdf.course
    label = f"PDF assignment '{pdf.assignment.name}'"
    submissions = Submission.objects.filter(
        assignment=pdf.assignment, state=Submission.State.SUBMITTED
    )
    enrollment_ids = set(submissions.values_list("enrollment_id", flat=True))
    group_ids = submissions.exclude(submission_group__isnull=True).values_list(
        "submission_group_id", flat=True
    )
    enrollment_ids.update(
        PdfAssignmentGroupMember.objects.filter(group_id__in=group_ids).values_list(
            "enrollment_id", flat=True
        )
    )
    enrollment_ids.discard(None)
    _grade_release(
        course=course,
        item_label=label,
        actor=actor,
        learner_users=users_for_enrollments(enrollment_ids),
        release_key=f"pdf:{pdf.pk}",
    )


def _regrade_filed(
    *,
    course: Course,
    request_id: int,
    domain: str,
    item_label: str,
    extra_users: Iterable[User] = (),
) -> None:
    subject = f"New regrade request — {item_label}"
    body = (
        f"A learner filed a regrade request for {item_label} in "
        f"{_course_label(course)}. Review the regrade queue to resolve it."
    )
    recipients = list(course_instructors(course))
    seen = {u.pk for u in recipients}
    for user in extra_users:
        if user.pk not in seen and user.is_active:
            recipients.append(user)
            seen.add(user.pk)
    notify_users(
        recipients,
        kind=KIND_STAFF_REGRADE_REQUEST,
        subject=subject,
        body=body,
        dedupe_prefix=f"regrade-filed:{domain}:{request_id}",
    )


def exam_regrade_filed(request: ExamRegradeRequest) -> None:
    from apps.grading import regrade as grading_regrade

    _regrade_filed(
        course=request.assignment.course,
        request_id=request.pk,
        domain="exam",
        item_label=f"exam '{request.assignment.name}'",
        extra_users=[u] if (u := grading_regrade.last_grader_user(request)) else [],
    )


def quiz_regrade_filed(request: QuizRegradeRequest) -> None:
    from apps.quizzes import regrade as quiz_regrade

    _regrade_filed(
        course=request.quiz.course,
        request_id=request.pk,
        domain="quiz",
        item_label=f"quiz '{request.quiz.assignment.name}'",
        extra_users=[u] if (u := quiz_regrade.last_grader_user(request)) else [],
    )


def project_regrade_filed(request: ProjectRegradeRequest) -> None:
    from apps.projects import regrade_requests as project_regrade
    from apps.projects.models import ProjectRegradeRequest

    grader = project_regrade.last_grader_user(request)
    if grader is not None:
        extra: Iterable[User] = [grader]
    elif request.target_kind == ProjectRegradeRequest.TargetKind.TEST:
        # Test disputes have no human grader and any course staff may
        # resolve them, so the full staff roster is notified.
        extra = course_staff(request.project.course)
    else:
        extra = ()
    _regrade_filed(
        course=request.project.course,
        request_id=request.pk,
        domain="project",
        item_label=f"project '{request.project.assignment.name}'",
        extra_users=extra,
    )


def pdf_regrade_filed(request: PdfAssignmentRegradeRequest) -> None:
    from apps.pdfassignments import regrade as pdf_regrade

    _regrade_filed(
        course=request.pdf_assignment.course,
        request_id=request.pk,
        domain="pdf",
        item_label=f"PDF assignment '{request.pdf_assignment.assignment.name}'",
        extra_users=[u] if (u := pdf_regrade.last_grader_user(request)) else [],
    )


def _regrade_resolved(
    *,
    course: Course,
    request_id: int,
    domain: str,
    item_label: str,
    status: str,
    note: str,
    learner_users: Iterable[User],
) -> None:
    subject = f"Regrade request {status} — {item_label}"
    body = (
        f"Your regrade request for {item_label} in {_course_label(course)} "
        f"was resolved as '{status}'."
    )
    if note:
        body += f"\n\nInstructor note: {note}"
    notify_users(
        learner_users,
        kind=KIND_LEARNER_REGRADE_REQUEST,
        subject=subject,
        body=body,
        dedupe_prefix=f"regrade-resolved:{domain}:{request_id}",
    )


def exam_regrade_resolved(request: ExamRegradeRequest) -> None:
    _regrade_resolved(
        course=request.assignment.course,
        request_id=request.pk,
        domain="exam",
        item_label=f"exam '{request.assignment.name}'",
        status=request.status,
        note=request.resolution_note,
        learner_users=[u] if (u := learner_user_for_enrollment(request.enrollment)) else [],
    )


def quiz_regrade_resolved(request: QuizRegradeRequest) -> None:
    _regrade_resolved(
        course=request.quiz.course,
        request_id=request.pk,
        domain="quiz",
        item_label=f"quiz '{request.quiz.assignment.name}'",
        status=request.status,
        note=request.resolution_note,
        learner_users=[u] if (u := learner_user_for_enrollment(request.enrollment)) else [],
    )


def project_regrade_resolved(request: ProjectRegradeRequest) -> None:
    from apps.projects.models import ProjectGroupMember

    course = request.project.course
    enrollment_ids = {request.attempt.enrollment_id}
    if request.attempt.group_id is not None:
        enrollment_ids.update(
            ProjectGroupMember.objects.filter(group_id=request.attempt.group_id).values_list(
                "enrollment_id", flat=True
            )
        )
    learners = list(users_for_enrollments(enrollment_ids))
    if request.filed_by_id is not None:
        filer = User.objects.filter(pk=request.filed_by_id, is_active=True).first()
        if filer is not None and all(u.pk != filer.pk for u in learners):
            learners.append(filer)
    _regrade_resolved(
        course=course,
        request_id=request.pk,
        domain="project",
        item_label=f"project '{request.project.assignment.name}'",
        status=request.status,
        note=request.resolution_note,
        learner_users=learners,
    )


def pdf_regrade_resolved(request: PdfAssignmentRegradeRequest) -> None:
    """Notify the dispute's learner audience (ADR 0115).

    Group submissions share one attempt, so resolution reaches every
    current group member plus the filing learner (who may have left the
    group since filing) — project-regrade parity.
    """
    from apps.pdfassignments.models import PdfAssignmentGroupMember

    course = request.pdf_assignment.course
    enrollment_ids = {request.enrollment_id}
    if request.submission.enrollment_id is not None:
        enrollment_ids.add(request.submission.enrollment_id)
    if request.submission.submission_group_id is not None:
        enrollment_ids.update(
            PdfAssignmentGroupMember.objects.filter(
                group_id=request.submission.submission_group_id
            ).values_list("enrollment_id", flat=True)
        )
    _regrade_resolved(
        course=course,
        request_id=request.pk,
        domain="pdf",
        item_label=f"PDF assignment '{request.pdf_assignment.assignment.name}'",
        status=request.status,
        note=request.resolution_note,
        learner_users=users_for_enrollments(enrollment_ids),
    )


# --- open-window sweep ------------------------------------------------------


def _effective_open_q(*, unlock_fallback: bool = True) -> Q:
    """Q matching rows whose effective open falls in the sweep window.

    ``unlock_fallback`` mirrors each model's own resolution: quizzes and
    PDF assignments open at ``open_at`` else the LMS-cached
    ``assignment.unlock_at`` (``effective_window()``); code projects gate
    submissions on ``open_at`` alone, so they pass ``False``.
    """
    now = timezone.now()
    since = now - OPEN_SWEEP_LOOKBACK
    override_open = Q(open_at__gte=since, open_at__lte=now)
    if not unlock_fallback:
        return override_open
    inherited_open = Q(open_at__isnull=True) & Q(
        assignment__unlock_at__gte=since, assignment__unlock_at__lte=now
    )
    return override_open | inherited_open


def sweep_open_windows() -> dict[str, int]:
    """Notify course learners whose items just reached their open time.

    Runs from the Celery beat task; the overlapping lookback window plus
    per-(item, learner, open-timestamp) dedupe keys make repeated or
    overlapping scans safe. Only learner-visible items notify: published
    quizzes, PDF assignments, and projects (ADR 0098).
    """
    from apps.pdfassignments.models import PdfAssignment
    from apps.projects.models import CodeProject
    from apps.quizzes.models import Quiz

    counts = {"quiz": 0, "pdf_assignment": 0, "project": 0}

    quizzes = (
        Quiz.objects.filter(state=Quiz.State.PUBLISHED)
        .filter(_effective_open_q())
        .select_related("course", "assignment")
    )
    for quiz in quizzes:
        open_at, _due_at = quiz.effective_window()
        counts["quiz"] += notify_users(
            course_learners(quiz.course),
            kind=KIND_LEARNER_ASSIGNMENT_OPEN,
            subject=f"Quiz '{quiz.assignment.name}' is now open — {quiz.course.name}",
            body=(
                f"The quiz '{quiz.assignment.name}' in {quiz.course.name} is now "
                "open for attempts. Sign in to view it."
            ),
            dedupe_prefix=(f"open:quiz:{quiz.pk}:{open_at.isoformat() if open_at else 'none'}"),
        )

    pdf_assignments = (
        PdfAssignment.objects.filter(state=PdfAssignment.State.PUBLISHED)
        .filter(_effective_open_q())
        .select_related("course", "assignment")
    )
    for pdf in pdf_assignments:
        open_at, _due_at = pdf.effective_window()
        counts["pdf_assignment"] += notify_users(
            course_learners(pdf.course),
            kind=KIND_LEARNER_ASSIGNMENT_OPEN,
            subject=(f"Assignment '{pdf.assignment.name}' is now open — {pdf.course.name}"),
            body=(
                f"The assignment '{pdf.assignment.name}' in {pdf.course.name} is "
                "now open for submissions. Sign in to view it."
            ),
            dedupe_prefix=(f"open:pdf:{pdf.pk}:{open_at.isoformat() if open_at else 'none'}"),
        )

    projects = (
        CodeProject.objects.filter(state=CodeProject.State.PUBLISHED)
        .filter(_effective_open_q(unlock_fallback=False))
        .select_related("course", "assignment")
    )
    for project in projects:
        # CodeProject.open_at is the only availability gate — submissions
        # check it directly and ignore assignment.unlock_at.
        open_at = project.open_at
        counts["project"] += notify_users(
            course_learners(project.course),
            kind=KIND_LEARNER_ASSIGNMENT_OPEN,
            subject=(f"Project '{project.assignment.name}' is now open — {project.course.name}"),
            body=(
                f"The project '{project.assignment.name}' in {project.course.name} "
                "is now open for submissions. Sign in to view it."
            ),
            dedupe_prefix=(
                f"open:project:{project.pk}:{open_at.isoformat() if open_at else 'none'}"
            ),
        )
    return counts
