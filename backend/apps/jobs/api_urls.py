"""Course-scoped job API routes."""

from django.urls import path

from apps.jobs.api import (
    CourseJobCancelView,
    CourseJobDetailView,
    CourseJobListCreateView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/jobs/",
        CourseJobListCreateView.as_view(),
        name="course-job-list",
    ),
    path(
        "courses/<str:course_id>/jobs/<str:job_id>/",
        CourseJobDetailView.as_view(),
        name="course-job-detail",
    ),
    path(
        "courses/<str:course_id>/jobs/<str:job_id>/cancel/",
        CourseJobCancelView.as_view(),
        name="course-job-cancel",
    ),
]
