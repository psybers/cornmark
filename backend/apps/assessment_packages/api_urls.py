"""Portable assessment-package API routes."""

from django.urls import path

from apps.assessment_packages.api import (
    ExportableAssessmentListView,
    ExportDetailView,
    ExportDownloadView,
    ExportListCreateView,
    ImportDetailView,
    ImportListCreateView,
    ImportStartView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/assessment-packages/exportable/",
        ExportableAssessmentListView.as_view(),
        name="assessment-package-exportable",
    ),
    path(
        "courses/<str:course_id>/assessment-packages/exports/",
        ExportListCreateView.as_view(),
        name="assessment-package-export-list",
    ),
    path(
        "courses/<str:course_id>/assessment-packages/exports/<str:artifact_id>/",
        ExportDetailView.as_view(),
        name="assessment-package-export-detail",
    ),
    path(
        "courses/<str:course_id>/assessment-packages/exports/<str:artifact_id>/download/",
        ExportDownloadView.as_view(),
        name="assessment-package-export-download",
    ),
    path(
        "courses/<str:course_id>/assessment-packages/imports/",
        ImportListCreateView.as_view(),
        name="assessment-package-import-list",
    ),
    path(
        "courses/<str:course_id>/assessment-packages/imports/<str:artifact_id>/",
        ImportDetailView.as_view(),
        name="assessment-package-import-detail",
    ),
    path(
        "courses/<str:course_id>/assessment-packages/imports/<str:artifact_id>/start/",
        ImportStartView.as_view(),
        name="assessment-package-import-start",
    ),
]
