"""Student-registration, course-join, and credential domain rules.

All registration/join lifecycle mutations go through these services so the
public endpoint, the instructor approval API, invite auto-approval, and
any future callers share the same invariants: at most one open
registration per email, at most one open join request per
registration+course, only pending join requests can be approved/rejected,
only approved join requests can be revoked, and every transition is
serialized on the relevant row and audited.
"""

import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import password_validation
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework import exceptions

from apps.accounts.managers import normalize_email_address
from apps.accounts.models import (
    CourseJoinRequest,
    PasswordResetRequest,
    StudentRegistration,
    StudentRegistrationEvent,
    User,
)
from apps.courses.models import Course, CourseInvite
from apps.lms.models import Enrollment, Student
from config.exceptions import ConflictError

logger = logging.getLogger(__name__)


def _open_registration(email: str) -> StudentRegistration | None:
    """Return the pending/approved registration for a normalized email."""
    return StudentRegistration.objects.filter(
        email=email,
        status__in=(
            StudentRegistration.Status.PENDING,
            StudentRegistration.Status.APPROVED,
        ),
    ).first()


def open_registration_for_user(user: User) -> StudentRegistration | None:
    """Return the signed-in user's open registration claim, if any.

    The session email is authenticated, so binding a join request to this
    registration is safe — unlike the self-asserted email on the public
    endpoint.
    """
    return StudentRegistration.objects.filter(
        email=normalize_email_address(user.email),
        status__in=(
            StudentRegistration.Status.PENDING,
            StudentRegistration.Status.APPROVED,
        ),
    ).first()


def registration_email_domain_error(email: str) -> str | None:
    """Return the allowlist rejection message for an email, or ``None``.

    Shared by serializer field validation (so the error is collected with
    other field errors in a single 400) and the service-layer check.
    """
    normalized = normalize_email_address(email)
    allowed_domains = sorted(
        {domain.lower() for domain in settings.REGISTRATION_ALLOWED_EMAIL_DOMAINS}
    )
    if allowed_domains and normalized.rsplit("@", 1)[-1].lower() not in allowed_domains:
        listed = ", ".join(f"@{domain}" for domain in allowed_domains)
        noun = "domain" if len(allowed_domains) == 1 else "domains"
        return f"Only email addresses at the allowed {noun} ({listed}) may register."
    return None


def submit_registration(
    *,
    email: str,
    name: str,
    password: str,
    existing_password: str | None = None,
    student_id: str | None = None,
) -> StudentRegistration:
    """Record a self-asserted registration. Idempotent per open email.

    No ``User`` is created here — the password is stored only as a Django
    hash on the registration, so nothing can authenticate until an
    instructor approves a course join. A second submission for an email
    with an open (pending or approved) registration returns the existing
    row; the API response is uniform either way so submissions reveal
    nothing about existing accounts or registrations. ``student_id`` is
    stored only on creation — reuse never rewrites claim fields because
    the caller has not proven ownership of the existing claim (the join
    path proves it separately and syncs the value there).

    ``existing_password``, when given (the join endpoint), proves
    ownership of a pre-existing claim: reusing an open registration
    without matching its stored hash raises 404, so an anonymous caller
    cannot attach join requests — or trigger auto-approval — to someone
    else's registration.
    """
    normalized = normalize_email_address(email)
    domain_error = registration_email_domain_error(normalized)
    if domain_error is not None:
        raise exceptions.ValidationError({"email": domain_error})
    existing = _open_registration(normalized)
    if existing is not None:
        if existing_password is not None and not check_password(
            existing_password, existing.password_hash
        ):
            raise Http404
        return existing
    try:
        with transaction.atomic():
            registration = StudentRegistration.objects.create(
                email=normalized,
                name=name.strip(),
                student_id=(student_id or "").strip(),
                password_hash=make_password(password),
            )
            StudentRegistrationEvent.objects.create(
                registration=registration,
                action=StudentRegistrationEvent.Action.SUBMITTED,
            )
        return registration
    except IntegrityError:
        # A concurrent submission won the unique-open-email race.
        existing = _open_registration(normalized)
        if existing is not None:
            if existing_password is not None and not check_password(
                existing_password, existing.password_hash
            ):
                raise Http404 from None
            return existing
        raise


def _locked_open_join_request(
    registration: StudentRegistration, course: Course
) -> CourseJoinRequest | None:
    """Return the pending/approved join request for a registration+course
    under ``select_for_update`` — callers must hold a transaction so the
    status check and any write serialize with concurrent approvals and
    resubmissions on the same row."""
    return (
        CourseJoinRequest.objects.select_for_update()
        .filter(
            registration=registration,
            course=course,
            status__in=(
                CourseJoinRequest.Status.PENDING,
                CourseJoinRequest.Status.APPROVED,
            ),
        )
        .first()
    )


