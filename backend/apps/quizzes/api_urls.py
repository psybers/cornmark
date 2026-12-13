"""Quiz API routes (P25-01)."""

from django.urls import path

from apps.quizzes.api import QuizDetailView, QuizDuplicateView, QuizListCreateView
from apps.quizzes.attempts_api import (
    LearnerAttemptSubmitView,
    LearnerAttemptView,
    LearnerQuizDetailView,
    LearnerQuizListView,
    LearnerResponseFileDownloadView,
    LearnerResponseFileView,
    LearnerResponseView,
    QuizPreviewView,
    StaffAttemptExtraTimeView,
    StaffAttemptFileView,
    StaffAttemptListView,
)
from apps.quizzes.export_api import (
    QuizExportDetailView,
    QuizExportListCreateView,
    QuizExportReconcileView,
    QuizExportRetryView,
    QuizResponsesCsvView,
)
from apps.quizzes.extensions_api import (
    CourseQuizExtensionDetailView,
    CourseQuizExtensionListCreateView,
)
from apps.quizzes.grading_api import (
    QuizAttemptGradeView,
    QuizGradingGroupsView,
    QuizGroupGradeApplyView,
    QuizReleaseView,
)
from apps.quizzes.images_api import QuizImageDetailView, QuizImagesView
from apps.quizzes.questions_api import (
    QuizPublishView,
    QuizQuestionDetailView,
    QuizQuestionsView,
    QuizUnpublishView,
)
from apps.quizzes.regrade_api import (
    LearnerQuizRegradeRequestCreateView,
    QuizRegradeRequestDetailView,
    QuizRegradeRequestListView,
    QuizRegradeRequestResolveView,
)
from apps.quizzes.sync_prompts_api import (
    QuizSyncPromptListView,
    QuizSyncPromptResolveView,
)

