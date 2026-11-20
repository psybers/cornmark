"""Grading API routes."""

from django.urls import path

from apps.grading.api import (
    AcknowledgeAttemptView,
    GradingProgressView,
    GradingResultCreateView,
    GradingResultDetailView,
    ScorePreviewView,
    SubmissionExclusionView,
)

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
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/progress/",
        GradingProgressView.as_view(),
        name="grading-progress",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/submissions/<int:submission_id>/acknowledge-attempt/",
        AcknowledgeAttemptView.as_view(),
        name="submission-acknowledge-attempt",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/submissions/<int:submission_id>/exclusion/",
        SubmissionExclusionView.as_view(),
        name="submission-exclusion",
    ),
]
