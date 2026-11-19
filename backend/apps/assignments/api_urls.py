"""Assignment outline API routes."""

from django.urls import path

from apps.assignments.api import (
    OutlinePublishView,
    OutlineView,
    QuestionCreateView,
    QuestionDetailView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/outline/",
        OutlineView.as_view(),
        name="assignment-outline",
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
