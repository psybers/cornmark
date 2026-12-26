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

from django.apps import apps
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import ForeignKey, ManyToManyField, Model, OneToOneField
from rest_framework import exceptions

from apps.accounts import services as account_services
from apps.accounts.managers import normalize_email_address
from apps.accounts.models import CourseJoinRequest, StudentRegistration, User
from apps.courses import regrade_windows
from apps.courses.models import Course, CourseMember, CourseMemberRemoval
from apps.lms.models import Enrollment, StaffEnrollment, Student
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
        # remove_member and update_member take) so concurrent add/remove or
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
    """Outcome of one instructor-entered roster addition (ADR 0130)."""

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


def _lock_enrollment_row(enrollment: Enrollment, course: Course) -> Enrollment:
    try:
        return (
            Enrollment.objects.select_for_update()
            .select_related("student")
            .get(pk=enrollment.pk, course=course)
        )
    except Enrollment.DoesNotExist as exc:
        raise exceptions.NotFound("Roster enrollment not found.") from exc


def _lock_staff_enrollment_row(staff_enrollment: StaffEnrollment) -> StaffEnrollment:
    try:
        return StaffEnrollment.objects.select_for_update().get(pk=staff_enrollment.pk)
    except StaffEnrollment.DoesNotExist as exc:
        raise exceptions.NotFound("Provider staff roster row not found.") from exc


def _lock_member_row(member: CourseMember) -> CourseMember:
    try:
        return CourseMember.objects.select_for_update().get(pk=member.pk)
    except CourseMember.DoesNotExist as exc:
        raise exceptions.NotFound("Course member not found.") from exc


def update_manual_student_enrollment(*, enrollment: Enrollment, data: dict[str, Any]) -> Enrollment:
    """Edit a CornMark-native manual student roster row (ADR 0131).

    Provider-backed rows are deliberately read-only here because roster sync
    owns their identity fields. Editing is serialized with manual additions
    on the course row, and login-ID collision detection excludes the row
    being edited.
    """
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=enrollment.course_id)
        locked = _lock_enrollment_row(enrollment, locked_course)
        student = locked.student
        if student.connection_id is not None or not student.manually_added:
            raise exceptions.ValidationError(
                "Only manually added student roster rows can be edited."
            )

        student_updates: list[str] = []
        if "name" in data:
            clean_name = str(data["name"]).strip()[:255]
            if not clean_name:
                raise exceptions.ValidationError({"name": "Enter a name."})
            student.name = clean_name
            student_updates.append("name")
        if "email" in data:
            normalized = normalize_email_address(str(data["email"]))
            duplicate = (
                Enrollment.objects.filter(
                    course=locked_course,
                    student__login_id__iexact=normalized,
                )
                .exclude(pk=locked.pk)
                .first()
            )
            if duplicate is not None:
                detail = "A roster row already uses this login ID."
                raise ConflictError(detail, payload={"field_errors": {"email": [detail]}})
            student.login_id = normalized[:255]
            student_updates.append("login_id")
        if "sis_user_id" in data:
            student.sis_user_id = str(data.get("sis_user_id") or "").strip()[:255] or None
            student_updates.append("sis_user_id")
        if student_updates:
            student.save(update_fields=student_updates)
        return locked


def _enrollment_dependency_fields() -> list[tuple[type[Model], str]]:
    """All concrete forward fields that reference ``Enrollment``.

    ``Model._meta.related_objects`` omits relations hidden with
    ``related_name="+"``, but those references are exactly the kind of
    match/export/audit evidence ADR 0131 must preserve. Scanning forward
    fields catches hidden and future dependencies alike; reverse objects
    are skipped so hidden relations do not need a public accessor.
    """
    dependencies: list[tuple[type[Model], str]] = []
    for model in apps.get_models(include_auto_created=True):
        for field in model._meta.get_fields(include_hidden=True):
            if field.auto_created:
                continue
            remote = getattr(field, "remote_field", None)
            if remote is None or remote.model is not Enrollment:
                continue
            if isinstance(field, (ForeignKey, OneToOneField)):
                dependencies.append((model, field.attname))
            elif isinstance(field, ManyToManyField):
                dependencies.append((model, field.name))
    return dependencies


