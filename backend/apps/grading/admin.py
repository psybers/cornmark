from django.contrib import admin
from django.http import HttpRequest

from apps.grading.models import GradingResult, GradingResultEntry, GradingResultItem


@admin.register(GradingResult)
class GradingResultAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("version", "question", "status", "score", "revision", "updated_at")
    list_filter = ("status",)


@admin.register(GradingResultItem)
class GradingResultItemAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("result", "entry")


@admin.register(GradingResultEntry)
class GradingResultEntryAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only: audit rows are append-only (PLAN.md §3)."""

    list_display = ("result", "actor", "revision", "created_at")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False