def _correct_pending_student_id(
    join_request: CourseJoinRequest, student_id: str
) -> CourseJoinRequest:
    """Apply a resubmitted claimed student ID to a locked pending row.

    No-op for an empty claim or an unchanged value. A real correction is
    audited with an ``EDITED`` event so the claim history is preserved.
    """
    if not student_id or join_request.student_id == student_id:
        return join_request
    join_request.student_id = student_id
    join_request.save(update_fields=["student_id"])
    StudentRegistrationEvent.objects.create(
        registration=join_request.registration,
        join_request=join_request,
        action=StudentRegistrationEvent.Action.EDITED,
        detail="Student ID corrected on resubmission",
    )
    return join_request


def _auto_match_enrollment(
    course: Course, *, email: str, student_id: str = ""
) -> Enrollment | None:
    """Find the single active roster enrollment matching the claimed identity.

    Auto-approve invites (ADR 0038 amendment, extended by ADR 0110) link
    only on an unambiguous roster match: exactly one active enrollment
    in the course whose ``student.login_id`` or ``student.sis_user_id``
    equals the normalized claimed email **or** the claimed student ID.
    Zero or multiple matched enrollments return ``None`` and the join
    request stays pending for manual instructor review — so conflicting
    claims (email pointing at one student, ID at another) never
    auto-approve.

    Only provider-roster-backed enrollments count as evidence
    (``student__connection`` set): native students (ADR 0109) store
    self-asserted claim values, so matching them would let a claimed
    identifier approve itself — the exact inference the auto-approve
    rule exists to avoid.
    """
    identity_filter = Q(student__login_id__iexact=email) | Q(student__sis_user_id__iexact=email)
    if student_id:
        identity_filter |= Q(student__login_id__iexact=student_id) | Q(
            student__sis_user_id__iexact=student_id
        )
    matches = list(
        Enrollment.objects.filter(course=course, state=Enrollment.State.ACTIVE)
        .exclude(student__connection__isnull=True)
        .filter(identity_filter)
        .distinct()[:2]
    )
    if len(matches) != 1:
        return None
    return matches[0]


def _sync_registration_student_id(registration: StudentRegistration, student_id: str) -> None:
    """Keep the claim-level student ID at the latest proven value.

    Only called from the join path, where ownership of the registration
    is already established (fresh claim, password proof, or session
    binding). The per-course ``CourseJoinRequest.student_id`` remains
    the audit/match snapshot. An empty value (internal callers that
    predate the field) never wipes a stored claim.
    """
    if student_id and registration.student_id != student_id:
        registration.student_id = student_id
        registration.save(update_fields=["student_id"])


def _maybe_auto_approve(
    *, join_request: CourseJoinRequest, invite: CourseInvite | None
) -> CourseJoinRequest:
    """Attempt roster-match auto-approval for an auto-mode invite.

    Best-effort: any invariant failure leaves the request pending for
    manual review rather than failing the join submission.
    """
    if invite is None or invite.approval_mode != CourseInvite.ApprovalMode.AUTO:
        return join_request
    enrollment = _auto_match_enrollment(
        join_request.course,
        email=join_request.registration.email,
        student_id=join_request.student_id,
    )
    if enrollment is None:
        return join_request
    try:
        return approve_join_request(
            join_request=join_request,
            enrollment=enrollment,
            actor=None,
            auto=True,
        )
    except (ConflictError, exceptions.APIException, IntegrityError):
        join_request.refresh_from_db()
        return join_request


def request_join(
    *,
    registration: StudentRegistration,
    course: Course,
    invite: CourseInvite | None,
    student_id: str,
) -> CourseJoinRequest:
    """Create (or return the existing open) join request for a course.

    ``student_id`` is the registrant's self-asserted institutional ID,
    required by the public join endpoint (ADR 0110). Idempotent per
    registration+course: an existing approved request is returned
    unchanged, and an existing pending request is returned unchanged
    when the claimed ID matches — a resubmission that *corrects* the
    claimed ID updates the pending row and re-runs auto-matching.
    When the presenting invite uses ``auto`` approval mode, an
    unambiguous roster match approves the request immediately; anything
    else stays pending for the course's instructor queue.
    """
    student_id = student_id.strip()
    with transaction.atomic():
        existing = _locked_open_join_request(registration, course)
        if existing is not None:
            if existing.status != CourseJoinRequest.Status.PENDING:
                return existing
            join_request = _correct_pending_student_id(existing, student_id)
        else:
            try:
                with transaction.atomic():
                    join_request = CourseJoinRequest.objects.create(
                        registration=registration,
                        course=course,
                        student_id=student_id,
                    )
                    StudentRegistrationEvent.objects.create(
                        registration=registration,
                        join_request=join_request,
                        action=StudentRegistrationEvent.Action.SUBMITTED,
                    )
            except IntegrityError:
                # A concurrent submission won the unique-open-request race;
                # apply the same pending/ID rules to the winning row.
                existing = _locked_open_join_request(registration, course)
                if existing is None:
                    raise
                if existing.status != CourseJoinRequest.Status.PENDING:
                    return existing
                join_request = _correct_pending_student_id(existing, student_id)
    _sync_registration_student_id(registration, student_id)
    join_request = _maybe_auto_approve(join_request=join_request, invite=invite)
    from apps.notifications import services as notification_services

    notification_services.join_request_pending(join_request)
    return join_request