def _enrollment_has_dependencies(enrollment: Enrollment) -> bool:
    """Whether any workflow/history row references this enrollment."""
    return any(
        model._base_manager.filter(**{lookup: enrollment.pk}).exists()
        for model, lookup in _enrollment_dependency_fields()
    )


@dataclass(frozen=True)
class RosterEnrollmentDeleteResult:
    """Outcome of local roster-enrollment deletion (ADR 0131)."""

    deleted: bool
    deactivated: bool
    enrollment: Enrollment | None


def delete_roster_enrollment(*, enrollment: Enrollment) -> RosterEnrollmentDeleteResult:
    """Hard-delete an unused enrollment, otherwise deactivate it.

    The enrollment row lock serializes concurrent roster mutations. Any
    reverse relation — including audit/history rows whose FK would use
    ``SET_NULL`` — makes the row "used", so deletion becomes deactivation
    instead of erasing or rewriting workflow history.
    """
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=enrollment.course_id)
        # Provider students can be shared across courses, and roster sync
        # locks the shared student before propagating identity flags to
        # enrollments. Use the same student-before-enrollment order here.
        try:
            student = Student.objects.select_for_update().get(pk=enrollment.student_id)
        except Student.DoesNotExist as exc:
            raise exceptions.NotFound("Roster enrollment not found.") from exc
        locked = _lock_enrollment_row(enrollment, locked_course)
        if locked.student_id != student.pk:
            raise exceptions.NotFound("Roster enrollment not found.")
        if _enrollment_has_dependencies(locked):
            if locked.state != Enrollment.State.INACTIVE:
                locked.state = Enrollment.State.INACTIVE
                locked.save(update_fields=["state"])
            return RosterEnrollmentDeleteResult(
                deleted=False,
                deactivated=True,
                enrollment=locked,
            )

        # The shared student row was locked before the enrollment, matching
        # roster-sync ordering. A concurrent enrollment insert therefore
        # cannot race the orphan check into a cross-course cascade delete.
        locked.delete()
        if not student.enrollments.exists():
            student.delete()
        return RosterEnrollmentDeleteResult(deleted=True, deactivated=False, enrollment=None)


def update_member(*, member: CourseMember, data: dict[str, Any]) -> CourseMember:
    """Edit course-scoped staff membership fields (ADR 0131)."""
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=member.course_id)
        locked_member = _lock_member_row(member)
        role = data.get("role", locked_member.role)
        if (
            locked_member.role == CourseMember.Role.INSTRUCTOR
            and role != CourseMember.Role.INSTRUCTOR
        ):
            _assert_instructor_remains(locked_course)
        update_fields: list[str] = []
        if role != locked_member.role:
            locked_member.role = role
            update_fields.append("role")
        if "sis_user_id" in data:
            if not locked_member.manually_added:
                raise exceptions.ValidationError(
                    {
                        "sis_user_id": (
                            "Only manually added staff members can edit this course-scoped SIS ID."
                        )
                    }
                )
            locked_member.sis_user_id = str(data.get("sis_user_id") or "").strip()[:255] or None
            update_fields.append("sis_user_id")
        if update_fields:
            locked_member.save(update_fields=update_fields)
        return locked_member


def update_provider_staff_role(*, staff_enrollment: StaffEnrollment, role: str) -> StaffEnrollment:
    """Locally override an unlinked provider-reported staff role (ADR 0131)."""
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=staff_enrollment.course_id)
        locked = _lock_staff_enrollment_row(staff_enrollment)
        if (
            locked.login_id
            and CourseMember.objects.filter(
                course=locked_course, user__email__iexact=locked.login_id
            ).exists()
        ):
            raise exceptions.ValidationError(
                "Edit this person's course membership role instead of the provider cache row."
            )
        locked.role = role
        locked.save(update_fields=["role"])
        return locked


