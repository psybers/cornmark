"""Versioned JSON API routes mounted at /api/v1/."""

from django.urls import path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.permissions import IsAuthenticated

from apps.accounts.api import (
    ChangePasswordView,
    CsrfTokenView,
    JoinInviteInfoView,
    JoinRequestCreateView,
    LoginView,
    LogoutView,
    MeView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    StudentRegistrationCreateView,
)
from apps.assessment_packages.api_urls import urlpatterns as assessment_package_urlpatterns
from apps.assignments.api_urls import urlpatterns as assignment_urlpatterns
from apps.courses.api_urls import urlpatterns as course_urlpatterns
from apps.exams.api_urls import urlpatterns as exam_urlpatterns
from apps.grading.api_urls import urlpatterns as grading_urlpatterns
from apps.grouping.api_urls import urlpatterns as grouping_urlpatterns
from apps.jobs.api_urls import urlpatterns as job_urlpatterns
from apps.lms.api_urls import urlpatterns as lms_urlpatterns
from apps.notifications.api_urls import urlpatterns as notification_urlpatterns
from apps.pdfassignments.api_urls import urlpatterns as pdfassignment_urlpatterns
from apps.projects.api_urls import urlpatterns as project_urlpatterns
from apps.quizzes.api_urls import urlpatterns as quiz_urlpatterns
from config.views import AppConfigView, HealthView

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("config/", AppConfigView.as_view(), name="app-config"),
    path("auth/csrf/", CsrfTokenView.as_view(), name="auth-csrf"),
    path("auth/login/", LoginView.as_view(), name="auth-login"),
    path("auth/logout/", LogoutView.as_view(), name="auth-logout"),
    path("auth/password-reset/", PasswordResetRequestView.as_view(), name="auth-password-reset"),
    path(
        "auth/password-reset/confirm/",
        PasswordResetConfirmView.as_view(),
        name="auth-password-reset-confirm",
    ),
    path("auth/me/", MeView.as_view(), name="auth-me"),
    path(
        "auth/me/password/",
        ChangePasswordView.as_view(),
        name="auth-change-password",
    ),
    path(
        "registrations/",
        StudentRegistrationCreateView.as_view(),
        name="student-registration-create",
    ),
    path(
        "invites/<str:token>/",
        JoinInviteInfoView.as_view(),
        name="join-invite-info",
    ),
    path(
        "invites/<str:token>/join/",
        JoinRequestCreateView.as_view(),
        name="join-request-create",
    ),
    *course_urlpatterns,
    *assignment_urlpatterns,
    *assessment_package_urlpatterns,
    *grading_urlpatterns,
    *lms_urlpatterns,
    *exam_urlpatterns,
    *grouping_urlpatterns,
    *job_urlpatterns,
    *project_urlpatterns,
    *pdfassignment_urlpatterns,
    *quiz_urlpatterns,
    *notification_urlpatterns,
    path(
        "schema/",
        SpectacularAPIView.as_view(permission_classes=[IsAuthenticated]),
        name="schema",
    ),
    path(
        "schema/swagger/",
        SpectacularSwaggerView.as_view(url_name="schema", permission_classes=[IsAuthenticated]),
        name="swagger",
    ),
]