def _locked_registration(registration: StudentRegistration) -> StudentRegistration:
    return StudentRegistration.objects.select_for_update().get(pk=registration.pk)


def _locked_join_request(join_request: CourseJoinRequest) -> CourseJoinRequest:
    return CourseJoinRequest.objects.select_for_update().get(pk=join_request.pk)


def _event(
    registration: StudentRegistration,
    action: str,
    *,
    actor: User | None,
    join_request: CourseJoinRequest | None = None,
    enrollment: Enrollment | None = None,
    detail: str = "",
) -> None:
    StudentRegistrationEvent.objects.create(
        registration=registration,
        join_request=join_request,
        action=action,
        actor=actor,
        enrollment=enrollment,
        detail=detail[:255],
    )


def _resolve_learner_user(registration: StudentRegistration) -> User:
    """Return the login account an approval binds to the registration.

    The registration's own ``user`` link wins (a second course approval
    reuses the same account — multi-course reuse, ADR 0038 amendment). A
    new ``User`` is created with the registration's stored password hash
    when none exists. An existing user row for the claimed email is only
    reusable when it belongs to the learner-registration system (it backs
    some ``StudentRegistration``, e.g. a revoked claim re-registering);
    staff/superuser accounts and unrelated users always conflict —
    approval never attaches a registration to a pre-existing account.
    """
    user: User | None = None
    if registration.user_id is not None:
        user = User.objects.select_for_update().get(pk=registration.user_id)
    else:
        user = User.objects.select_for_update().filter(email=registration.email).first()
        if user is None:
            user = User(
                email=registration.email,
                first_name=registration.name[:150],
                is_active=True,
            )
            # The hash was produced by make_password at submission;
            # assigning it directly avoids re-hashing.
            user.password = registration.password_hash
            user.save()
            return user

    is_learner_account = StudentRegistration.objects.filter(user=user).exists()
    if user.is_staff or user.is_superuser or not is_learner_account:
        raise ConflictError("An account already exists for this email address.")
    # Reusing an existing learner account never rewrites its credentials
    # or profile: the user may have reset their password or edited their
    # name since the first approval, and a later course approval must not
    # roll those changes back to the self-asserted registration values.
    # ``is_active`` is restored only when the account holds no approved
    # links — the revoke → re-approve path — so an instructor/admin
    # deactivation of a still-linked account is not undone here.
    has_approved_links = CourseJoinRequest.objects.filter(
        registration__user=user, status=CourseJoinRequest.Status.APPROVED
    ).exists()
    if not has_approved_links and not user.is_active:
        user.is_active = True
        user.save(update_fields=["is_active"])
    return user


def _sync_registration_status(registration: StudentRegistration) -> None:
    """Re-derive claim-level status from its course join requests.

    ``approved`` while any join is approved; ``pending`` when approved
    links are gone but requests remain open; ``revoked`` when nothing
    approved or pending remains after having been approved.
    """
    statuses = set(
        CourseJoinRequest.objects.filter(registration=registration).values_list("status", flat=True)
    )
    if CourseJoinRequest.Status.APPROVED in statuses:
        new_status = StudentRegistration.Status.APPROVED
    elif CourseJoinRequest.Status.PENDING in statuses:
        new_status = StudentRegistration.Status.PENDING
    else:
        new_status = StudentRegistration.Status.REVOKED
    status_changed = registration.status != new_status
    if status_changed:
        registration.status = new_status
    # Claim-level decided_* tracks the decision behind the current status:
    # refreshed only when the derived status actually changes (e.g. revoke
    # → revoked records the revoking instructor), so a revoke that leaves
    # other courses approved keeps the original approver.
    update_fields = ["status"] if status_changed else []
    if status_changed:
        latest = (
            CourseJoinRequest.objects.filter(registration=registration, decided_at__isnull=False)
            .order_by("-decided_at", "-id")
            .first()
        )
        if latest is not None and (
            registration.decided_by_id != latest.decided_by_id
            or registration.decided_at != latest.decided_at
        ):
            registration.decided_by = latest.decided_by
            registration.decided_at = latest.decided_at
            update_fields += ["decided_by", "decided_at"]
    if update_fields:
        registration.save(update_fields=update_fields)