def delete_provider_staff_enrollment(*, staff_enrollment: StaffEnrollment) -> None:
    """Delete an unlinked local provider-staff cache row; sync may re-import it."""
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=staff_enrollment.course_id)
        locked = _lock_staff_enrollment_row(staff_enrollment)
        if (
            locked.login_id
            and CourseMember.objects.filter(
                course=locked_course, user__email__iexact=locked.login_id
            ).exists()
        ):
            raise exceptions.ValidationError(
                "Remove this person's course membership instead of the provider cache row."
            )
        locked.delete()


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
        if "grading_setup_edit_policy" in data:
            locked.grading_setup_edit_policy = data["grading_setup_edit_policy"]
        for field in (
            "grade_release_policy",
            "grade_export_policy",
            "extension_management_policy",
            "roster_update_policy",
        ):
            if field in data:
                setattr(locked, field, data[field])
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
    """Clear ``needs_review`` flags after staff review.

    ``enrollment_ids=None`` clears every flagged enrollment in the course;
    otherwise only the named rows are cleared. Ids outside the course are
    rejected before any write. Returns the number of flags cleared.

    Acknowledgment is not synchronized with an in-flight roster sync: a
    sync committing between the reviewer's acknowledgment and this update can
    have its fresh flag cleared unseen — the window is one request and any
    later sync re-flags the change.
    """
    flagged = Enrollment.objects.filter(course=course, needs_review=True)
    if enrollment_ids is None:
        return flagged.update(needs_review=False, review_changes=[])
    ids = list(dict.fromkeys(enrollment_ids))
    if not ids:
        raise exceptions.ValidationError({"enrollment_ids": "No enrollments selected."})
    found = set(Enrollment.objects.filter(course=course, pk__in=ids).values_list("pk", flat=True))
    if found != set(ids):
        raise exceptions.ValidationError({"enrollment_ids": "Unknown enrollment for this course."})
    return flagged.filter(pk__in=ids).update(needs_review=False, review_changes=[])


def remove_member(*, member: CourseMember) -> None:
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=member.course_id)
        locked_member = _lock_member_row(member)
        if locked_member.role == CourseMember.Role.INSTRUCTOR:
            _assert_instructor_remains(locked_course)
        CourseMemberRemoval.objects.get_or_create(
            course=locked_member.course, user=locked_member.user
        )
        # A roster-person deletion must not leave the same provider-reported
        # person visible as an unlinked staff cache row. The cache is local
        # provider state only, may be re-imported by sync, and is deleted in
        # the same transaction as the access removal; the tombstone above
        # remains what prevents sync from re-granting CornMark access.
        StaffEnrollment.objects.filter(
            course=locked_course, login_id__iexact=locked_member.user.email
        ).delete()
        locked_member.delete()


# --- Observer access (ADRs 0137/0143) --------------------------------------


def observer_grants_for_user(user: User) -> "QuerySet[Any]":
    """Active observer grants for course/student selection."""
    from apps.courses.models import CourseObserverGrant

    return (
        CourseObserverGrant.objects.filter(user=user, state=CourseObserverGrant.State.ACTIVE)
        .select_related("course", "user")
        .prefetch_related("targets__enrollment__student")
        .order_by("course__name", "id")
    )


def observer_enrollment_for(user: User, course: Course, enrollment_id: int) -> Enrollment | None:
    """Return an active target enrollment the user may observe, else None.

    Effective access is the union of explicit targets on active manual and
    provider grants. Target enrollments must also still be active roster rows.
    """
    from apps.courses.models import CourseObserverGrant

    enrollment = (
        Enrollment.objects.filter(pk=enrollment_id, course=course, state=Enrollment.State.ACTIVE)
        .select_related("student", "course")
        .first()
    )
    if enrollment is None:
        return None
    grants = CourseObserverGrant.objects.filter(
        user=user, course=course, state=CourseObserverGrant.State.ACTIVE
    )
    if grants.filter(targets__enrollment=enrollment).exists():
        return enrollment
    return None


