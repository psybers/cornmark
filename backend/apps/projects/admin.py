"""Code-project admin (P15-01).

All models are read-only in admin: configuration edits must go through
the API services so publish snapshots, revision counters, and stable
criterion identities cannot be bypassed. ``ProjectVersion`` snapshots
are immutable audit data.
"""

from django import forms
from django.contrib import admin
from django.http import HttpRequest

from apps.projects import languages
from apps.projects.models import (
    CodeProject,
    ManualCriterion,
    ProjectLanguageConfig,
    ProjectTest,
    ProjectVersion,
)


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


class _SuperuserOnlyMixin:
    """Every admin permission requires ``request.user.is_superuser``."""

    def _superuser_only(self, request: HttpRequest) -> bool:
        return bool(request.user.is_superuser)

    def has_module_permission(self, request: HttpRequest) -> bool:
        return self._superuser_only(request)

    def has_view_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return self._superuser_only(request)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return self._superuser_only(request)

    def has_change_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return self._superuser_only(request)

    def has_delete_permission(self, request: HttpRequest, obj: object = None) -> bool:
        return self._superuser_only(request)


class ProjectLanguageConfigForm(forms.ModelForm):  # type: ignore[type-arg]
    class Meta:
        model = ProjectLanguageConfig
        fields = "__all__"

    def clean_name(self) -> str:
        name = str(self.cleaned_data.get("name", "")).strip()
        if name not in languages.language_names():
            raise forms.ValidationError(
                f"Unknown language {name!r}; it must match a registered "
                "code-project language adapter."
            )
        return name


@admin.register(ProjectLanguageConfig)
class ProjectLanguageConfigAdmin(_SuperuserOnlyMixin, admin.ModelAdmin):  # type: ignore[type-arg]
    """Superuser-only management of which languages new projects may use.

    ``enabled=False`` hides a language from the project-creation
    dropdown; existing projects keep it (ADR 0055).
    """

    form = ProjectLanguageConfigForm
    list_display = ("name", "label", "enabled", "updated_at")
    list_filter = ("enabled",)
    search_fields = ("name", "label")