def _native_enrollment(
    *, course: Course, registration: StudentRegistration, user: User, student_id: str = ""
) -> Enrollment:
    """Find-or-create the CornMark-native roster row for a disconnected course.

    Courses with no LMS/LTI connection have no provider roster to pick
    from, so approval creates the learner's ``Enrollment`` directly: one
    ``Student`` per login user (``connection=None``, generated
    ``native-<user id>`` provider key) shared across disconnected courses,
    mirroring how provider students are shared across a connection's
    courses. ``login_id`` carries the claimed email for roster displays
    and search; it is never auto-approve evidence because it is
    self-asserted (``_auto_match_enrollment`` requires a provider
    connection). ``sis_user_id`` carries the join request's claimed
    student ID (ADR 0110) so exam packet matching gets institutional-ID
    evidence on unlinked courses; because the ``Student`` row is shared
    across the learner's disconnected courses, the latest non-empty
    approved claim wins. Roster sync never reconciles these rows because
    it scopes by ``student__connection``.
    """
    student, created = Student.objects.get_or_create(
        connection=None,
        provider_user_id=f"native-{user.pk}",
        defaults={
            "name": registration.name[:255],
            "login_id": registration.email[:255],
            "sis_user_id": student_id[:255] or None,
        },
    )
    identity_changed = student.name != registration.name[:255] or (
        student.login_id != registration.email[:255]
    )
    # A non-empty claimed student ID refreshes the shared identity like
    # name/login_id; an empty one (legacy join rows) never wipes it.
    if student_id and student.sis_user_id != student_id[:255]:
        student.sis_user_id = student_id[:255]
        identity_changed = True
    if not created and identity_changed:
        # The native identity is shared across disconnected courses, so a
        # re-registration with updated claims refreshes it everywhere —
        # the same role roster sync's identity update plays for provider
        # students.
        student.name = registration.name[:255]
        student.login_id = registration.email[:255]
        student.save(update_fields=["name", "login_id", "sis_user_id"])
    enrollment, created = Enrollment.objects.get_or_create(
        course=course,
        student=student,
        defaults={"state": Enrollment.State.ACTIVE},
    )
    if not created and enrollment.state != Enrollment.State.ACTIVE:
        enrollment.state = Enrollment.State.ACTIVE
        enrollment.save(update_fields=["state"])
    return enrollment


