"""Course-scoped API routes."""

from django.urls import path

from apps.courses.api import (
    CourseAssignmentListView,
    CourseDetailView,
    CourseInviteDetailView,
    CourseInviteRotateView,
    CourseListView,
    CourseMemberDetailView,
    CourseMemberListView,
    CourseRegistrationApproveView,
    CourseRegistrationListView,
    CourseRegistrationRejectView,
    CourseRegistrationRevokeView,
    CourseRosterView,
    CourseSettingsView,
    LearnerEnrollmentListView,
    LearnerExamListView,
    LearnerRegistrationView,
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
        "courses/<str:course_id>/settings/",
        CourseSettingsView.as_view(),
        name="course-settings",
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
    path(
        "courses/<str:course_id>/registrations/",
        CourseRegistrationListView.as_view(),
        name="course-registration-list",
    ),
    path(
        "courses/<str:course_id>/registrations/<str:registration_id>/approve/",
        CourseRegistrationApproveView.as_view(),
        name="course-registration-approve",
    ),
    path(
        "courses/<str:course_id>/registrations/<str:registration_id>/reject/",
        CourseRegistrationRejectView.as_view(),
        name="course-registration-reject",
    ),
    path(
        "courses/<str:course_id>/registrations/<str:registration_id>/revoke/",
        CourseRegistrationRevokeView.as_view(),
        name="course-registration-revoke",
    ),
    path(
        "courses/<str:course_id>/invite/",
        CourseInviteDetailView.as_view(),
        name="course-invite",
    ),
    path(
        "courses/<str:course_id>/invite/rotate/",
        CourseInviteRotateView.as_view(),
        name="course-invite-rotate",
    ),
    path(
        "learner/courses/<str:course_id>/exams/",
        LearnerExamListView.as_view(),
        name="learner-exam-list",
    ),
    path(
        "learner/enrollments/",
        LearnerEnrollmentListView.as_view(),
        name="learner-enrollment-list",
    ),
    path(
        "learner/registration/",
        LearnerRegistrationView.as_view(),
        name="learner-registration",
    ),
]