urlpatterns = [
    # Phase 26: question tree + publish lifecycle.
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/questions/",
        QuizQuestionsView.as_view(),
        name="quiz-questions",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/questions/<int:quiz_question_id>/",
        QuizQuestionDetailView.as_view(),
        name="quiz-question-detail",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/publish/",
        QuizPublishView.as_view(),
        name="quiz-publish",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/unpublish/",
        QuizUnpublishView.as_view(),
        name="quiz-unpublish",
    ),
    # Phase 26: private images for question Markdown (ADR 0080).
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/images/",
        QuizImagesView.as_view(),
        name="quiz-images",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/images/<int:image_id>/",
        QuizImageDetailView.as_view(),
        name="quiz-image-detail",
    ),
    # ADR 0076: LMS-metadata change prompts for linked quizzes.
    path(
        "courses/<str:course_id>/quiz-sync-prompts/",
        QuizSyncPromptListView.as_view(),
        name="quiz-sync-prompt-list",
    ),
    path(
        "courses/<str:course_id>/quiz-sync-prompts/<int:prompt_id>/resolve/",
        QuizSyncPromptResolveView.as_view(),
        name="quiz-sync-prompt-resolve",
    ),
    path(
        "courses/<str:course_id>/quizzes/",
        QuizListCreateView.as_view(),
        name="quiz-list-create",
    ),
    path(
        "courses/<str:course_id>/quizzes/duplicate/",
        QuizDuplicateView.as_view(),
        name="quiz-duplicate",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/",
        QuizDetailView.as_view(),
        name="quiz-detail",
    ),
    # ADR 0114: per-learner due-date extensions (instructor-managed).
    path(
        "courses/<str:course_id>/quiz-extensions/",
        CourseQuizExtensionListCreateView.as_view(),
        name="quiz-extension-list-create",
    ),
    path(
        "courses/<str:course_id>/quiz-extensions/<int:extension_id>/",
        CourseQuizExtensionDetailView.as_view(),
        name="quiz-extension-detail",
    ),
    # Phase 27: learner quiz-taking + staff attempt review (no scores).
    path(
        "learner/courses/<str:course_id>/quizzes/",
        LearnerQuizListView.as_view(),
        name="learner-quiz-list",
    ),
    path(
        "learner/courses/<str:course_id>/quizzes/<int:quiz_id>/",
        LearnerQuizDetailView.as_view(),
        name="learner-quiz-detail",
    ),
    path(
        "learner/courses/<str:course_id>/quizzes/<int:quiz_id>/attempt/",
        LearnerAttemptView.as_view(),
        name="learner-quiz-attempt",
    ),
    path(
        "learner/courses/<str:course_id>/quizzes/<int:quiz_id>/attempt/submit/",
        LearnerAttemptSubmitView.as_view(),
        name="learner-quiz-attempt-submit",
    ),
    path(
        "learner/courses/<str:course_id>/quizzes/<int:quiz_id>/attempt/responses/<int:question_id>/",
        LearnerResponseView.as_view(),
        name="learner-quiz-response",
    ),
    path(
        "learner/courses/<str:course_id>/quizzes/<int:quiz_id>/attempt/responses/<int:question_id>/file/",
        LearnerResponseFileView.as_view(),
        name="learner-quiz-response-file",
    ),
    path(
        "learner/courses/<str:course_id>/quizzes/<int:quiz_id>/attempt/responses/<int:question_id>/file/download/",
        LearnerResponseFileDownloadView.as_view(),
        name="learner-quiz-response-file-download",
    ),
    # Staff learner-safe preview (read-only; works for draft quizzes).
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/preview/",
        QuizPreviewView.as_view(),
        name="quiz-preview",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/attempts/",
        StaffAttemptListView.as_view(),
        name="quiz-attempt-list",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/attempts/<int:attempt_id>/responses/<int:question_id>/file/",
        StaffAttemptFileView.as_view(),
        name="quiz-attempt-response-file",
    ),
    # ADR 0113: per-attempt extra time on timed quizzes (staff).
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/attempts/<int:attempt_id>/extra-time/",
        StaffAttemptExtraTimeView.as_view(),
        name="quiz-attempt-extra-time",
    ),
    # Per-question grading groups + bulk grade apply (staff).
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/questions/<int:question_id>/grading-groups/",
        QuizGradingGroupsView.as_view(),
        name="quiz-grading-groups",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/questions/<int:question_id>/grades/apply/",
        QuizGroupGradeApplyView.as_view(),
        name="quiz-group-grade-apply",
    ),
    # Phase 28: manual grades + release (staff only).
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/attempts/<int:attempt_id>/grades/<int:question_id>/",
        QuizAttemptGradeView.as_view(),
        name="quiz-attempt-grade",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/release/",
        QuizReleaseView.as_view(),
        name="quiz-release",
    ),
    # Phase 29: LMS grade export + responses CSV.
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/exports/",
        QuizExportListCreateView.as_view(),
        name="quiz-export-list",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/exports/<int:batch_id>/",
        QuizExportDetailView.as_view(),
        name="quiz-export-detail",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/exports/<int:batch_id>/reconcile/",
        QuizExportReconcileView.as_view(),
        name="quiz-export-reconcile",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/exports/<int:batch_id>/retry/",
        QuizExportRetryView.as_view(),
        name="quiz-export-retry",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/responses.csv",
        QuizResponsesCsvView.as_view(),
        name="quiz-responses-csv",
    ),
    # ADR 0085: learner disputes + staff regrade-request queue.
    path(
        "learner/courses/<str:course_id>/quizzes/<int:quiz_id>/regrade-requests/",
        LearnerQuizRegradeRequestCreateView.as_view(),
        name="learner-quiz-regrade-request-create",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/regrade-requests/",
        QuizRegradeRequestListView.as_view(),
        name="quiz-regrade-request-list",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/regrade-requests/<int:request_id>/",
        QuizRegradeRequestDetailView.as_view(),
        name="quiz-regrade-request-detail",
    ),
    path(
        "courses/<str:course_id>/quizzes/<int:quiz_id>/regrade-requests/<int:request_id>/resolve/",
        QuizRegradeRequestResolveView.as_view(),
        name="quiz-regrade-request-resolve",
    ),
]