def approve_join_request(
    *,
    join_request: CourseJoinRequest,
    enrollment: Enrollment | None,
    actor: User | None,
    auto: bool = False,
) -> CourseJoinRequest:
    """Approve a pending join request and link it to a course enrollment.

    ``actor`` is the deciding instructor, or ``None`` for an auto-approve
    invite's roster match (``auto=True``, recorded on the request and the
    audit event). ``enrollment`` is the roster row the instructor picked;
    pass ``None`` only for courses with no LMS/LTI connection, where the
    service creates the learner's native enrollment instead — LMS-linked
    courses still require an explicit roster choice (the claimed
    email/name is never used to infer the link, ADR 0038). The enrollment
    must belong to the join's course and be active; the caller is
    responsible for having verified the actor is an instructor of that
    course. All state checks and writes serialize on the join request,
    registration, and enrollment rows, and the partial unique constraints
    make concurrent approvals of different requests to the same target
    fail closed.
    """
    try:
        with transaction.atomic():
            locked = _locked_join_request(join_request)
            if locked.status != CourseJoinRequest.Status.PENDING:
                raise ConflictError("This join request is no longer pending.")
            registration = _locked_registration(locked.registration)
            # One approved course link per claimed email: a second
            # registration row for the same email (e.g. after revoke →
            # re-register) must not double-link the same course.
            duplicate = (
                CourseJoinRequest.objects.filter(
                    course=locked.course,
                    status=CourseJoinRequest.Status.APPROVED,
                    registration__email=registration.email,
                )
                .exclude(pk=locked.pk)
                .exists()
            )
            if duplicate:
                raise ConflictError("This email already holds an approved link in this course.")
            user = _resolve_learner_user(registration)
            registration.user = user
            registration.save(update_fields=["user"])
            if enrollment is None:
                if locked.course.lms_connection_id is not None:
                    raise exceptions.ValidationError(
                        {"enrollment_id": "A roster enrollment is required for this course."}
                    )
                enrollment = _native_enrollment(
                    course=locked.course,
                    registration=registration,
                    user=user,
                    student_id=locked.student_id,
                )
            else:
                # Lock the enrollment row so its state cannot change between
                # this check and the commit (ADR 0038 approval/enrollment race).
                try:
                    enrollment = Enrollment.objects.select_for_update().get(pk=enrollment.pk)
                except Enrollment.DoesNotExist as exc:
                    raise ConflictError("The selected enrollment is no longer available.") from exc
                if enrollment.course_id != locked.course_id:
                    raise exceptions.ValidationError(
                        {"enrollment_id": "The selected enrollment is not in this course."}
                    )
                if enrollment.state != Enrollment.State.ACTIVE:
                    raise exceptions.ValidationError(
                        {"enrollment_id": "The selected enrollment is not active."}
                    )
            locked.enrollment = enrollment
            locked.status = CourseJoinRequest.Status.APPROVED
            locked.auto_approved = auto
            locked.decided_by = actor
            locked.decided_at = timezone.now()
            locked.save(
                update_fields=[
                    "enrollment",
                    "status",
                    "auto_approved",
                    "decided_by",
                    "decided_at",
                ]
            )
            # Claim-level status/decided_* always reflect this latest
            # decision — approving a second course updates them even when
            # the claim was already approved.
            registration.status = StudentRegistration.Status.APPROVED
            registration.decided_by = actor
            registration.decided_at = timezone.now()
            registration.save(update_fields=["status", "decided_by", "decided_at"])
            _event(
                registration,
                StudentRegistrationEvent.Action.APPROVED,
                actor=actor,
                join_request=locked,
                enrollment=enrollment,
                detail="auto-approved via roster match" if auto else "",
            )
            if not auto:
                # Roster-match auto-approval is instant feedback inside the
                # join flow; decision mail is reserved for staff decisions
                # (ADR 0140), where the learner is otherwise left waiting.
                from apps.notifications import services as notification_services

                notification_services.join_request_decided(locked)
            return locked
    except IntegrityError as exc:
        # Lost a race on the approved-enrollment unique index.
        raise ConflictError("This join request conflicts with an existing approved link.") from exc


def reject_join_request(*, join_request: CourseJoinRequest, actor: User) -> CourseJoinRequest:
    """Reject a pending join request. Rejection is terminal for the row;
    the registrant may submit a fresh join request for the same course."""
    with transaction.atomic():
        locked = _locked_join_request(join_request)
        if locked.status != CourseJoinRequest.Status.PENDING:
            raise ConflictError("This join request is no longer pending.")
        locked.status = CourseJoinRequest.Status.REJECTED
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.save(update_fields=["status", "decided_by", "decided_at"])
        _event(
            locked.registration,
            StudentRegistrationEvent.Action.REJECTED,
            actor=actor,
            join_request=locked,
        )
        from apps.notifications import services as notification_services

        notification_services.join_request_decided(locked)
        return locked


def cancel_join_request(*, join_request: CourseJoinRequest, actor: User) -> CourseJoinRequest:
    """Cancel a pending join request on the registrant's own behalf.

    Cancellation is terminal for the row like rejection, but the actor is
    the learner: instructors see a withdrawn request, not a decision
    against the registrant. Like rejection it does not touch claim-level
    status — other approved links keep the account active — and the
    registrant may submit a fresh join request for the same course.
    """
    with transaction.atomic():
        locked = _locked_join_request(join_request)
        if locked.status != CourseJoinRequest.Status.PENDING:
            raise ConflictError("This join request is no longer pending.")
        locked.status = CourseJoinRequest.Status.CANCELLED
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.save(update_fields=["status", "decided_by", "decided_at"])
        _event(
            locked.registration,
            StudentRegistrationEvent.Action.CANCELLED,
            actor=actor,
            join_request=locked,
        )
    # Only a self-cancel (learner endpoint) notifies staff as a withdrawal;
    # an admin-driven cancel records the admin as decider without sending
    # the registrant-withdrawal email.
    if locked.registration.user_id == actor.pk:
        from apps.notifications import services as notification_services

        notification_services.join_request_cancelled(locked)
    return locked


