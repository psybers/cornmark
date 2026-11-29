"""Quiz API routes (P25-01)."""

from django.urls import path

from apps.quizzes.api import QuizDetailView, QuizListCreateView

urlpatterns = [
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
