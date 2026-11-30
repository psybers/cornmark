"""Django admin for LTI deployment management (ADR 0096).

``LtiDeployment`` rows are staff-managed platform registrations; use the
``create_lti_deployment`` service (shell or admin) so the paired
``LmsConnection(provider="lti")`` anchor is created atomically.
"""

from django.contrib import admin

from apps.lms.models import LtiCourseLink, LtiDeployment, LtiLineItem


@admin.register(LtiDeployment)
class LtiDeploymentAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("name", "issuer", "client_id", "deployment_id", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("name", "issuer", "client_id")
    readonly_fields = ("created_at",)


@admin.register(LtiCourseLink)
class LtiCourseLinkAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("course", "deployment", "context_id", "last_launch_at")
    search_fields = ("context_id", "context_title", "course__name")
    readonly_fields = ("created_at", "last_launch_at")


@admin.register(LtiLineItem)
class LtiLineItemAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("label", "link", "score_maximum", "created_at")
    search_fields = ("label", "lineitem_id")
    readonly_fields = ("created_at",)
