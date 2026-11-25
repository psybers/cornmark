from typing import cast

from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _

from apps.accounts import services
from apps.accounts.models import StudentRegistration, StudentRegistrationEvent, User
from apps.courses.models import CourseMember


class CourseRoleFilter(admin.SimpleListFilter):
    """Filter users by the role they hold in any course.

    Instructor/TA come from ``CourseMember`` rows; "student" means an
    approved ``StudentRegistration`` linked a login account (roster
    ``Student`` records are not users).
    """

    title = _("course role")
    parameter_name = "course_role"

    def lookups(
        self,
        request: HttpRequest,
        model_admin: admin.ModelAdmin,  # type: ignore[type-arg]
    ) -> list[tuple[str, str]]:
        return [
            (CourseMember.Role.INSTRUCTOR, str(CourseMember.Role.INSTRUCTOR.label)),
            (CourseMember.Role.TA, str(CourseMember.Role.TA.label)),
            ("student", str(_("Student"))),
        ]

    def queryset(self, request: HttpRequest, queryset: QuerySet[User]) -> QuerySet[User]:
        value = self.value()
        if value == CourseMember.Role.INSTRUCTOR:
            return queryset.filter(course_memberships__role=value).distinct()
        if value == CourseMember.Role.TA:
            return queryset.filter(course_memberships__role=value).distinct()
        if value == "student":
            return queryset.filter(
                student_registration__status=StudentRegistration.Status.APPROVED
            ).distinct()
        return queryset


@admin.register(User)
class UserAdmin(DjangoUserAdmin):  # type: ignore[type-arg]
    """Superadmin-only account management; no public signup exists.

    PLAN.md restricts account creation/promotion to Django superadmins, so
    every admin permission requires ``request.user.is_superuser`` regardless
    of granted model permissions.
    """

    def _superuser_only(self, request: HttpRequest) -> bool:
        return bool(request.user.is_superuser)

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self._superuser_only(request)

    def has_view_permission(self, request: HttpRequest, obj: User | None = None) -> bool:
        return self._superuser_only(request)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return self._superuser_only(request)

    def has_change_permission(self, request: HttpRequest, obj: User | None = None) -> bool:
        return self._superuser_only(request)

    def has_delete_permission(self, request: HttpRequest, obj: User | None = None) -> bool:
        return self._superuser_only(request)

    ordering = ("email",)
    list_display = ("email", "first_name", "last_name", "is_staff", "is_active")
    list_filter = ("is_staff", "is_superuser", "is_active", CourseRoleFilter)
    search_fields = ("email", "first_name", "last_name")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (_("Personal info"), {"fields": ("first_name", "last_name", "username")}),
        (
            _("Permissions"),
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        (_("Important dates"), {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "password1", "password2"),
            },
        ),
    )


class _RegistrationEventsInline(admin.TabularInline):  # type: ignore[type-arg]
    model = StudentRegistrationEvent
    extra = 0
    can_delete = False
    fields = ("action", "actor", "enrollment", "detail", "created_at")
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


class StudentRegistrationForm(forms.ModelForm):  # type: ignore[type-arg]
    """Registration edit form with status-transition validation.

    ``initial["status"]`` carries the stored status, so ``clean`` can
    reject impossible transitions before ``save_model`` runs — approved
    rows may only move to ``revoked`` (never back to pending/rejected,
    which would orphan the linked account), and approval requires an
    enrollment. ``save_model`` re-checks as a backstop.
    """

    class Meta:
        model = StudentRegistration
        exclude = ("password_hash",)

    def clean(self) -> dict[str, object]:
        cleaned = super().clean() or {}
        new_status = cleaned.get("status")
        old_status = self.initial.get("status")
        if not self.instance.pk or new_status == old_status:
            return cleaned
        S = StudentRegistration.Status
        if old_status == S.APPROVED and new_status in (S.PENDING, S.REJECTED):
            self.add_error(
                "status",
                _(
                    "Approved registrations must be revoked; they cannot be "
                    "reopened or rejected directly."
                ),
            )
        if new_status == S.APPROVED:
            registration = cast(StudentRegistration, self.instance)
            enrollment = cleaned.get("enrollment") or registration.enrollment
            if enrollment is None:
                self.add_error(
                    "enrollment",
                    _("An enrollment is required to approve a registration."),
                )
        return cleaned


