"""PDF-assignment API routes (P20-01 to P20-04)."""

from django.urls import path

from apps.pdfassignments.api import (
    PdfAssignmentDetailView,
    PdfAssignmentDuplicateView,
    PdfAssignmentListCreateView,
    PdfAssignmentPublishView,
    PdfAssignmentUnpublishView,
)
from apps.pdfassignments.crops_api import LearnerPdfAnswerCropView
from apps.pdfassignments.extensions_api import (
    CoursePdfExtensionDetailView,
    CoursePdfExtensionListCreateView,
)
from apps.pdfassignments.groups_api import (
    LearnerPdfGroupMemberAddView,
    LearnerPdfGroupMemberRemoveView,
    LearnerPdfGroupView,
    StaffPdfGroupDetailView,
    StaffPdfGroupListCreateView,
    StaffPdfGroupMembersView,
)
from apps.pdfassignments.regrade_api import (
    LearnerPdfGradesView,
    LearnerPdfRegradeRequestCreateView,
    PdfRegradeRequestDetailView,
    PdfRegradeRequestListView,
    PdfRegradeRequestResolveView,
)
from apps.pdfassignments.selections_api import (
    LearnerPdfSelectionsView,
    StaffPdfVersionSelectionsView,
)
from apps.pdfassignments.submissions_api import (
    LearnerPdfAssignmentDetailView,
    LearnerPdfAssignmentListView,
    LearnerPdfSubmissionFilePageTextView,
    LearnerPdfSubmissionFileView,
    LearnerPdfSubmissionView,
    StaffPdfOnBehalfSubmissionView,
    StaffPdfSubmissionDetailView,
    StaffPdfSubmissionListView,
)
from apps.pdfassignments.templates_api import (
    LearnerPdfTemplateFileView,
    PdfTemplateDetailView,
    PdfTemplateFileView,
    PdfTemplatePageRenderView,
    PdfTemplateRevisionView,
)

urlpatterns = [
    path(
        "courses/<str:course_id>/pdf-assignments/",
        PdfAssignmentListCreateView.as_view(),
        name="pdf-assignment-list-create",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/duplicate/",
        PdfAssignmentDuplicateView.as_view(),
        name="pdf-assignment-duplicate",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/",
        PdfAssignmentDetailView.as_view(),
        name="pdf-assignment-detail",
    ),
    # ADR 0098: draft/published lifecycle gating learner visibility.
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/publish/",
        PdfAssignmentPublishView.as_view(),
        name="pdf-assignment-publish",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/unpublish/",
        PdfAssignmentUnpublishView.as_view(),
        name="pdf-assignment-unpublish",
    ),
    # ADR 0114: per-scope due-date extensions (instructor-managed).
    path(
        "courses/<str:course_id>/pdf-assignment-extensions/",
        CoursePdfExtensionListCreateView.as_view(),
        name="pdf-assignment-extension-list-create",
    ),
    path(
        "courses/<str:course_id>/pdf-assignment-extensions/<int:extension_id>/",
        CoursePdfExtensionDetailView.as_view(),
        name="pdf-assignment-extension-detail",
    ),
    # ADR 0064 parity: assignment group membership (staff correction path).
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/groups/",
        StaffPdfGroupListCreateView.as_view(),
        name="pdf-assignment-group-list",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/groups/<int:group_id>/",
        StaffPdfGroupDetailView.as_view(),
        name="pdf-assignment-group-detail",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/groups/<int:group_id>/members/",
        StaffPdfGroupMembersView.as_view(),
        name="pdf-assignment-group-members",
    ),
    # P20-04: learner assignment list/detail + submission upload/history.
    path(
        "learner/courses/<str:course_id>/assignments/",
        LearnerPdfAssignmentListView.as_view(),
        name="learner-pdf-assignment-list",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/",
        LearnerPdfAssignmentDetailView.as_view(),
        name="learner-pdf-assignment-detail",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/submission/",
        LearnerPdfSubmissionView.as_view(),
        name="learner-pdf-submission",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/submission/files/<int:file_id>/",
        LearnerPdfSubmissionFileView.as_view(),
        name="learner-pdf-submission-file",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/submission/files/<int:file_id>/page-text/",
        LearnerPdfSubmissionFilePageTextView.as_view(),
        name="learner-pdf-submission-file-page-text",
    ),
    # P22-01 (ADR 0074): per-attempt question page selections.
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/selections/",
        LearnerPdfSelectionsView.as_view(),
        name="learner-pdf-selections",
    ),
    # ADR 0115: staff regrade-request queue (instructor + TA reads,
    # instructor/last-grader resolves inside the service).
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/regrade-requests/",
        PdfRegradeRequestListView.as_view(),
        name="pdf-assignment-regrade-request-list",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/regrade-requests/<int:request_id>/",
        PdfRegradeRequestDetailView.as_view(),
        name="pdf-assignment-regrade-request-detail",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/regrade-requests/<int:request_id>/resolve/",
        PdfRegradeRequestResolveView.as_view(),
        name="pdf-assignment-regrade-request-resolve",
    ),
    # ADR 0115: learner released-grade document + dispute filing; both
    # 404 until staff release grades course-wide.
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/grades/",
        LearnerPdfGradesView.as_view(),
        name="learner-pdf-grades",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/grades/questions/<int:question_id>/answer-crop/",
        LearnerPdfAnswerCropView.as_view(),
        name="learner-pdf-answer-crop",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/regrade-requests/",
        LearnerPdfRegradeRequestCreateView.as_view(),
        name="learner-pdf-regrade-request-create",
    ),
    # P20-04: staff submission list/detail (files stream via submission-files).
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/submissions/",
        StaffPdfSubmissionListView.as_view(),
        name="pdf-assignment-submission-list",
    ),
    # ADR 0118: staff upload on behalf of a roster learner.
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/submissions/on-behalf/",
        StaffPdfOnBehalfSubmissionView.as_view(),
        name="pdf-assignment-submission-on-behalf",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/submissions/<int:submission_id>/",
        StaffPdfSubmissionDetailView.as_view(),
        name="pdf-assignment-submission-detail",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/submissions/<int:submission_id>/versions/<int:version_id>/selections/",
        StaffPdfVersionSelectionsView.as_view(),
        name="pdf-assignment-version-selections",
    ),
    # ADR 0119: fixed-length template chain (staff).
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/template/",
        PdfTemplateDetailView.as_view(),
        name="pdf-assignment-template",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/template/file/",
        PdfTemplateFileView.as_view(),
        name="pdf-assignment-template-file",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/template/revisions/<int:revision_id>/",
        PdfTemplateRevisionView.as_view(),
        name="pdf-assignment-template-revision",
    ),
    path(
        "courses/<str:course_id>/pdf-assignments/<int:pdf_id>/template/revisions/<int:revision_id>/pages/<int:page>/render/",
        PdfTemplatePageRenderView.as_view(),
        name="pdf-assignment-template-page-render",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/template/file/",
        LearnerPdfTemplateFileView.as_view(),
        name="learner-pdf-assignment-template-file",
    ),
    # ADR 0064 parity: learner group state + membership management.
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/group/",
        LearnerPdfGroupView.as_view(),
        name="learner-pdf-assignment-group",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/group/members/",
        LearnerPdfGroupMemberAddView.as_view(),
        name="learner-pdf-assignment-group-member-add",
    ),
    path(
        "learner/courses/<str:course_id>/assignments/<int:pdf_id>/group/members/<int:enrollment_id>/",
        LearnerPdfGroupMemberRemoveView.as_view(),
        name="learner-pdf-assignment-group-member-remove",
    ),
]
