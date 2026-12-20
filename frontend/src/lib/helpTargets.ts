/** Page-level contextual help targets. `hash` must match a heading in every
 * role variant of the article; `topic` is the accessible/help-text label. */
export type ContextualHelpTarget = {
  slug: string;
  hash?: string;
  topic?: string;
};

export const STAFF_HELP = {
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
    slug: "pdf-assignments-staff",
    hash: "fixed-length-assignments",
    topic: "fixed-length assignment templates",
  },
  pdfOutline: {
    slug: "pdf-assignments-staff",
    hash: "outline-and-rubric",
    topic: "assignment outlines and rubrics",
  },
  pdfSubmissions: {
    slug: "pdf-assignments-staff",
    hash: "submissions",
    topic: "assignment submissions and groups",
  },
  pdfPageSelections: {
    slug: "pdf-assignments-staff",
    hash: "question-page-selections",
    topic: "question page selections",
  },

  quizSettings: {
    slug: "quizzes-staff",
    hash: "creating-and-settings",
    topic: "creating and configuring quizzes",
  },
  quizOutline: {
    slug: "quizzes-staff",
    hash: "questions-the-outline-page",
    topic: "authoring quiz questions",
  },
  quizPreview: {
    slug: "quizzes-staff",
    hash: "taking-the-quiz-what-learners-do",
    topic: "the learner quiz experience",
  },
  quizSubmissions: {
    slug: "quizzes-staff",
    hash: "submissions",
    topic: "quiz submissions and extra time",
  },
  quizGrading: {
    slug: "quizzes-staff",
    hash: "grading",
    topic: "grading quizzes",
  },
  quizQuestionGrading: {
    slug: "quizzes-staff",
    hash: "grading",
    topic: "grading quiz answer groups",
  },
  quizReview: {
    slug: "quizzes-staff",
    hash: "review-release-and-export",
    topic: "quiz review, release, and export",
  },

  projectSettings: {
    slug: "code-projects-staff",
    hash: "projects",
    topic: "creating and configuring code projects",
  },
  projectTests: {
    slug: "code-projects-staff",
    hash: "tests-and-criteria",
    topic: "project tests and manual criteria",
  },
  projectSubmissions: {
    slug: "code-projects-staff",
    hash: "submissions",
    topic: "project submissions and groups",
  },
  projectAttempt: {
    slug: "code-projects-staff",
    hash: "submissions",
    topic: "inspecting project attempts",
  },
  projectGrading: {
    slug: "code-projects-staff",
    hash: "grading",
    topic: "grading code projects",
  },
  projectManualGrading: {
    slug: "code-projects-staff",
    hash: "grading",
    topic: "manual criterion grading",
  },
  projectReview: {
    slug: "code-projects-staff",
    hash: "review-release-and-export",
    topic: "project review, release, and export",
  },
} as const satisfies Record<string, ContextualHelpTarget>;
