"""Course-membership domain rules.

All membership mutations go through these services so the API, admin, and
future management commands share the same invariants: staff membership is
course-scoped, manual account creation uses passwordless reset delivery,
the final instructor cannot be removed or demoted, and mutations serialize
on the course row.
"""

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from rest_framework import exceptions

from apps.accounts import services as account_services
from apps.accounts.managers import normalize_email_address
from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.courses import regrade_windows
from apps.courses.models import Course, CourseMember, CourseMemberRemoval
from apps.lms.models import Enrollment, Student
from config.exceptions import ConflictError

if TYPE_CHECKING:
    from django.db.models import QuerySet


def membership_for(user: User, course: Course) -> CourseMember | None:
    return CourseMember.objects.filter(course=course, user=user).first()


def courses_for_user(user: User) -> "QuerySet[Course]":
    return Course.objects.filter(members__user=user).distinct()


def learner_enrollments_for_user(user: User) -> "QuerySet[Enrollment]":
    """Roster enrollments backing the user's approved course joins.

    This is the entire learner scope for M5 (ADR 0038): an approved
    student reaches only their linked enrollments' courses and, in later
    phases, those courses' code-project surfaces. Learners hold no
    ``CourseMember`` row, so every staff queryset above continues to
    exclude them; revocation takes effect because the join request's
    status leaves ``approved``.
    """
    return (
        Enrollment.objects.filter(
            join_requests__registration__user=user,
            join_requests__status=CourseJoinRequest.Status.APPROVED,
        )
        .select_related("student", "course")
        .distinct()
        .order_by("student__name", "id")
    )


def learner_courses_for_user(user: User) -> "QuerySet[Course]":
    """Courses a learner may see code-project surfaces for (M5, ADR 0038)."""
    return Course.objects.filter(enrollments__in=learner_enrollments_for_user(user)).distinct()


def learner_enrollment_for(user: User, course: Course) -> Enrollment | None:
    """The learner's active roster enrollment backing an approved
    registration in ``course`` (ADR 0038). ``None`` for everyone else —
    callers translate that to 404 so scope is never leaked."""
    return (
        Enrollment.objects.filter(
            course=course,
            state=Enrollment.State.ACTIVE,
            join_requests__registration__user=user,
            join_requests__status=CourseJoinRequest.Status.APPROVED,
        )
        .select_related("student", "course")
        .first()
    )


def create_course(
    *,
    creator: User,
    name: str,
    description: str | None = None,
    term: str | None = None,
    year: int | None = None,
) -> tuple[Course, CourseMember]:
    """Create a CornMark-native course with no LMS/LTI connection.

    Any authenticated account that is not a learner-registration account
    may create a course and becomes its instructor — the disconnected
    alternative to importing a course from an LMS sync or LTI launch.
    ``lms_connection``/``external_course_id`` stay null, so sync, roster
    import, and grade export remain unavailable until the course is later
    linked (an LTI deep link sets the connection fields on launch). The
    supplied details are stored as instructor-owned overrides — there is
    no provider default for a manual course to fall back to, and keeping
    the name as an override preserves it if a provider name ever lands.
    """
    if StudentRegistration.objects.filter(user=creator).exists():
        raise exceptions.PermissionDenied("Student accounts cannot create courses.")
    with transaction.atomic():
        course = Course.objects.create(
            name=name,
            name_override=name,
            description_override=description,
            term_override=term,
            year_override=year,
        )
        member = CourseMember.objects.create(
            course=course, user=creator, role=CourseMember.Role.INSTRUCTOR
        )
        return course, member


def instructor_count(course: Course) -> int:
    return CourseMember.objects.filter(course=course, role=CourseMember.Role.INSTRUCTOR).count()


def _assert_instructor_remains(course: Course) -> None:
    if instructor_count(course) <= 1:
        raise ConflictError("A course must keep at least one instructor.")


