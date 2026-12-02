"""PDF-assignment admin (P20-01).

Read-only like the other domain admins: configuration edits must go
through the API services so revision counters and ingestion-mode
transitions cannot be bypassed.
"""

from django.contrib import admin
from django.http import HttpRequest

from apps.pdfassignments.models import (
    PdfAssignment,
    PdfAssignmentGroup,
    PdfAssignmentGroupMember,
)


class _ReadOnlyAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(PdfAssignment)
class PdfAssignmentAdmin(_ReadOnlyAdmin):
    list_display = ("assignment", "course", "state", "group_submissions", "revision")
    list_filter = ("course", "state", "group_submissions")


@admin.register(PdfAssignmentGroup)
class PdfAssignmentGroupAdmin(_ReadOnlyAdmin):
    list_display = ("pk", "pdf_assignment", "created_at")
    list_filter = ("pdf_assignment__course",)


@admin.register(PdfAssignmentGroupMember)
class PdfAssignmentGroupMemberAdmin(_ReadOnlyAdmin):
    list_display = ("enrollment", "group", "pdf_assignment", "created_at")
    list_filter = ("pdf_assignment__course",)
