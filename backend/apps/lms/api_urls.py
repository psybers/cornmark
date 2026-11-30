"""LMS connection API routes."""

from django.urls import path

from apps.lms.api import (
    ConnectionAuthorizeView,
    ConnectionDetailView,
    ConnectionJobDetailView,
    ConnectionJobListView,
    ConnectionListCreateView,
    ConnectionSyncView,
    OAuthCallbackView,
    SubmissionFileDownloadView,
)

urlpatterns = [
    path("lms/connections/", ConnectionListCreateView.as_view(), name="lms-connection-list"),
    path(
        "lms/connections/<int:connection_id>/",
        ConnectionDetailView.as_view(),
        name="lms-connection-detail",
    ),
    path(
        "lms/connections/<int:connection_id>/authorize/",
        ConnectionAuthorizeView.as_view(),
        name="lms-connection-authorize",
    ),
    path("lms/oauth/callback/", OAuthCallbackView.as_view(), name="lms-oauth-callback"),
    path(
        "lms/connections/<int:connection_id>/sync/",
        ConnectionSyncView.as_view(),
        name="lms-connection-sync",
    ),
    path(
        "lms/connections/<int:connection_id>/jobs/",
        ConnectionJobListView.as_view(),
        name="lms-connection-jobs",
    ),
    path(
        "lms/connections/<int:connection_id>/jobs/<int:job_id>/",
        ConnectionJobDetailView.as_view(),
        name="lms-connection-job-detail",
    ),
    path(
        "courses/<str:course_id>/submission-files/<int:file_id>/",
        SubmissionFileDownloadView.as_view(),
        name="submission-file-download",
    ),
]
