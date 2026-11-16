"""LMS connection API routes."""

from django.urls import path

from apps.lms.api import ConnectionDetailView, ConnectionListCreateView

urlpatterns = [
    path("lms/connections/", ConnectionListCreateView.as_view(), name="lms-connection-list"),
    path(
        "lms/connections/<int:connection_id>/",
        ConnectionDetailView.as_view(),
        name="lms-connection-detail",
    ),
]
