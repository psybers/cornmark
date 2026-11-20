"""Grading API routes."""

from django.urls import path

from apps.grading.api import GradingResultCreateView, GradingResultDetailView, ScorePreviewView

urlpatterns = [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/score-preview/",
        ScorePreviewView.as_view(),
        name="grading-score-preview",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/results/",
        GradingResultCreateView.as_view(),
        name="grading-result-create",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/results/<int:result_id>/",
        GradingResultDetailView.as_view(),
        name="grading-result-detail",
    ),
]
