"""Exam template API routes."""

from django.urls import path

from apps.exams.api import (
    CropPreviewView,
    ExamTemplateDetailView,
    PacketPageOrderView,
    PacketPageRenderView,
    RevisionCreateView,
    RevisionPageRenderView,
    ScanBatchDetailView,
    ScanBatchListCreateView,
    ScanBatchPageOrderView,
    ScanBatchPageRenderView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-template/",
        ExamTemplateDetailView.as_view(),
        name="exam-template-detail",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-template/revisions/<int:revision_id>/",
        RevisionCreateView.as_view(),
        name="exam-template-revision",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-template/revisions/<int:revision_id>/pages/<int:page>/render/",
        RevisionPageRenderView.as_view(),
        name="exam-template-page-render",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-template/revisions/<int:revision_id>/preview-crops/",
        CropPreviewView.as_view(),
        name="exam-template-crop-preview",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-batches/",
        ScanBatchListCreateView.as_view(),
        name="exam-batch-list",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-batches/<int:batch_id>/",
        ScanBatchDetailView.as_view(),
        name="exam-batch-detail",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-batches/<int:batch_id>/page-order/",
        ScanBatchPageOrderView.as_view(),
        name="exam-batch-page-order",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-batches/<int:batch_id>/pages/<int:page>/render/",
        ScanBatchPageRenderView.as_view(),
        name="exam-batch-page-render",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-packets/<int:packet_id>/page-order/",
        PacketPageOrderView.as_view(),
        name="exam-packet-page-order",
    ),
    path(
        "courses/<str:course_id>/assignments/<int:assignment_id>/exam-packets/<int:packet_id>/pages/<int:page>/render/",
        PacketPageRenderView.as_view(),
        name="exam-packet-page-render",
    ),
]
