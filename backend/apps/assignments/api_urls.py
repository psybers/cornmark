"""Assignment outline API routes."""

from django.urls import path

from apps.assignments.api import (
    AssignmentGradingSetupPolicyView,
    AssignmentRegradeWindowView,
    OutlinePublishView,
    OutlineView,
    QuestionCreateView,
    QuestionDetailView,
    RubricCopyView,
    RubricEntryCreateView,
    RubricEntryDetailView,
    RubricView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/",
        OutlineView.as_view(),
        name="assignment-outline",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/regrade-window/",
        AssignmentRegradeWindowView.as_view(),
        name="assignment-regrade-window",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading-setup-edit-policy/",
        AssignmentGradingSetupPolicyView.as_view(),
        name="assignment-grading-setup-edit-policy",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/publish/",
        OutlinePublishView.as_view(),
        name="outline-publish",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/questions/",
        QuestionCreateView.as_view(),
        name="outline-question-create",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/questions/<int:question_id>/",
        QuestionDetailView.as_view(),
        name="outline-question-detail",
    ),
]

urlpatterns += [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/questions/<int:question_id>/rubric/",
        RubricView.as_view(),
        name="outline-question-rubric",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/questions/<int:question_id>/rubric/entries/",
        RubricEntryCreateView.as_view(),
        name="rubric-entry-create",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/questions/<int:question_id>/rubric/entries/<int:entry_id>/",
        RubricEntryDetailView.as_view(),
        name="rubric-entry-detail",
    ),
]

urlpatterns += [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/questions/<int:question_id>/rubric/copy/",
        RubricCopyView.as_view(),
        name="rubric-copy",
    ),
]