def sync_open_registration_password_hashes(user: User, *, actor: User | None) -> None:
    """Copy the account's current password hash onto its open claims.

    An open ``StudentRegistration`` claim's stored hash must match the
    account password, or an anonymous join submission that reuses the
    claim fails its ``existing_password`` proof — and worse, a stale hash
    keeps validating the *old* password. Every credential-write path
    (self-service change, admin password reset) must call this after
    ``user.password`` changes; the ``changepassword`` management command
    cannot be hooked and remains a documented bypass.
    """
    with transaction.atomic():
        registrations = StudentRegistration.objects.select_for_update().filter(
            user=user,
            status__in=(
                StudentRegistration.Status.PENDING,
                StudentRegistration.Status.APPROVED,
            ),
        )
        for registration in registrations:
            registration.password_hash = user.password
            registration.save(update_fields=["password_hash"])
            _event(
                registration,
                StudentRegistrationEvent.Action.EDITED,
                actor=actor,
                detail="password changed",
            )


PASSWORD_RESET_RESEND_COOLDOWN = timedelta(minutes=5)
PASSWORD_RESET_PROCESSING_LEASE = timedelta(minutes=5)
PASSWORD_RESET_DISPATCH_BACKOFF = timedelta(minutes=5)
PASSWORD_RESET_MAX_SEND_ATTEMPTS = 5
PASSWORD_RESET_TERMINAL_RETENTION = timedelta(hours=24)


def dispatch_password_reset(reset_request_id: int, *, initial: bool = False) -> None:
    """Publish one reset-delivery task with atomic publication fencing."""
    from apps.accounts.tasks import send_password_reset

    now = timezone.now()
    attempts = PasswordResetRequest.objects.filter(
        pk=reset_request_id,
        processed_at__isnull=True,
        failed_at__isnull=True,
    )
    if initial:
        updated = attempts.update(last_dispatch_at=now)
    else:
        dispatch_cutoff = now - PASSWORD_RESET_DISPATCH_BACKOFF
        retry_due = Q(next_retry_at__isnull=False, next_retry_at__lte=now)
        publication_due = (
            Q(last_dispatch_at__isnull=True) | Q(last_dispatch_at__lt=dispatch_cutoff) | retry_due
        )
        # Updating the attempt timestamp before publishing fences overlapping
        # sweeper executions: the loser's conditional update matches zero rows.
        # A due SMTP retry is consumed by this publication; if the broker
        # publish/message is lost, normal publication backoff still applies.
        updated = attempts.filter(publication_due).update(
            last_dispatch_at=now,
            next_retry_at=None,
        )
    if not updated:
        return
    try:
        send_password_reset.delay(reset_request_id)
    except Exception:
        # The row's dispatch_pending flag is the authoritative intent; the
        # beat sweeper republishes it after broker/transport recovery.
        logger.exception("password reset dispatch failed (request_id=%s)", reset_request_id)


def queue_password_reset(*, email: str, app_origin: str) -> None:
    """Record reset-delivery intent without exposing account existence.

    A row is created for known and unknown addresses alike. Unknown
    addresses have no user link and store no email; worker-side delivery
    rechecks that the linked account is still active before sending.
    """
    normalized = normalize_email_address(email)
    user = User.objects.filter(email=normalized, is_active=True).first()
    with transaction.atomic():
        reset_request = PasswordResetRequest.objects.create(user=user, app_origin=app_origin)
        transaction.on_commit(lambda: dispatch_password_reset(reset_request.pk, initial=True))


def _finish_password_reset(reset_request_id: int, *, sent: bool) -> bool:
    """Mark a claimed reset intent terminally handled."""
    now = timezone.now()
    update: dict[str, object] = {
        "processed_at": now,
        "dispatch_pending": False,
        "processing_started_at": None,
        "processing_task_id": "",
        "next_retry_at": None,
    }
    if sent:
        update["email_sent_at"] = now
    PasswordResetRequest.objects.filter(pk=reset_request_id).update(**update)
    return True


def _retry_or_fail_password_reset(reset_request: PasswordResetRequest, attempts: int) -> bool:
    """Schedule bounded SMTP redelivery or terminally fail the intent."""
    now = timezone.now()
    if attempts >= PASSWORD_RESET_MAX_SEND_ATTEMPTS:
        PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
            failed_at=now,
            send_attempts=attempts,
            dispatch_pending=False,
            processing_started_at=None,
            processing_task_id="",
            next_retry_at=None,
        )
        return False
    retry_seconds = min(60 * (2 ** (attempts - 1)), 1800)
    PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
        send_attempts=attempts,
        next_retry_at=now + timedelta(seconds=retry_seconds),
        processing_started_at=None,
        processing_task_id="",
        dispatch_pending=True,
    )
    return False


