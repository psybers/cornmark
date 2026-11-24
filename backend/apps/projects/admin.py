"""Code-project admin (P15-01).

All models are read-only in admin: configuration edits must go through
the API services so publish snapshots, revision counters, and stable
criterion identities cannot be bypassed. ``ProjectVersion`` snapshots
are immutable audit data.
"""

from django.contrib import admin
from django.http import HttpRequest

from apps.projects.models import CodeProject, ManualCriterion, ProjectTest, ProjectVersion


class _ReadOnlyAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return False


@admin.register(CodeProject)
class CodeProjectAdmin(_ReadOnlyAdmin):
    list_display = ("assignment", "course", "state", "active_version", "revision")
    list_filter = ("course", "state")


@admin.register(ProjectVersion)
class ProjectVersionAdmin(_ReadOnlyAdmin):
    list_display = ("project", "version", "published_at", "published_by")
    list_filter = ("project__course",)


@admin.register(ProjectTest)
class ProjectTestAdmin(_ReadOnlyAdmin):
    list_display = ("name", "project", "kind", "points", "visibility", "position")
    list_filter = ("project__course", "kind", "visibility")


@admin.register(ManualCriterion)
class ManualCriterionAdmin(_ReadOnlyAdmin):
    list_display = ("name", "project", "max_points", "stable_key", "position")
    list_filter = ("project__course",)
    search_fields = ("name",)
