"""Student-registration domain rules (M5, ADR 0038).

All registration lifecycle mutations go through these services so the
public endpoint, the instructor approval API, and any future callers
share the same invariants: at most one open registration per email, only
pending registrations can be approved/rejected, only approved
registrations can be revoked, and every transition is serialized on the
registration row and audited.
"""

from django.contrib.auth.hashers import make_password
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import exceptions

from apps.accounts.managers import normalize_email_address
from apps.accounts.models import StudentRegistration, StudentRegistrationEvent, User
from apps.lms.models import Enrollment
from config.exceptions import ConflictError


def _open_registration(email: str) -> StudentRegistration | None:
    """Return the pending/approved registration for a normalized email."""
    return StudentRegistration.objects.filter(
        email=email,
        status__in=(
            StudentRegistration.Status.PENDING,
            StudentRegistration.Status.APPROVED,
        ),
    ).first()


def submit_registration(*, email: str, name: str, password: str) -> StudentRegistration:
    """Record a self-asserted registration. Idempotent per open email.

    No ``User`` is created here — the password is stored only as a Django
    hash on the registration, so nothing can authenticate until an
    instructor approves. A second submission for an email with an open
    (pending or approved) registration returns the existing row; the API
    response is uniform either way so submissions reveal nothing about
    existing accounts or registrations.
    """
    normalized = normalize_email_address(email)
    existing = _open_registration(normalized)
    if existing is not None:
        return existing
    try:
        with transaction.atomic():
            registration = StudentRegistration.objects.create(
                email=normalized,
                name=name.strip(),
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
            return existing
        raise


def _locked_registration(registration: StudentRegistration) -> StudentRegistration:
    return StudentRegistration.objects.select_for_update().get(pk=registration.pk)


def _decide(
    registration: StudentRegistration,
    *,
    status: str,
    actor: User,
    action: str,
    enrollment: Enrollment | None = None,
) -> None:
    registration.status = status
    registration.decided_by = actor
    registration.decided_at = timezone.now()
    registration.save(update_fields=["status", "decided_by", "decided_at", "user", "enrollment"])
    StudentRegistrationEvent.objects.create(
        registration=registration,
        action=action,
        actor=actor,
        enrollment=enrollment,
    )


def _resolve_learner_user(registration: StudentRegistration) -> User:
    """Return the login account an approval binds to the registration.

    A new ``User`` is created with the registration's stored password
    hash. If a user row already exists for the claimed email it is only
    reusable when it was itself created by a revoked registration (same
    claimed identity re-registering); staff/superuser accounts and
    unrelated users always conflict — approval never attaches a
    registration to a pre-existing account.
    """
    user: User | None = User.objects.filter(email=registration.email).first()
    if user is None:
        user = User(
            email=registration.email,
            first_name=registration.name[:150],
            is_active=True,
        )
        # The hash was produced by make_password at submission; assigning
        # it directly avoids re-hashing (which would change the value).
        user.password = registration.password_hash
        user.save()
        return user

    was_revoked_learner = StudentRegistration.objects.filter(
        user=user, status=StudentRegistration.Status.REVOKED
    ).exists()
    if user.is_staff or user.is_superuser or not was_revoked_learner:
        raise ConflictError("An account already exists for this email address.")
    user.password = registration.password_hash
    user.first_name = registration.name[:150]
    user.is_active = True
    user.save(update_fields=["password", "first_name", "is_active"])
    return user


def approve_registration(
    *, registration: StudentRegistration, enrollment: Enrollment, actor: User
) -> StudentRegistration:
    """Approve a pending registration and link it to a roster enrollment.

    The enrollment must be active; the caller is responsible for having
    verified the actor is an instructor of the enrollment's course. All
    state checks and writes serialize on the registration row and the
    enrollment row (a concurrent roster-sync state change cannot slip
    between the check and the commit), and the partial unique
    constraints on ``enrollment``/``user`` make concurrent approvals of
    different registrations to the same target fail closed.
    """
    try:
        with transaction.atomic():
            locked = _locked_registration(registration)
            if locked.status != StudentRegistration.Status.PENDING:
                raise ConflictError("This registration is no longer pending.")
            # Lock the enrollment row so its state cannot change between
            # this check and the commit (ADR 0038 approval/enrollment race).
            try:
                enrollment = Enrollment.objects.select_for_update().get(pk=enrollment.pk)
            except Enrollment.DoesNotExist as exc:
                raise ConflictError("The selected enrollment is no longer available.") from exc
            if enrollment.state != Enrollment.State.ACTIVE:
                raise exceptions.ValidationError(
                    {"enrollment_id": "The selected enrollment is not active."}
                )
            locked.user = _resolve_learner_user(locked)
            locked.enrollment = enrollment
            _decide(
                locked,
                status=StudentRegistration.Status.APPROVED,
                actor=actor,
                action=StudentRegistrationEvent.Action.APPROVED,
                enrollment=enrollment,
            )
            return locked
    except IntegrityError as exc:
        # Lost a race on the approved-enrollment/user unique indexes.
        raise ConflictError("This registration conflicts with an existing approved link.") from exc


def reject_registration(*, registration: StudentRegistration, actor: User) -> StudentRegistration:
    """Reject a pending registration. Rejection is terminal for the row;
    the registrant may submit a fresh registration."""
    with transaction.atomic():
        locked = _locked_registration(registration)
        if locked.status != StudentRegistration.Status.PENDING:
            raise ConflictError("This registration is no longer pending.")
        _decide(
            locked,
            status=StudentRegistration.Status.REJECTED,
            actor=actor,
            action=StudentRegistrationEvent.Action.REJECTED,
        )
        return locked


def revoke_registration(*, registration: StudentRegistration, actor: User) -> StudentRegistration:
    """Revoke an approved registration, disabling its login account.

    ``is_active=False`` takes effect on subsequent requests: Django's
    session auth resolves inactive users as anonymous. The user/enrollment
    links are kept for audit; learner-scope querysets filter on
    ``status=approved`` so access ends immediately.
    """
    with transaction.atomic():
        locked = _locked_registration(registration)
        if locked.status != StudentRegistration.Status.APPROVED:
            raise ConflictError("Only an approved registration can be revoked.")
        _decide(
            locked,
            status=StudentRegistration.Status.REVOKED,
            actor=actor,
            action=StudentRegistrationEvent.Action.REVOKED,
        )
        if locked.user_id is not None:
            user = User.objects.select_for_update().get(pk=locked.user_id)
            user.is_active = False
            user.save(update_fields=["is_active"])
        return locked
