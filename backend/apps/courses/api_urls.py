"""Course-scoped API routes."""

from django.urls import path

from apps.courses.api import (
    CourseAssignmentListView,
    CourseDetailView,
    CourseListView,
    CourseMemberDetailView,
    CourseMemberListView,
    CourseRosterView,
)

urlpatterns = [
    path("courses/", CourseListView.as_view(), name="course-list"),
    path("courses/<str:course_id>/", CourseDetailView.as_view(), name="course-detail"),
    path(
        "courses/<str:course_id>/assignments/",
        CourseAssignmentListView.as_view(),
        name="course-assignment-list",
    ),
    path(
        "courses/<str:course_id>/roster/",
        CourseRosterView.as_view(),
        name="course-roster-list",
    ),
    path(
        "courses/<str:course_id>/members/",
        CourseMemberListView.as_view(),
        name="course-member-list",
    ),
    path(
        "courses/<str:course_id>/members/<str:member_id>/",
        CourseMemberDetailView.as_view(),
        name="course-member-detail",
    ),
]
