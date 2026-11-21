"""Grading API routes."""

from django.urls import path

from apps.grading.api import (
    AcknowledgeAttemptView,
    FileRotationView,
    GradingProgressView,
    GradingResultCreateView,
    GradingResultDetailView,
    GradingVersionResultView,
    GradingVersionWorkspaceView,
    QuestionCommentsView,
    ScorePreviewView,
    SubmissionExclusionView,
    ViewerStateView,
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
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/versions/<int:version_id>/results/",
        GradingVersionResultView.as_view(),
        name="grading-version-result",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/questions/<int:question_id>/comments/",
        QuestionCommentsView.as_view(),
        name="grading-question-comments",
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
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/versions/<int:version_id>/workspace/",
        GradingVersionWorkspaceView.as_view(),
        name="grading-version-workspace",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/versions/<int:version_id>/view/",
        ViewerStateView.as_view(),
        name="grading-viewer-state",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/files/<int:file_id>/rotation/",
        FileRotationView.as_view(),
        name="grading-file-rotation",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/submissions/<int:submission_id>/exclusion/",
        SubmissionExclusionView.as_view(),
        name="submission-exclusion",
    ),
]
