"""Quiz admin (P25-01).

Read-only like the other domain admins: configuration edits must go
through the API services so revision counters cannot be bypassed.
"""

from django.contrib import admin
from django.http import HttpRequest

from apps.quizzes.models import Quiz


class _ReadOnlyAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(Quiz)
class QuizAdmin(_ReadOnlyAdmin):
    list_display = ("assignment", "course", "state", "revision")
    list_filter = ("course", "state")
