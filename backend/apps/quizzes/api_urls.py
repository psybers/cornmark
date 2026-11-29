"""Quiz API routes (P25-01)."""

from django.urls import path

from apps.quizzes.api import QuizDetailView, QuizListCreateView
from apps.quizzes.sync_prompts_api import (
    QuizSyncPromptListView,
    QuizSyncPromptResolveView,
)

urlpatterns = [
    # ADR 0076: Canvas-metadata change prompts for linked quizzes.
    path(
        "courses/<str:course_id>/quiz-sync-prompts/",
        QuizSyncPromptListView.as_view(),
        name="quiz-sync-prompt-list",
    ),
    path(
        "courses/<str:course_id>/quiz-sync-prompts/<int:prompt_id>/resolve/",
        QuizSyncPromptResolveView.as_view(),
        name="quiz-sync-prompt-resolve",
    ),
    path(
        "courses/<str:course_id>/quizzes/",
        QuizListCreateView.as_view(),
        name="quiz-list-create",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/",
        QuizDetailView.as_view(),
        name="quiz-detail",
    ),
]