def _raise_if_learner_backed_account(user: User) -> None:
    """Keep the distinct learner-login boundary intact for staff grants."""
    if StudentRegistration.objects.filter(user=user).exists():
        raise exceptions.ValidationError(
            {
                "email": (
                    "This email belongs to a learner account and cannot be added as course staff."
                )
            }
        )


def add_member(*, course: Course, email: str, role: str) -> CourseMember:
    """Add an existing user to a course. Only pre-created accounts qualify."""
    with transaction.atomic():
        # Serialize on the user row shared with learner-join approval before
        # checking account type, then on the course row (same lock
        # remove_member and change_role take) so concurrent add/remove or
        # approval cannot interleave between the checks and the insert.
        user = User.objects.select_for_update().filter(email=normalize_email_address(email)).first()
        if user is None:
            raise exceptions.ValidationError({"email": "No account exists for this email address."})
        _raise_if_learner_backed_account(user)
        locked_course = Course.objects.select_for_update().get(pk=course.pk)
        if CourseMember.objects.filter(course=locked_course, user=user).exists():
            raise ConflictError("This user is already a member of the course.")
        # An explicit instructor re-add clears any prior removal tombstone
        # so LMS sync may manage this membership again.
        CourseMemberRemoval.objects.filter(course=locked_course, user=user).delete()
        try:
            return CourseMember.objects.create(
                course=locked_course,
                user=user,
                role=role,
                manually_added=True,
            )
        except IntegrityError as exc:
            # A member row created outside the course lock (e.g. LMS
            # sync) raced us; surface the same conflict as the check above.
            raise ConflictError("This user is already a member of the course.") from exc


@dataclass(frozen=True)
class ManualRosterAddResult:
    """Outcome of one instructor-entered roster addition (ADR 0129)."""

    role: str
    enrollment: Enrollment | None
    member: CourseMember | None
    account_created: bool
    password_reset_queued: bool


def _split_display_name(name: str) -> tuple[str, str]:
    """Initialize Django first/last names from one display-name input."""
    parts = name.strip().split(None, 1)
    first = parts[0][:150] if parts else ""
    last = parts[1][:150] if len(parts) > 1 else ""
    return first, last


def _get_or_create_passwordless_user(*, email: str, name: str) -> tuple[User, bool]:
    """Return an active-account candidate, creating it without a password.

    User email uniqueness is global rather than course-scoped, so the
    course-row lock cannot serialize concurrent first adds of the same
    staff email in different courses. The nested savepoint plus retry
    handles both race outcomes: if the concurrent creator commits we use
    that row; if it rolls back we retry the insert ourselves.
    """
    normalized = normalize_email_address(email)
    for _attempt in range(2):
        existing = User.objects.filter(email=normalized).first()
        if existing is not None:
            return existing, False
        first_name, last_name = _split_display_name(name)
        user = User(email=normalized, first_name=first_name, last_name=last_name)
        user.set_password(None)
        try:
            with transaction.atomic():
                user.save()
            return user, True
        except IntegrityError:
            continue
    existing = User.objects.filter(email=normalized).first()
    if existing is not None:
        return existing, False
    raise ConflictError("Could not create the staff account; please try again.")