def process_password_reset_request(
    reset_request_id: int, *, processing_task_id: str | None = None
) -> bool:
    """Deliver one persisted reset request with task-fenced lease/retry.

    The atomic claim guards duplicate concurrent deliveries. A broker
    redelivery retains Celery's original task ID, so it can reclaim a
    fresh lease abandoned by the worker that died handling that same
    delivery; a separately published duplicate has a different task ID
    and remains fenced until the lease expires. Unknown,
    inactive, coalesced, and cooldown-suppressed requests are terminal
    no-ops. Locally observed SMTP failure is retried through the sweeper;
    if the worker dies after SMTP acceptance but before recording success,
    at-least-once recovery can legitimately send a duplicate email.
    """
    now = timezone.now()
    lease_cutoff = now - PASSWORD_RESET_PROCESSING_LEASE
    task_id = processing_task_id or f"direct:{uuid.uuid4()}"
    claimable = (
        Q(processing_started_at__isnull=True)
        | Q(processing_started_at__lt=lease_cutoff)
        | Q(processing_task_id=task_id)
    )
    retry_due = Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)
    claimed = (
        PasswordResetRequest.objects.filter(
            pk=reset_request_id,
            processed_at__isnull=True,
            failed_at__isnull=True,
        )
        .filter(claimable)
        .filter(retry_due)
        .update(
            processing_started_at=now,
            processing_task_id=task_id,
            dispatch_pending=False,
        )
    )
    if not claimed:
        return False
    reset_request = (
        PasswordResetRequest.objects.select_related("user").filter(pk=reset_request_id).first()
    )
    if reset_request is None:
        return False

    user = reset_request.user
    should_send = user is not None and user.is_active
    if should_send:
        assert user is not None
        cooldown_cutoff = now - PASSWORD_RESET_RESEND_COOLDOWN
        recently_sent = (
            PasswordResetRequest.objects.filter(
                user=user,
                email_sent_at__gte=cooldown_cutoff,
            )
            .exclude(pk=reset_request.pk)
            .exists()
        )
        older_open = Q(user=user, processed_at__isnull=True, failed_at__isnull=True) & (
            Q(created_at__lt=reset_request.created_at)
            | (Q(created_at=reset_request.created_at) & Q(pk__lt=reset_request.pk))
        )
        coalesced = PasswordResetRequest.objects.filter(older_open).exists()
        if coalesced:
            # Keep this row as a backup rather than consuming it: if the
            # oldest intent exhausts its SMTP retries, this one can still
            # deliver; if the oldest succeeds, the cooldown suppresses it.
            PasswordResetRequest.objects.filter(pk=reset_request.pk).update(
                next_retry_at=now + PASSWORD_RESET_DISPATCH_BACKOFF,
                processing_started_at=None,
                processing_task_id="",
                dispatch_pending=True,
            )
            return False
        should_send = not recently_sent

    if not should_send:
        return _finish_password_reset(reset_request.pk, sent=False)

    assert user is not None
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    reset_url = f"{reset_request.app_origin}/reset-password/{uid}/{token}"
    body = (
        "A password reset was requested for this CornMark account.\n\n"
        f"Reset your password: {reset_url}\n\n"
        "This link expires after a limited time and can be used once. "
        "If you did not request a password reset, you can ignore this email."
    )
    try:
        send_mail(
            "Reset your CornMark password",
            body,
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )
    except Exception:
        logger.exception("password reset email failed (user_id=%s)", user.pk)
        return _retry_or_fail_password_reset(reset_request, reset_request.send_attempts + 1)
    return _finish_password_reset(reset_request.pk, sent=True)


def sweep_password_reset_dispatches() -> int:
    """Republish lost/stalled reset deliveries and purge old terminal rows.

    Publication attempts are fenced and backed off so worker outages can
    only add queued broker messages at the sweeper's bounded retry rate.
    Rows claimed by a live worker are left alone; stale claims are
    republished after the processing lease. Terminal rows
    are retained briefly for duplicate-delivery idempotence/debugging and
    then purged so this public endpoint cannot grow the table indefinitely.
    """
    now = timezone.now()
    terminal_cutoff = now - PASSWORD_RESET_TERMINAL_RETENTION
    PasswordResetRequest.objects.filter(
        Q(processed_at__lt=terminal_cutoff) | Q(failed_at__lt=terminal_cutoff)
    ).delete()

    created_cutoff = now - timedelta(seconds=60)
    dispatch_cutoff = now - PASSWORD_RESET_DISPATCH_BACKOFF
    lease_cutoff = now - PASSWORD_RESET_PROCESSING_LEASE
    retry_due = Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)
    active_claim = Q(
        processing_started_at__isnull=False,
        processing_started_at__gte=lease_cutoff,
    )
    dispatch_stale = (
        Q(last_dispatch_at__isnull=True)
        | Q(last_dispatch_at__lt=dispatch_cutoff)
        | Q(next_retry_at__isnull=False)
    )
    publication_due = (
        Q(dispatch_pending=True, created_at__lt=created_cutoff)
        & retry_due
        & dispatch_stale
        & ~active_claim
    )
    stale_processing = Q(processing_started_at__lt=lease_cutoff) & retry_due & dispatch_stale
    request_ids = list(
        PasswordResetRequest.objects.filter(
            processed_at__isnull=True,
            failed_at__isnull=True,
        )
        .filter(publication_due | stale_processing)
        .values_list("pk", flat=True)[:100]
    )
    for request_id in request_ids:
        dispatch_password_reset(request_id)
    return len(request_ids)


