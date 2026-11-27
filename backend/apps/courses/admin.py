from django.contrib import admin
from django.http import HttpRequest

from apps.courses.models import Course, CourseInvite, CourseMember


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("name", "created_at")
    search_fields = ("name",)


@admin.register(CourseMember)
class CourseMemberAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only: membership edits must go through the API services.

    PLAN.md requires administrative tools not to bypass domain invariants;
    the default admin add/change/delete would let an operator demote or
    delete the final instructor without the service-layer guards. Members
    are managed via ``/api/v1/courses/{id}/members/`` or services.
    """

    list_display = ("course", "user", "role", "created_at")
    list_filter = ("role",)
    search_fields = ("user__email", "course__name")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: CourseMember | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: CourseMember | None = None) -> bool:
        return False


@admin.register(CourseInvite)
class CourseInviteAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only invite metadata: the token is stored only as a hash plus
    Fernet ciphertext, so there is nothing editable here. Create/rotate/
    disable go through the instructor API (ADR 0059)."""

    list_display = ("course", "active", "approval_mode", "created_at")
    list_filter = ("active", "approval_mode")
    search_fields = ("course__name",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: CourseInvite | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: CourseInvite | None = None) -> bool:
        return False
