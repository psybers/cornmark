"""Code-project API routes (P15-01)."""

from django.urls import path

from apps.projects.api import (
    CriterionCreateView,
    CriterionDetailView,
    CriterionReorderView,
    ProjectDetailView,
    ProjectListCreateView,
    ProjectPublishView,
    ProjectVersionDetailView,
    ProjectVersionListView,
    TestCreateView,
    TestDetailView,
    TestReorderView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/code-projects/",
        ProjectListCreateView.as_view(),
        name="code-project-list",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/",
        ProjectDetailView.as_view(),
        name="code-project-detail",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/publish/",
        ProjectPublishView.as_view(),
        name="code-project-publish",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/versions/",
        ProjectVersionListView.as_view(),
        name="code-project-version-list",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/versions/<int:version_id>/",
        ProjectVersionDetailView.as_view(),
        name="code-project-version-detail",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/tests/",
        TestCreateView.as_view(),
        name="code-project-test-create",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/tests/reorder/",
        TestReorderView.as_view(),
        name="code-project-test-reorder",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/tests/<int:test_id>/",
        TestDetailView.as_view(),
        name="code-project-test-detail",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/criteria/",
        CriterionCreateView.as_view(),
        name="code-project-criterion-create",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/criteria/reorder/",
        CriterionReorderView.as_view(),
        name="code-project-criterion-reorder",
    ),
    path(
        "courses/<str:course_id>/code-projects/<int:project_id>/criteria/<int:criterion_id>/",
        CriterionDetailView.as_view(),
        name="code-project-criterion-detail",
    ),
]
