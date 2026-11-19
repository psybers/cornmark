"""Grading API routes."""

from django.urls import path

from apps.grading.api import ScorePreviewView

urlpatterns = [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/grading/score-preview/",
        ScorePreviewView.as_view(),
        name="grading-score-preview",
    ),
]
