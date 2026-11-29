"""PDF-assignment API routes (P20-01)."""

from django.urls import path

from apps.pdfassignments.api import (
    PdfAssignmentDetailView,
    PdfAssignmentListCreateView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/pdf-assignments/",
        PdfAssignmentListCreateView.as_view(),
        name="pdf-assignment-list-create",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/",
        PdfAssignmentDetailView.as_view(),
        name="pdf-assignment-detail",
    ),
]