def learner_enrollment_for_request(user: User, course: Course, request: Any) -> Enrollment | None:
    """Resolve self learner access or an explicit read-only observer target.

    ``observed_enrollment`` is deliberately request-local. Safe methods may
    resolve it after grant validation; unsafe methods carrying it are
    rejected before any domain mutation can run. Without the parameter the
    existing self-registration boundary is unchanged.
    """
    raw = request.query_params.get("observed_enrollment")
    if raw in (None, ""):
        return learner_enrollment_for(user, course)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        raise exceptions.PermissionDenied("Observed student views are read-only.")
    try:
        enrollment_id = int(raw)
    except (TypeError, ValueError):
        raise exceptions.ValidationError({"observed_enrollment": "Must be an integer."}) from None
    if enrollment_id < 1:
        raise exceptions.ValidationError({"observed_enrollment": "Must be an integer."})
    return observer_enrollment_for(user, course, enrollment_id)


def _observer_target_enrollments(
    course: Course, enrollment_ids: list[int], *, allow_empty: bool = False
) -> list[Enrollment]:
    """Validate explicit observer targets as distinct active rows in course."""
    ids = list(dict.fromkeys(enrollment_ids))
    if not ids:
        if allow_empty:
            return []
        raise exceptions.ValidationError({"enrollment_ids": "Select at least one student."})
    rows = list(
        Enrollment.objects.filter(course=course, pk__in=ids, state=Enrollment.State.ACTIVE)
        .select_related("student")
        .order_by("student__name", "id")
    )
    if len(rows) != len(ids):
        raise exceptions.ValidationError(
            {"enrollment_ids": "Every selected student must be active in this course."}
        )
    by_id = {row.pk: row for row in rows}
    return [by_id[pk] for pk in ids]


def _record_observer_event(*, grant: Any, actor: User | None, action: str) -> None:
    from apps.courses.models import CourseObserverEvent

    CourseObserverEvent.objects.create(
        grant=grant,
        actor=actor,
        action=action,
        target_enrollment_ids=list(grant.targets.values_list("enrollment_id", flat=True)),
    )


def add_manual_observer(
    *,
    course: Course,
    name: str,
    email: str,
    enrollment_ids: list[int],
    actor: User,
    app_origin: str,
) -> tuple[Any, bool]:
    """Create an instructor-managed manual observer grant.

    Returns ``(grant, account_created)``. Existing accounts keep their
    credentials/profile; new active accounts are passwordless and receive
    the standard recoverable reset-delivery intent.
    """
    from apps.courses.models import CourseObserverGrant

    normalized = normalize_email_address(email)
    clean_name = name.strip()
    if not clean_name:
        raise exceptions.ValidationError({"name": "Enter a name."})
    with transaction.atomic():
        locked_course = Course.objects.select_for_update().get(pk=course.pk)
        targets = _observer_target_enrollments(locked_course, enrollment_ids)
        user, account_created = _get_or_create_passwordless_user(email=normalized, name=clean_name)
        user = User.objects.select_for_update().get(pk=user.pk)
        if not user.is_active:
            raise exceptions.ValidationError(
                {"email": "This account is inactive; ask a superadmin to reactivate it."}
            )
        if CourseObserverGrant.objects.filter(
            course=locked_course, user=user, source=CourseObserverGrant.Source.MANUAL
        ).exists():
            detail = "This observer already has manual access to the course."
            raise ConflictError(detail, payload={"field_errors": {"email": [detail]}})
        grant = CourseObserverGrant.objects.create(
            course=locked_course,
            user=user,
            source=CourseObserverGrant.Source.MANUAL,
            created_by=actor,
        )
        from apps.courses.models import CourseObserverTarget

        CourseObserverTarget.objects.bulk_create(
            [CourseObserverTarget(grant=grant, enrollment=enrollment) for enrollment in targets]
        )
        _record_observer_event(grant=grant, actor=actor, action=grant.events.model.Action.CREATED)
        if account_created:
            account_services.queue_password_reset(email=user.email, app_origin=app_origin)
        return grant, account_created