def add_manual_student_enrollment(
    *, course: Course, name: str, email: str, sis_user_id: str | None
) -> Enrollment:
    """Create or reactivate a staff-entered CornMark-native learner row.

    Manual rows deliberately use ``connection=None`` like join-created
    native learners, but carry ``manually_added=True`` and a random
    ``manual-…`` provider key rather than a login-user-derived key. The
    course-row lock makes duplicate detection/insertion atomic against
    concurrent manual additions in the same course. Provider-synced rows
    are never rewritten here; LMS sync remains their owner.
    """
    normalized = normalize_email_address(email)
    clean_name = name.strip()[:255]
    clean_sis = (sis_user_id or "").strip()[:255] or None
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=course.pk)
        duplicate = (
            Enrollment.objects.filter(
                course=locked_course,
                student__login_id__iexact=normalized,
            )
            .select_related("student")
            .first()
        )
        if duplicate is not None:
            student = duplicate.student
            detail = "A roster row already uses this login ID."
            if student.connection_id is None and student.manually_added:
                if duplicate.state == Enrollment.State.ACTIVE:
                    raise ConflictError(detail, payload={"field_errors": {"email": [detail]}})
                student.name = clean_name
                student.login_id = normalized[:255]
                student.sis_user_id = clean_sis
                student.save(update_fields=["name", "login_id", "sis_user_id"])
                duplicate.state = Enrollment.State.ACTIVE
                duplicate.save(update_fields=["state"])
                return duplicate
            raise ConflictError(detail, payload={"field_errors": {"email": [detail]}})
        student = Student.objects.create(
            connection=None,
            provider_user_id=f"manual-{uuid.uuid4().hex}",
            name=clean_name,
            login_id=normalized[:255],
            sis_user_id=clean_sis,
            manually_added=True,
        )
        return Enrollment.objects.create(
            course=locked_course,
            student=student,
            state=Enrollment.State.ACTIVE,
        )


def add_manual_staff_member(
    *,
    course: Course,
    name: str,
    email: str,
    role: str,
    sis_user_id: str | None,
    app_origin: str,
) -> tuple[CourseMember, bool]:
    """Add course staff, creating a passwordless login account if needed.

    Returns ``(member, account_created)``. New accounts cannot authenticate
    until the recipient completes the queued reset flow. Existing account
    profile names are deliberately not overwritten by one course's
    instructor: the supplied name initializes only a newly created user.
    """
    normalized = normalize_email_address(email)
    clean_sis = (sis_user_id or "").strip()[:255] or None
    with transaction.atomic():
        user, account_created = _get_or_create_passwordless_user(email=normalized, name=name)
        user = User.objects.select_for_update().get(pk=user.pk)
        if not user.is_active:
            raise exceptions.ValidationError(
                {"email": "This account is inactive; ask a superadmin to reactivate it."}
            )
        _raise_if_learner_backed_account(user)
        locked_course = Course.objects.select_for_update().get(pk=course.pk)
        if CourseMember.objects.filter(course=locked_course, user=user).exists():
            detail = "This user is already a member of the course."
            raise ConflictError(detail, payload={"field_errors": {"email": [detail]}})
        CourseMemberRemoval.objects.filter(course=locked_course, user=user).delete()
        try:
            member = CourseMember.objects.create(
                course=locked_course,
                user=user,
                role=role,
                sis_user_id=clean_sis,
                manually_added=True,
            )
        except IntegrityError as exc:
            detail = "This user is already a member of the course."
            raise ConflictError(detail, payload={"field_errors": {"email": [detail]}}) from exc
        if account_created:
            account_services.queue_password_reset(email=user.email, app_origin=app_origin)
        return member, account_created


def add_manual_roster_entry(
    *,
    course: Course,
    name: str,
    role: str,
    email: str,
    sis_user_id: str | None,
    app_origin: str,
) -> ManualRosterAddResult:
    """Add the instructor-entered person in the requested course role."""
    name = name.strip()
    if not name:
        raise exceptions.ValidationError({"name": "Enter a name."})
    if role == "student":
        enrollment = add_manual_student_enrollment(
            course=course, name=name, email=email, sis_user_id=sis_user_id
        )
        return ManualRosterAddResult(
            role=role,
            enrollment=enrollment,
            member=None,
            account_created=False,
            password_reset_queued=False,
        )
    if role in CourseMember.Role.values:
        member, account_created = add_manual_staff_member(
            course=course,
            name=name,
            email=email,
            role=role,
            sis_user_id=sis_user_id,
            app_origin=app_origin,
        )
        return ManualRosterAddResult(
            role=role,
            enrollment=None,
            member=member,
            account_created=account_created,
            password_reset_queued=account_created,
        )
    raise exceptions.ValidationError({"role": "Unknown roster role."})


