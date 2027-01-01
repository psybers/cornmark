/** Page-level contextual help targets. `hash` must match a heading in every
 * role variant of the article; `topic` is the accessible/help-text label. */
export type ContextualHelpTarget = {
  slug: string;
  hash?: string;
  topic?: string;
};

export const STAFF_HELP = {
  courseDetails: {
    slug: "course-settings",
    hash: "course-details",
    topic: "course details",
  },
  coursePermissions: {
    slug: "course-settings",
    hash: "permissions",
    topic: "course permission policies",
  },
  courseGradingSettings: {
    slug: "course-settings",
    hash: "grading-settings",
    topic: "grading settings",
  },
  courseRubricDefaults: {
    slug: "course-settings",
    hash: "rubric-defaults",
    topic: "rubric defaults",
  },
  studentJoinInvite: {
    slug: "courses-and-roles",
    hash: "joining-a-course-students",
    topic: "student join invites",
  },

  assessmentSetup: {
    slug: "welcome",
    hash: "what-it-does",
    topic: "choosing an assessment type",
  },
  examSettings: {
    slug: "exam-grading-workflow",
    hash: "settings",
    topic: "exam settings",
  },
  examTemplate: {
    slug: "exam-template-outline",
    hash: "exam-templates",
    topic: "exam templates",
  },
  examOutline: {
    slug: "exam-template-outline",
    hash: "outlines",
    topic: "exam outlines",
  },
  scanBatches: {
    slug: "scan-batches-matching",
    hash: "uploading-scans",
    topic: "uploading scan batches",
  },
  verifyMatches: {
    slug: "scan-batches-matching",
    hash: "verifying-matches",
    topic: "verifying packet matches",
  },
  gradingMatrix: {
    slug: "grading-review-export",
    hash: "grading-matrix-and-workspace",
    topic: "the grading matrix and workspace",
  },
  gradingWorkspace: {
    slug: "grading-review-export",
    hash: "grading-matrix-and-workspace",
    topic: "the grading workspace",
  },
  answerGroups: {
    slug: "grading-review-export",
    hash: "answer-groups",
    topic: "answer groups",
  },
  reviewExport: {
    slug: "grading-review-export",
    hash: "review-learner-release-and-export",
    topic: "review, release, and export",
  },

  pdfSettings: {
    slug: "pdf-assignments-staff",
    hash: "creating-and-configuring",
    topic: "creating and configuring assignments",
  },
  pdfTemplate: {
    slug: "pdf-template-outline",
    hash: "fixed-length-templates",
    topic: "fixed-length assignment templates",
  },
  pdfOutline: {
    slug: "pdf-template-outline",
    hash: "outline-and-rubric",
    topic: "assignment outlines and rubrics",
  },
  pdfSubmissions: {
    slug: "pdf-submissions",
    topic: "assignment submissions and groups",
  },
  pdfPageSelections: {
    slug: "pdf-submissions",
    hash: "question-page-selections",
    topic: "question page selections",
  },

  quizSettings: {
    slug: "quizzes-staff",
    hash: "creating-and-settings",
    topic: "creating and configuring quizzes",
  },
  quizOutline: {
    slug: "quiz-questions",
    topic: "authoring quiz questions",
  },
  quizPreview: {
    slug: "quiz-submissions",
    hash: "the-learner-attempt",
    topic: "the learner quiz experience",
  },
  quizSubmissions: {
    slug: "quiz-submissions",
    hash: "submissions",
    topic: "quiz submissions and extra time",
  },
  quizGrading: {
    slug: "quiz-grading",
    topic: "grading quizzes",
  },
  quizQuestionGrading: {
    slug: "quiz-grading",
    hash: "answer-groups",
    topic: "grading quiz answer groups",
  },
  quizReview: {
    slug: "quiz-grading",
    hash: "review-release-and-export",
    topic: "quiz review, release, and export",
  },

  projectSettings: {
    slug: "code-projects-staff",
    hash: "creating-and-settings",
    topic: "creating and configuring code projects",
  },
  projectTests: {
    slug: "code-project-tests",
    topic: "project tests and manual criteria",
  },
  projectSubmissions: {
    slug: "code-project-submissions",
    topic: "project submissions and groups",
  },
  projectAttempt: {
    slug: "code-project-submissions",
    hash: "inspecting-an-attempt",
    topic: "inspecting project attempts",
  },
  projectGrading: {
    slug: "code-project-grading",
    topic: "grading code projects",
  },
  projectManualGrading: {
    slug: "code-project-grading",
    hash: "manual-grading-and-annotations",
    topic: "manual criterion grading",
  },
  projectReview: {
    slug: "code-project-grading",
    hash: "review-release-and-export",
    topic: "project review, release, and export",
  },
} as const satisfies Record<string, ContextualHelpTarget>;
