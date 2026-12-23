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
    SubmissionFilePageTextView,
)
from apps.lms.lti_api import (
    LtiDeepLinkAssignmentsView,
    LtiDeepLinkCompleteView,
    LtiDeepLinkCoursesView,
    LtiJwksView,
    LtiLaunchView,
    LtiLineItemCreateView,
    LtiLocalAssignmentCreateView,
    LtiLoginView,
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
    path("lti/jwks.json", LtiJwksView.as_view(), name="lti-jwks"),
    path("lti/login/", LtiLoginView.as_view(), name="lti-login"),
    path("lti/launch/", LtiLaunchView.as_view(), name="lti-launch"),
    path(
        "lti/deep-link/courses/",
        LtiDeepLinkCoursesView.as_view(),
        name="lti-deep-link-courses",
    ),
    path(
        "lti/deep-link/assignments/",
        LtiDeepLinkAssignmentsView.as_view(),
        name="lti-deep-link-assignments",
    ),
    path(
        "lti/deep-link/complete/",
        LtiDeepLinkCompleteView.as_view(),
        name="lti-deep-link-complete",
    ),
    path(
        "courses/<str:course_id>/assignments/local/",
        LtiLocalAssignmentCreateView.as_view(),
        name="lti-local-assignment-create",
    ),
    path(
        "courses/<str:course_id>/lti/lineitems/",
        LtiLineItemCreateView.as_view(),
        name="lti-lineitem-create",
    ),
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
    path(
        "courses/<str:course_id>/submission-files/<int:file_id>/page-text/",
        SubmissionFilePageTextView.as_view(),
        name="submission-file-page-text",
    ),
]