def update_observer_targets(*, grant: Any, enrollment_ids: list[int], actor: User) -> Any:
    """Replace a grant's staff-selected targets within its lifecycle rules.

    Manual grants remain instructor-owned and editing an inactive manual grant
    reactivates it. Provider grants are lifecycle-owned by roster sync: an
    inactive provider row cannot be reactivated locally, but an active row's
    target list is staff-managed and roster sync never overwrites it.
    """
    from apps.courses.models import CourseObserverGrant, CourseObserverTarget

    with transaction.atomic():
        locked = (
            CourseObserverGrant.objects.select_for_update()
            .select_related("course")
            .get(pk=grant.pk)
        )
        if (
            locked.source == CourseObserverGrant.Source.PROVIDER
            and locked.state != CourseObserverGrant.State.ACTIVE
        ):
            raise exceptions.ValidationError(
                {"detail": "Inactive LMS observer access cannot be edited locally."}
            )
        targets = _observer_target_enrollments(locked.course, enrollment_ids, allow_empty=True)
        locked.targets.all().delete()
        CourseObserverTarget.objects.bulk_create(
            [CourseObserverTarget(grant=locked, enrollment=enrollment) for enrollment in targets]
        )
        action = locked.events.model.Action.UPDATED
        if (
            locked.source == CourseObserverGrant.Source.MANUAL
            and locked.state != CourseObserverGrant.State.ACTIVE
        ):
            locked.state = CourseObserverGrant.State.ACTIVE
            locked.save(update_fields=["state", "updated_at"])
            action = locked.events.model.Action.REACTIVATED
        _record_observer_event(grant=locked, actor=actor, action=action)
        return locked


def revoke_manual_observer(*, grant: Any, actor: User) -> Any:
    """Deactivate manual observer access without deleting its audit history."""
    from apps.courses.models import CourseObserverGrant

    with transaction.atomic():
        locked = CourseObserverGrant.objects.select_for_update().get(pk=grant.pk)
        if locked.source != CourseObserverGrant.Source.MANUAL:
            raise exceptions.ValidationError(
                {"detail": "Only manually added observer access can be revoked here."}
            )
        if locked.state == CourseObserverGrant.State.ACTIVE:
            locked.state = CourseObserverGrant.State.INACTIVE
            locked.save(update_fields=["state", "updated_at"])
            _record_observer_event(
                grant=locked, actor=actor, action=locked.events.model.Action.REVOKED
            )
        return locked


def sync_provider_observer(
    *, course: Course, connection: Any, provider_user: Any, now: Any
) -> bool:
    """Provision/update one provider-backed explicitly targeted observer grant.

    The synchronized provider role controls only the grant identity/lifecycle;
    it starts with no target students and roster sync never replaces the
    staff-managed target list. Provider login IDs are accepted as account
    emails only when they are syntactically valid email addresses. Invalid
    values deliberately do not create access. Returns whether a usable grant
    exists after the attempt.
    """
    from django.core.exceptions import ValidationError as DjangoValidationError
    from django.core.validators import validate_email

    from apps.courses.models import CourseObserverGrant

    email = (provider_user.login_id or "").strip()
    if len(email) > 254:
        return False
    try:
        validate_email(email)
    except DjangoValidationError:
        return False
    normalized = normalize_email_address(email)
    user, account_created = _get_or_create_passwordless_user(
        email=normalized, name=provider_user.name or normalized
    )
    if not user.is_active:
        return False
    grant = CourseObserverGrant.objects.filter(
        course=course,
        connection=connection,
        provider_user_id=provider_user.provider_user_id[:255],
        source=CourseObserverGrant.Source.PROVIDER,
    ).first()
    action = None
    if grant is None:
        grant = CourseObserverGrant(
            course=course,
            connection=connection,
            provider_user_id=provider_user.provider_user_id[:255],
            source=CourseObserverGrant.Source.PROVIDER,
            user=user,
        )
        action = grant.events.model.Action.CREATED
    elif grant.state != CourseObserverGrant.State.ACTIVE or grant.user_id != user.pk:
        action = grant.events.model.Action.REACTIVATED
    grant.user = user
    grant.state = CourseObserverGrant.State.ACTIVE
    grant.provider_name = provider_user.name[:255]
    grant.last_synced_at = now
    grant.save()
    if action is not None:
        _record_observer_event(grant=grant, actor=None, action=action)
    if account_created:
        app_origin = getattr(settings, "APP_ORIGIN", "") or "http://localhost:8000"
        account_services.queue_password_reset(email=user.email, app_origin=app_origin)
    return True
