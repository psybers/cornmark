"""Quiz API routes (P25-01)."""

from django.urls import path

from apps.quizzes.api import QuizDetailView, QuizListCreateView
from apps.quizzes.images_api import QuizImageDetailView, QuizImagesView
from apps.quizzes.questions_api import (
    QuizPublishView,
    QuizQuestionDetailView,
    QuizQuestionsView,
    QuizUnpublishView,
)
from apps.quizzes.sync_prompts_api import (
    QuizSyncPromptListView,
    QuizSyncPromptResolveView,
)

urlpatterns = [
    # Phase 26: question tree + publish lifecycle.
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/questions/",
        QuizQuestionsView.as_view(),
        name="quiz-questions",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/questions/<int:quiz_question_id>/",
        QuizQuestionDetailView.as_view(),
        name="quiz-question-detail",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/publish/",
        QuizPublishView.as_view(),
        name="quiz-publish",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/unpublish/",
        QuizUnpublishView.as_view(),
        name="quiz-unpublish",
    ),
    # Phase 26: private images for question Markdown (ADR 0079).
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/images/",
        QuizImagesView.as_view(),
        name="quiz-images",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/images/<int:image_id>/",
        QuizImageDetailView.as_view(),
        name="quiz-image-detail",
    ),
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
