"""Similar-answer grouping API routes (P12-02)."""

from django.urls import path

from apps.grouping.api import (
    AnswerCropView,
    AnswerGroupRunAnswersView,
    AnswerGroupRunCancelView,
    AnswerGroupRunDetailView,
    AnswerGroupRunGroupsView,
    AnswerGroupRunRetryView,
    AnswerQuestionConfigView,
    AnswerQuestionRunsView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/answer-questions/<int:question_id>/config/",
        AnswerQuestionConfigView.as_view(),
        name="answer-question-config",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/answer-questions/<int:question_id>/runs/",
        AnswerQuestionRunsView.as_view(),
        name="answer-question-runs",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/answer-group-runs/<int:run_id>/",
        AnswerGroupRunDetailView.as_view(),
        name="answer-group-run-detail",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/answer-group-runs/<int:run_id>/groups/",
        AnswerGroupRunGroupsView.as_view(),
        name="answer-group-run-groups",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/answer-group-runs/<int:run_id>/answers/",
        AnswerGroupRunAnswersView.as_view(),
        name="answer-group-run-answers",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/answer-group-runs/<int:run_id>/answers/<int:version_id>/crop/",
        AnswerCropView.as_view(),
        name="answer-group-run-answer-crop",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/answer-group-runs/<int:run_id>/cancel/",
        AnswerGroupRunCancelView.as_view(),
        name="answer-group-run-cancel",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/answer-group-runs/<int:run_id>/retry/",
        AnswerGroupRunRetryView.as_view(),
        name="answer-group-run-retry",
    ),
]
