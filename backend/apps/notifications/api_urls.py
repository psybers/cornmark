"""Notification API routes."""

from django.urls import path

from apps.notifications.api import NotificationPreferencesView

urlpatterns = [
    path(
        "notifications/preferences/",
        NotificationPreferencesView.as_view(),
        name="notification-preferences",
    ),
]
