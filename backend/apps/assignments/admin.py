from django.contrib import admin
from django.http import HttpRequest

from apps.assignments.models import ConfigurationRevision, Question


class _ImmutableAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only admin: published configuration must not be editable."""

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(ConfigurationRevision)
class ConfigurationRevisionAdmin(_ImmutableAdmin):
    list_display = ("assignment", "revision", "published_at", "published_by")
    list_filter = ("assignment__course",)


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only: outline edits must go through the API services.

    PLAN.md requires administrative tools not to bypass domain
    invariants; the default admin add/change/delete would allow cycles,
    cross-assignment parents, and parent points that the service layer
    rejects. Questions are managed via ``/api/v1/.../outline/``.
    """

    list_display = ("title", "assignment", "parent", "points", "position")
    list_filter = ("assignment__course",)
    search_fields = ("title",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Question | None = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Question | None = None) -> bool:
        return False