@admin.register(StudentRegistration)
class StudentRegistrationAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Superadmin-editable registrations (full edit incl. status).

    Lifecycle transitions that have a service path (pending→approved,
    pending→rejected, approved→revoked) go through
    ``apps.accounts.services`` so user creation, enrollment linking,
    ``decided_*`` fields, and audit events stay intact. Other status
    changes are applied directly and recorded as ``edited`` events.
    ``password_hash`` is never rendered; password resets go through the
    users admin (``UserAdmin``), which covers approved registrations via
    the linked ``User``.
    """

    def _superuser_only(self, request: HttpRequest) -> bool:
        return bool(request.user.is_superuser)

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self._superuser_only(request)

    def has_view_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return self._superuser_only(request)

    def has_add_permission(self, request: HttpRequest) -> bool:
        # Registrations are created via the public endpoint only.
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return self._superuser_only(request)

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        # Rows are retained for audit; rejected/revoked may re-register.
        return False

    form = StudentRegistrationForm
    list_display = ("email", "name", "status", "user", "enrollment", "created_at", "decided_at")
    list_filter = ("status",)
    search_fields = ("email", "name", "user__email")
    raw_id_fields = ("enrollment",)
    readonly_fields = ("user", "decided_by", "decided_at", "created_at")
    exclude = ("password_hash",)
    inlines = (_RegistrationEventsInline,)
    fieldsets = (
        (None, {"fields": ("email", "name", "status")}),
        (_("Approval"), {"fields": ("enrollment", "user", "decided_by", "decided_at")}),
        (_("Important dates"), {"fields": ("created_at",)}),
    )

    _Status = StudentRegistration.Status
    _EventAction = StudentRegistrationEvent.Action

    def get_readonly_fields(
        self, request: HttpRequest, obj: StudentRegistration | None = None
    ) -> tuple[str, ...]:
        fields = tuple(super().get_readonly_fields(request, obj))
        # The roster link is fixed once approved; changing it would bypass
        # the approval unique-constraint checks and audit trail.
        if obj is not None and obj.status == self._Status.APPROVED:
            fields += ("enrollment",)
        return fields

    # -- status transitions --------------------------------------------

    def _record_edit(self, registration: StudentRegistration, actor: User, detail: str) -> None:
        StudentRegistrationEvent.objects.create(
            registration=registration,
            action=self._EventAction.EDITED,
            actor=actor,
            detail=detail[:255],
        )

    def _manual_transition(
        self,
        obj: StudentRegistration,
        old_status: str,
        new_status: str,
        actor: User,
    ) -> None:
        obj.status = new_status
        obj.save(update_fields=["status"])
        self._record_edit(obj, actor, f"status {old_status} -> {new_status}")

    def _apply_status_transition(
        self,
        obj: StudentRegistration,
        old_status: str,
        new_status: str,
        actor: User,
    ) -> None:
        S = self._Status
        if new_status == S.APPROVED:
            if not obj.enrollment_id:
                raise ValidationError(
                    {"enrollment": _("An enrollment is required to approve a registration.")}
                )
            if old_status != S.PENDING:
                # Re-open first so approve_registration's pending check
                # and the revoked-learner user-reuse path apply.
                obj.status = S.PENDING
                obj.decided_by = None
                obj.decided_at = None
                obj.save(update_fields=["status", "decided_by", "decided_at"])
            enrollment = obj.enrollment
            assert enrollment is not None  # guarded by enrollment_id check above
            services.approve_registration(registration=obj, enrollment=enrollment, actor=actor)
            return
        if new_status == S.REJECTED:
            if old_status == S.PENDING:
                services.reject_registration(registration=obj, actor=actor)
                return
            if old_status == S.APPROVED:
                raise ValidationError(_("Approved registrations must be revoked, not rejected."))
            self._manual_transition(obj, old_status, new_status, actor)
            return
        if new_status == S.REVOKED:
            if old_status == S.APPROVED:
                services.revoke_registration(registration=obj, actor=actor)
                return
            self._manual_transition(obj, old_status, new_status, actor)
            return
        if new_status == S.PENDING:
            # Reopen a rejected/revoked registration; the user/enrollment
            # links stay for audit and approval re-validates them.
            if old_status == S.APPROVED:
                raise ValidationError(_("Approved registrations must be revoked before reopening."))
            obj.status = S.PENDING
            obj.decided_by = None
            obj.decided_at = None
            obj.save(update_fields=["status", "decided_by", "decided_at"])
            self._record_edit(obj, actor, f"status {old_status} -> {new_status}")
            return
        self._manual_transition(obj, old_status, new_status, actor)

    def save_model(
        self,
        request: HttpRequest,
        obj: StudentRegistration,
        form: StudentRegistrationForm,
        change: bool,
    ) -> None:
        old_status: str | None = None
        new_status = obj.status
        if change:
            old_status = StudentRegistration.objects.values_list("status", flat=True).get(pk=obj.pk)
            if new_status == self._Status.APPROVED and not obj.enrollment_id:
                raise ValidationError(
                    {"enrollment": _("An enrollment is required to approve a registration.")}
                )
        status_changed = change and new_status != old_status
        field_changes = [f for f in form.changed_data if f != "status"]
        if status_changed:
            # Persist field edits with status pinned to its stored value;
            # the transition below performs the status write itself.
            assert old_status is not None
            obj.status = old_status
        super().save_model(request, obj, form, change)
        actor = request.user
        assert isinstance(actor, User)
        if status_changed:
            assert old_status is not None
            self._apply_status_transition(obj, old_status, new_status, actor)
        if field_changes:
            self._record_edit(obj, actor, "fields: " + ", ".join(sorted(field_changes)))
        # Keep the linked login account consistent with identity edits.
        if obj.user_id and ("email" in field_changes or "name" in field_changes):
            user = User.objects.get(pk=obj.user_id)
            user.email = obj.email
            user.first_name = obj.name[:150]
            user.save(update_fields=["email", "first_name"])


@admin.register(StudentRegistrationEvent)
class StudentRegistrationEventAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only audit surface: events are written by the lifecycle
    services and admin edits, never hand-created."""

    def _superuser_only(self, request: HttpRequest) -> bool:
        return bool(request.user.is_superuser)

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self._superuser_only(request)

    def has_view_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return self._superuser_only(request)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    list_display = ("registration", "action", "actor", "detail", "created_at")
    list_filter = ("action",)
    search_fields = ("registration__email", "detail")
    raw_id_fields = ("registration", "actor", "enrollment")
