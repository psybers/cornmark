from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import StudentRegistration, StudentRegistrationEvent, User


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
    list_filter = ("is_staff", "is_superuser", "is_active")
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


class _ReadOnlyAuditAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only audit surface: registrations are created via the public
    endpoint and decided through the instructor approval workflow, never
    by hand. ``password_hash`` is excluded so credential material is never
    rendered."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(StudentRegistration)
class StudentRegistrationAdmin(_ReadOnlyAuditAdmin):
    list_display = ("email", "name", "status", "created_at", "decided_at")
    list_filter = ("status",)
    search_fields = ("email", "name")
    exclude = ("password_hash",)


@admin.register(StudentRegistrationEvent)
class StudentRegistrationEventAdmin(_ReadOnlyAuditAdmin):
    list_display = ("registration", "action", "actor", "created_at")
    list_filter = ("action",)
    raw_id_fields = ("registration", "actor", "enrollment")