def user_for_password_reset(uid: str) -> User | None:
    """Resolve the active account encoded in a password-reset link."""
    try:
        user_pk = force_str(urlsafe_base64_decode(uid))
    except (TypeError, ValueError, OverflowError, UnicodeDecodeError):
        return None
    if not user_pk.isdigit():
        return None
    user_pk_int = int(user_pk)
    # PostgreSQL bigint range: malformed/oversized numeric input is simply
    # an invalid link, never a database conversion error.
    if user_pk_int <= 0 or user_pk_int > 9223372036854775807:
        return None
    return User.objects.filter(pk=user_pk_int, is_active=True).first()


def reset_password_with_token(*, uid: str, token: str, new_password: str) -> User:
    """Reset an account password when its signed one-time token is valid.

    The credential write shares the registration-hash invariant with the
    authenticated password-change path. Changing the hash invalidates all
    existing Django sessions for the account.
    """
    user = user_for_password_reset(uid)
    if user is None or not default_token_generator.check_token(user, token):
        raise exceptions.ValidationError(
            "This password reset link is invalid or expired. Request a new one."
        )
    try:
        password_validation.validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        raise exceptions.ValidationError({"new_password": list(exc.messages)}) from exc
    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=["password"])
        sync_open_registration_password_hashes(user, actor=None)
    return user


def change_password(*, user: User, current_password: str, new_password: str) -> None:
    """Change a signed-in account's password after verifying the current one.

    The caller (the ``auth/me/password/`` endpoint) has already validated
    ``new_password`` against Django's password validators; this service owns
    the credential write and the registration-hash sync so every path shares
    the same invariant: an open ``StudentRegistration`` claim's stored hash
    must match the account password.
    """
    if not user.check_password(current_password):
        raise exceptions.ValidationError({"current_password": "The current password is incorrect."})
    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=["password"])
        sync_open_registration_password_hashes(user, actor=user)


def revoke_join_request(*, join_request: CourseJoinRequest, actor: User) -> CourseJoinRequest:
    """Revoke an approved join request.

    The login is deactivated only when no approved join requests remain
    for the user across all of their registrations — revoking one course
    never cuts access to another. ``is_active=False`` takes effect on
    subsequent requests: Django's session auth resolves inactive users as
    anonymous. Links are kept for audit; learner-scope querysets filter on
    join-request ``status=approved`` so access ends immediately.
    """
    with transaction.atomic():
        locked = _locked_join_request(join_request)
        if locked.status != CourseJoinRequest.Status.APPROVED:
            raise ConflictError("Only an approved join request can be revoked.")
        locked.status = CourseJoinRequest.Status.REVOKED
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.save(update_fields=["status", "decided_by", "decided_at"])
        enrollment = locked.enrollment
        if (
            enrollment is not None
            and enrollment.student.connection_id is None
            and not enrollment.student.manually_added
            and not CourseJoinRequest.objects.filter(
                enrollment=enrollment,
                status=CourseJoinRequest.Status.APPROVED,
            )
            .exclude(pk=locked.pk)
            .exists()
        ):
            # Join-created native enrollments (ADR 0109) exist only because
            # an approved join created them — there is no provider roster to
            # keep them active. Deactivate so revoked learners leave
            # active-roster surfaces (matching candidates, roster lists);
            # re-approval reactivates via _native_enrollment. Staff-entered
            # manual rows (ADR 0130) predate the join and remain active.
            enrollment.state = Enrollment.State.INACTIVE
            enrollment.save(update_fields=["state"])
        registration = _locked_registration(locked.registration)
        _event(
            registration,
            StudentRegistrationEvent.Action.REVOKED,
            actor=actor,
            join_request=locked,
            enrollment=locked.enrollment,
        )
        _sync_registration_status(registration)
        user_id = registration.user_id
        if user_id is not None:
            has_approved_links = CourseJoinRequest.objects.filter(
                registration__user_id=user_id,
                status=CourseJoinRequest.Status.APPROVED,
            ).exists()
            if not has_approved_links:
                user = User.objects.select_for_update().get(pk=user_id)
                user.is_active = False
                user.save(update_fields=["is_active"])
        return locked
