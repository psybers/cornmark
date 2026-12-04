from typing import cast

from django import forms
from django.contrib import admin
from django.contrib.admin.utils import unquote
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views.decorators.debug import sensitive_post_parameters

from apps.accounts import services
from apps.accounts.models import (
    CourseJoinRequest,
    StudentRegistration,
    StudentRegistrationEvent,
    User,
)
from apps.courses.models import CourseMember

# Same alias django.contrib.auth.admin uses for its password views.
sensitive_post_parameters_m = method_decorator(sensitive_post_parameters())


class CourseRoleFilter(admin.SimpleListFilter):
    """Filter users by the role they hold in any course.

    Instructor/TA come from ``CourseMember`` rows; "student" means an
    approved ``CourseJoinRequest`` linked a login account (roster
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
                student_registration__join_requests__status=CourseJoinRequest.Status.APPROVED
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

    @sensitive_post_parameters_m
    def user_change_password(
        self, request: HttpRequest, id: str, form_url: str = ""
    ) -> HttpResponse:
        """Admin password reset, synced onto open registration claims.

        Django's stock view writes ``user.password`` directly; routing the
        successful save through ``sync_open_registration_password_hashes``
        keeps the join endpoint's ``existing_password`` proof consistent —
        otherwise a reset would leave the old password valid on the claim.
        """
        response = super().user_change_password(request, id, form_url)
        if isinstance(response, HttpResponseRedirect):
            user = self.get_object(request, unquote(id))
            if user is not None:
                actor = request.user
                services.sync_open_registration_password_hashes(
                    user, actor=actor if isinstance(actor, User) else None
                )
        return response


class _RegistrationEventsInline(admin.TabularInline):  # type: ignore[type-arg]
    model = StudentRegistrationEvent
    extra = 0
    can_delete = False
    fields = ("action", "actor", "join_request", "enrollment", "detail", "created_at")
    readonly_fields = fields

    def has_add_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(StudentRegistration)
class StudentRegistrationAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Superadmin view of identity claims (full edit of claimed fields).

    ``status`` is derived from the per-course ``CourseJoinRequest`` rows
    and is read-only here — approve/reject/revoke transitions live on the
    join-request admin so each decision stays bound to a course and a
    roster enrollment. ``password_hash`` is never rendered; password
    resets go through the users admin (``UserAdmin``), which covers
    approved claims via the linked ``User``.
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

    list_display = ("email", "name", "student_id", "status", "user", "created_at", "decided_at")
    list_filter = ("status",)
    search_fields = ("email", "name", "student_id", "user__email")
    readonly_fields = (
        "status",
        "user",
        "decided_by",
        "decided_at",
        "created_at",
    )
    exclude = ("password_hash",)
    inlines = (_RegistrationEventsInline,)
    fieldsets = (
        (None, {"fields": ("email", "name", "student_id", "status")}),
        (_("Decision"), {"fields": ("user", "decided_by", "decided_at")}),
        (_("Important dates"), {"fields": ("created_at",)}),
    )

    def save_model(
        self,
        request: HttpRequest,
        obj: StudentRegistration,
        form: forms.ModelForm,  # type: ignore[type-arg]
        change: bool,
    ) -> None:
        super().save_model(request, obj, form, change)
        actor = request.user
        assert isinstance(actor, User)
        if obj.user_id and ("email" in form.changed_data or "name" in form.changed_data):
            user = User.objects.get(pk=obj.user_id)
            user.email = obj.email
            user.first_name = obj.name[:150]
            user.save(update_fields=["email", "first_name"])
        if form.changed_data:
            StudentRegistrationEvent.objects.create(
                registration=obj,
                action=StudentRegistrationEvent.Action.EDITED,
                actor=actor,
                detail="fields: " + ", ".join(sorted(form.changed_data))[:255],
            )


class JoinRequestForm(forms.ModelForm):  # type: ignore[type-arg]
    """Join-request edit form with status-transition validation.

    ``initial["status"]`` carries the stored status, so ``clean`` can
    reject impossible transitions before ``save_model`` runs — approved
    rows may only move to ``revoked`` or back to ``pending`` (reopen),
    and approval requires an enrollment in the request's course.
    """

    class Meta:
        model = CourseJoinRequest
        fields = ("status", "enrollment", "auto_approved", "student_id")

    def clean(self) -> dict[str, object]:
        cleaned = super().clean() or {}
        new_status = cleaned.get("status")
        old_status = self.initial.get("status")
        if not self.instance.pk or new_status == old_status:
            return cleaned
        S = CourseJoinRequest.Status
        if old_status == S.APPROVED and new_status == S.REJECTED:
            self.add_error(
                "status",
                _("Approved join requests must be revoked; they cannot be rejected directly."),
            )
        if old_status == S.APPROVED and new_status == S.PENDING:
            self.add_error(
                "status",
                _("Approved join requests must be revoked before reopening."),
            )
        if old_status == S.APPROVED and new_status == S.CANCELLED:
            self.add_error(
                "status",
                _("Approved join requests must be revoked; they cannot be cancelled."),
            )
        if new_status == S.APPROVED:
            join_request = cast(CourseJoinRequest, self.instance)
            enrollment = cleaned.get("enrollment") or join_request.enrollment
            if enrollment is None:
                # Disconnected courses (no LMS connection, ADR 0109) have
                # no roster to pick from; approval creates a native
                # enrollment in the service layer.
                if join_request.course.lms_connection_id is not None:
                    self.add_error(
                        "enrollment",
                        _("An enrollment is required to approve a join request."),
                    )
            elif enrollment.course_id != join_request.course_id:
                self.add_error(
                    "enrollment",
                    _("The enrollment must belong to the join request's course."),
                )
            elif enrollment.state != "active":
                self.add_error(
                    "enrollment",
                    _("The enrollment is not active."),
                )
        return cleaned


@admin.register(CourseJoinRequest)
class CourseJoinRequestAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Superadmin-editable join requests (full edit incl. status).

    Lifecycle transitions that have a service path (pending→approved,
    pending→rejected, approved→revoked) go through
    ``apps.accounts.services`` so user creation/reuse, enrollment
    linking, ``decided_*`` fields, and audit events stay intact. Other
    status changes are applied directly and recorded as ``edited``
    events on the parent registration.
    """

    def _superuser_only(self, request: HttpRequest) -> bool:
        return bool(request.user.is_superuser)

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self._superuser_only(request)

    def has_view_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return self._superuser_only(request)

    def has_add_permission(self, request: HttpRequest) -> bool:
        # Join requests are created via the invite/join endpoints only.
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return self._superuser_only(request)

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        # Rows are retained for audit.
        return False

    form = JoinRequestForm
    list_display = (
        "registration",
        "course",
        "status",
        "auto_approved",
        "enrollment",
        "created_at",
        "decided_at",
    )
    list_filter = ("status", "auto_approved")
    search_fields = (
        "registration__email",
        "registration__name",
        "student_id",
        "course__name",
    )
    raw_id_fields = ("enrollment",)
    readonly_fields = (
        "registration",
        "course",
        "decided_by",
        "decided_at",
        "created_at",
    )
    fieldsets = (
        (
            None,
            {"fields": ("registration", "course", "status", "auto_approved", "student_id")},
        ),
        (_("Approval"), {"fields": ("enrollment", "decided_by", "decided_at")}),
        (_("Important dates"), {"fields": ("created_at",)}),
    )

    _Status = CourseJoinRequest.Status
    _EventAction = StudentRegistrationEvent.Action

    def get_readonly_fields(
        self, request: HttpRequest, obj: CourseJoinRequest | None = None
    ) -> tuple[str, ...]:
        fields = tuple(super().get_readonly_fields(request, obj))
        # The roster link and auto flag are fixed once approved; changing
        # them would bypass the service-layer checks and audit trail.
        if obj is not None and obj.status == self._Status.APPROVED:
            fields += ("enrollment", "auto_approved")
        return fields

    # -- audit helpers -----------------------------------------------------

    def _record_edit(self, join_request: CourseJoinRequest, actor: User, detail: str) -> None:
        StudentRegistrationEvent.objects.create(
            registration=join_request.registration,
            join_request=join_request,
            action=self._EventAction.EDITED,
            actor=actor,
            detail=detail[:255],
        )

    def _manual_transition(
        self,
        obj: CourseJoinRequest,
        old_status: str,
        new_status: str,
        actor: User,
    ) -> None:
        obj.status = new_status
        obj.save(update_fields=["status"])
        self._record_edit(obj, actor, f"status {old_status} -> {new_status}")

    def _apply_status_transition(
        self,
        obj: CourseJoinRequest,
        old_status: str,
        new_status: str,
        actor: User,
    ) -> None:
        S = self._Status
        if new_status == S.APPROVED:
            if not obj.enrollment_id and obj.course.lms_connection_id is not None:
                raise ValidationError(
                    {"enrollment": _("An enrollment is required to approve a join request.")}
                )
            if old_status != S.PENDING:
                # Re-open first so approve_join_request's pending check
                # and the learner-user reuse path apply.
                obj.status = S.PENDING
                obj.decided_by = None
                obj.decided_at = None
                obj.save(update_fields=["status", "decided_by", "decided_at"])
            # ``None`` is valid only for disconnected courses — the service
            # creates the learner's native enrollment (ADR 0109).
            services.approve_join_request(join_request=obj, enrollment=obj.enrollment, actor=actor)
            return
        if new_status == S.REJECTED:
            if old_status == S.PENDING:
                services.reject_join_request(join_request=obj, actor=actor)
                return
            if old_status == S.APPROVED:
                raise ValidationError(_("Approved join requests must be revoked, not rejected."))
            self._manual_transition(obj, old_status, new_status, actor)
            return
        if new_status == S.REVOKED:
            if old_status == S.APPROVED:
                services.revoke_join_request(join_request=obj, actor=actor)
                return
            self._manual_transition(obj, old_status, new_status, actor)
            return
        if new_status == S.CANCELLED:
            if old_status == S.PENDING:
                services.cancel_join_request(join_request=obj, actor=actor)
                return
            self._manual_transition(obj, old_status, new_status, actor)
            return
        if new_status == S.PENDING:
            # Reopen a rejected/revoked/cancelled request.
            if old_status == S.APPROVED:
                raise ValidationError(_("Approved join requests must be revoked before reopening."))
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
        obj: CourseJoinRequest,
        form: JoinRequestForm,
        change: bool,
    ) -> None:
        old_status: str | None = None
        new_status = obj.status
        if change:
            old_status = CourseJoinRequest.objects.values_list("status", flat=True).get(pk=obj.pk)
            if (
                new_status == self._Status.APPROVED
                and not obj.enrollment_id
                and obj.course.lms_connection_id is not None
            ):
                raise ValidationError(
                    {"enrollment": _("An enrollment is required to approve a join request.")}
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

    list_display = ("registration", "join_request", "action", "actor", "detail", "created_at")
    list_filter = ("action",)
    search_fields = ("registration__email", "detail")
    raw_id_fields = ("registration", "join_request", "actor", "enrollment")
