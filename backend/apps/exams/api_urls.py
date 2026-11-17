"""Exam template API routes."""

from django.urls import path

from apps.exams.api import (
    CropPreviewView,
    ExamTemplateDetailView,
    RevisionCreateView,
    RevisionPageRenderView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-template/",
        ExamTemplateDetailView.as_view(),
        name="exam-template-detail",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-template/revisions/<int:revision_id>/",
        RevisionCreateView.as_view(),
        name="exam-template-revision",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-template/revisions/<int:revision_id>/pages/<int:page>/render/",
        RevisionPageRenderView.as_view(),
        name="exam-template-page-render",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-template/revisions/<int:revision_id>/preview-crops/",
        CropPreviewView.as_view(),
        name="exam-template-crop-preview",
    ),
]