def change_role(*, member: CourseMember, role: str) -> CourseMember:
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=member.course_id)
        locked_member = CourseMember.objects.select_for_update().get(pk=member.pk)
        if (
            locked_member.role == CourseMember.Role.INSTRUCTOR
            and role != CourseMember.Role.INSTRUCTOR
        ):
            _assert_instructor_remains(locked_course)
        locked_member.role = role
        locked_member.save(update_fields=["role"])
        return locked_member


def update_course_settings(*, course: Course, data: dict[str, Any]) -> Course:
    """Apply instructor course-settings overrides.

    Each provided key sets the matching ``*_override`` field; an explicit
    ``None`` clears the override so the effective value falls back to the
    LMS-synced default. A submitted value equal to the current LMS default
    is also stored as ``None`` — there is no reason to freeze today's
    provider value as an override that would stop tracking future syncs.
    """
    with transaction.atomic():
        locked = Course.objects.select_for_update().get(pk=course.pk)
        if "name" in data:
            value = data["name"]
            locked.name_override = None if value is None or value == locked.name else value
        if "description" in data:
            value = data["description"]
            locked.description_override = (
                None if value is None or value == locked.lms_description else value
            )
        if "term" in data:
            value = data["term"]
            lms_term = locked.lms_term or None
            locked.term_override = None if value is None or value == lms_term else value
        if "year" in data:
            value = data["year"]
            locked.year_override = None if value is None or value == locked.lms_year else value
        if "anonymous_grading" in data:
            locked.anonymous_grading = bool(data["anonymous_grading"])
        if "rubric_default_scoring_mode" in data:
            locked.rubric_default_scoring_mode = data["rubric_default_scoring_mode"]
        if "rubric_default_allow_negative" in data:
            locked.rubric_default_allow_negative = bool(data["rubric_default_allow_negative"])
        if "rubric_default_allow_over_max" in data:
            locked.rubric_default_allow_over_max = bool(data["rubric_default_allow_over_max"])
        if "regrade_request_window_days" in data:
            days = regrade_windows.validate_regrade_window_days(
                data["regrade_request_window_days"], field="regrade_request_window_days"
            )
            if days is None:
                raise exceptions.ValidationError(
                    {"regrade_request_window_days": "This field may not be null."}
                )
            locked.regrade_request_window_days = days
        if "regrade_request_window_unlimited" in data:
            locked.regrade_request_window_unlimited = bool(data["regrade_request_window_unlimited"])
        locked.save()
        return locked


def acknowledge_roster_review(*, course: Course, enrollment_ids: list[int] | None = None) -> int:
    """Clear ``needs_review`` flags after instructor review.

    ``enrollment_ids=None`` clears every flagged enrollment in the course;
    otherwise only the named rows are cleared. Ids outside the course are
    rejected before any write. Returns the number of flags cleared.

    Acknowledgment is not synchronized with an in-flight roster sync: a
    sync committing between the instructor's review and this update can
    have its fresh flag cleared unseen — the window is one request and any
    later sync re-flags the change.
    """
    flagged = Enrollment.objects.filter(course=course, needs_review=True)
    if enrollment_ids is None:
        return flagged.update(needs_review=False)
    ids = list(dict.fromkeys(enrollment_ids))
    if not ids:
        raise exceptions.ValidationError({"enrollment_ids": "No enrollments selected."})
    found = set(Enrollment.objects.filter(course=course, pk__in=ids).values_list("pk", flat=True))
    if found != set(ids):
        raise exceptions.ValidationError({"enrollment_ids": "Unknown enrollment for this course."})
    return flagged.filter(pk__in=ids).update(needs_review=False)


def remove_member(*, member: CourseMember) -> None:
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=member.course_id)
        locked_member = CourseMember.objects.select_for_update().get(pk=member.pk)
        if locked_member.role == CourseMember.Role.INSTRUCTOR:
            _assert_instructor_remains(locked_course)
        CourseMemberRemoval.objects.get_or_create(
            course=locked_member.course, user=locked_member.user
        )
        locked_member.delete()
