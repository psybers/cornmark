"""Quiz admin (P25-01).

Read-only like the other domain admins: configuration edits must go
through the API services so revision counters cannot be bypassed.
"""

from django.contrib import admin
from django.http import HttpRequest

from apps.quizzes.models import (
    Quiz,
    QuizAttempt,
    QuizImage,
    QuizQuestion,
    QuizQuestionMatchItem,
    QuizQuestionOption,
    QuizResponse,
)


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


@admin.register(QuizQuestion)
class QuizQuestionAdmin(_ReadOnlyAdmin):
    list_display = ("title", "quiz", "parent", "question_type", "points", "position")
    list_filter = ("question_type",)


@admin.register(QuizQuestionOption)
class QuizQuestionOptionAdmin(_ReadOnlyAdmin):
    list_display = ("text", "question", "position", "is_correct")


@admin.register(QuizQuestionMatchItem)
class QuizQuestionMatchItemAdmin(_ReadOnlyAdmin):
    list_display = ("left", "right", "question", "position")


@admin.register(QuizImage)
class QuizImageAdmin(_ReadOnlyAdmin):
    list_display = ("pk", "quiz", "content_type", "size_bytes", "created_at")
    list_filter = ("content_type",)


@admin.register(QuizAttempt)
class QuizAttemptAdmin(_ReadOnlyAdmin):
    list_display = ("quiz", "enrollment", "state", "submitted_at", "created_at")
    list_filter = ("state",)


@admin.register(QuizResponse)
class QuizResponseAdmin(_ReadOnlyAdmin):
    list_display = ("attempt", "question", "revision", "updated_at")
