"""URL configuration for CornMark."""

from django.contrib import admin
from django.urls import include, path, re_path

from config import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include("config.api_urls")),
    # SPA fallback: everything except /api/ and /admin/ serves the React
    # app so client-side deep links work in production (ADR 0013).
    # Unmatched API paths still reach handler404 and return the JSON
    # error envelope instead of index.html.
    re_path(r"^(?!api(?:/|$)|admin(?:/|$)).*", views.spa_index),
]

handler404 = views.handler404
