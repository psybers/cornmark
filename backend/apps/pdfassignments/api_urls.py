"""PDF-assignment API routes (P20-01/P20-02)."""

from django.urls import path

from apps.pdfassignments.api import (
    PdfAssignmentDetailView,
    PdfAssignmentListCreateView,
)
from apps.pdfassignments.groups_api import (
    LearnerPdfGroupMemberAddView,
    LearnerPdfGroupMemberRemoveView,
    LearnerPdfGroupView,
    StaffPdfGroupDetailView,
    StaffPdfGroupListCreateView,
    StaffPdfGroupMembersView,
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
    # ADR 0064 parity: assignment group membership (staff correction path).
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/groups/",
        StaffPdfGroupListCreateView.as_view(),
        name="pdf-assignment-group-list",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/groups/<int:group_id>/",
        StaffPdfGroupDetailView.as_view(),
        name="pdf-assignment-group-detail",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/groups/<int:group_id>/members/",
        StaffPdfGroupMembersView.as_view(),
        name="pdf-assignment-group-members",
    ),
    # ADR 0064 parity: learner group state + membership management.
    path(
        "learner/courses/<str:course_id>/pdf-assignments/<int:pdf_id>/group/",
        LearnerPdfGroupView.as_view(),
        name="learner-pdf-assignment-group",
    ),
    path(
        "learner/courses/<str:course_id>/pdf-assignments/<int:pdf_id>/group/members/",
        LearnerPdfGroupMemberAddView.as_view(),
        name="learner-pdf-assignment-group-member-add",
    ),
    path(
        "learner/courses/<str:course_id>/pdf-assignments/<int:pdf_id>/group/members/<int:enrollment_id>/",
        LearnerPdfGroupMemberRemoveView.as_view(),
        name="learner-pdf-assignment-group-member-remove",
    ),
]
