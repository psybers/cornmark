import { Navigate, Route, Routes, useParams } from "react-router";

import { CodeProjectAttemptPage } from "./pages/CodeProjectAttemptPage";
import { CodeProjectGradingPage } from "./pages/CodeProjectGradingPage";
import { CodeProjectReviewPage } from "./pages/CodeProjectReviewPage";
import { ProjectManualGradePage } from "./pages/ProjectManualGradePage";
import { CodeProjectPage } from "./pages/CodeProjectPage";
import { CodeProjectSubmissionsPage } from "./pages/CodeProjectSubmissionsPage";
import { CodeProjectTestsPage } from "./pages/CodeProjectTestsPage";
import { CodeProjectsPage } from "./pages/CodeProjectsPage";
import { ExtensionsPage } from "./pages/ExtensionsPage";
import { LearnerCodeProjectPage } from "./pages/LearnerCodeProjectPage";
import { LearnerCourseworkRedirect } from "./pages/LearnerCourseworkRedirect";
import { LearnerExamPage } from "./pages/LearnerExamPage";
import { LearnerPdfAssignmentPage } from "./pages/LearnerPdfAssignmentPage";
import { LearnerQuizPage } from "./pages/LearnerQuizPage";
import { LearnerSettingsPage } from "./pages/LearnerSettingsPage";
import { AnswerGroupsPage } from "./pages/AnswerGroupsPage";
import { AssignmentSetupPage } from "./pages/AssignmentSetupPage";
import { ExamTemplatePage } from "./pages/ExamTemplatePage";
import { GradingMatrixPage } from "./pages/GradingMatrixPage";
import { ReviewPage } from "./pages/ReviewPage";
import { GradingPage } from "./pages/GradingPage";
import { HelpArticlePage } from "./pages/HelpArticlePage";
import { HelpPage } from "./pages/HelpPage";
import { OutlinePage } from "./pages/OutlinePage";
import { PdfAssignmentOutlinePage } from "./pages/PdfAssignmentOutlinePage";
import { PdfAssignmentPage } from "./pages/PdfAssignmentPage";
import { PdfAssignmentSubmissionPage } from "./pages/PdfAssignmentSubmissionPage";
import { PdfAssignmentSubmissionsPage } from "./pages/PdfAssignmentSubmissionsPage";
import { PdfTemplatePage } from "./pages/PdfTemplatePage";
import { PdfAssignmentsPage } from "./pages/PdfAssignmentsPage";
import { QuizPage } from "./pages/QuizPage";
import { QuizPreviewPage } from "./pages/QuizPreviewPage";
import { QuizGradingPage } from "./pages/QuizGradingPage";
import { QuizQuestionGradePage } from "./pages/QuizQuestionGradePage";
import { QuizReviewPage } from "./pages/QuizReviewPage";
import { QuizRubricPage } from "./pages/QuizRubricPage";
import { QuizSubmissionsPage } from "./pages/QuizSubmissionsPage";
import { QuizzesPage } from "./pages/QuizzesPage";
import { ScanBatchesPage } from "./pages/ScanBatchesPage";
import { VerifyMatchesPage } from "./pages/VerifyMatchesPage";

import { AppShell } from "./components/AppShell";
import { CourseDetailPage } from "./pages/CourseDetailPage";
import { CourseOverviewPage } from "./pages/CourseOverviewPage";
import { CourseSettingsPage } from "./pages/CourseSettingsPage";
import { RosterPage } from "./pages/RosterPage";
import { HomePage } from "./pages/HomePage";
import { JoinCoursePage } from "./pages/JoinCoursePage";
import { LtiDeepLinkPage } from "./pages/LtiDeepLinkPage";
import { ForgotPasswordPage } from "./pages/ForgotPasswordPage";
import { LoginPage } from "./pages/LoginPage";
import { RegisterPage } from "./pages/RegisterPage";
import { ResetPasswordPage } from "./pages/ResetPasswordPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { SettingsPage } from "./pages/SettingsPage";

function LegacyQuizRubricRedirect() {
  const { courseId, quizId } = useParams<{ courseId: string; quizId: string }>();
  return (
    <Navigate
      to={`/courses/${courseId}/quizzes/${quizId}/outline`}
      replace
    />
  );
}

export const appRoutes = (
  <Route element={<AppShell />}>
    <Route index element={<HomePage />} />
    <Route path="courses/:courseId" element={<CourseOverviewPage />} />
    <Route path="courses/:courseId/exams" element={<CourseDetailPage />} />
    <Route path="courses/:courseId/pdf-assignments" element={<PdfAssignmentsPage />} />
    <Route path="courses/:courseId/quizzes" element={<QuizzesPage />} />
    <Route path="courses/:courseId/quizzes/:quizId" element={<QuizPage />} />
    <Route
      path="courses/:courseId/quizzes/:quizId/preview"
      element={<QuizPreviewPage />}
    />
    <Route
      path="courses/:courseId/quizzes/:quizId/outline"
      element={<QuizRubricPage />}
    />
    <Route
      path="courses/:courseId/quizzes/:quizId/rubric"
      element={<LegacyQuizRubricRedirect />}
    />
    <Route
      path="courses/:courseId/quizzes/:quizId/submissions"
      element={<QuizSubmissionsPage />}
    />
    <Route
      path="courses/:courseId/quizzes/:quizId/grading"
      element={<QuizGradingPage />}
    />
    <Route
      path="courses/:courseId/quizzes/:quizId/grading/:questionId"
      element={<QuizQuestionGradePage />}
    />
    <Route
      path="courses/:courseId/quizzes/:quizId/review"
      element={<QuizReviewPage />}
    />
    <Route
      path="courses/:courseId/pdf-assignments/:pdfId"
      element={<PdfAssignmentPage />}
    />
    <Route
      path="courses/:courseId/pdf-assignments/:pdfId/template"
      element={<PdfTemplatePage />}
    />
    <Route
      path="courses/:courseId/pdf-assignments/:pdfId/outline"
      element={<PdfAssignmentOutlinePage />}
    />
    <Route
      path="courses/:courseId/pdf-assignments/:pdfId/submissions"
      element={<PdfAssignmentSubmissionsPage />}
    />
    <Route
      path="courses/:courseId/pdf-assignments/:pdfId/submissions/:submissionId"
      element={<PdfAssignmentSubmissionPage />}
    />
    <Route path="courses/:courseId/roster" element={<RosterPage />} />
    <Route path="courses/:courseId/settings" element={<CourseSettingsPage />} />
    <Route path="courses/:courseId/code-projects" element={<CodeProjectsPage />} />
    <Route path="courses/:courseId/extensions" element={<ExtensionsPage />} />
    <Route
      path="courses/:courseId/code-projects/:projectId"
      element={<CodeProjectPage />}
    />
    <Route
      path="courses/:courseId/code-projects/:projectId/tests"
      element={<CodeProjectTestsPage />}
    />
    <Route
      path="courses/:courseId/code-projects/:projectId/grading"
      element={<CodeProjectGradingPage />}
    />
    <Route
      path="courses/:courseId/code-projects/:projectId/grading/criteria/:criterionKey/attempts/:attemptId"
      element={<ProjectManualGradePage />}
    />
    <Route
      path="courses/:courseId/code-projects/:projectId/review"
      element={<CodeProjectReviewPage />}
    />
    <Route
      path="courses/:courseId/code-projects/:projectId/submissions"
      element={<CodeProjectSubmissionsPage />}
    />
    <Route
      path="courses/:courseId/code-projects/:projectId/submissions/:attemptId"
      element={<CodeProjectAttemptPage />}
    />
    <Route
      path="learner/courses/:courseId/code-projects"
      element={<LearnerCourseworkRedirect />}
    />
    <Route
      path="learner/courses/:courseId/code-projects/:projectId"
      element={<LearnerCodeProjectPage />}
    />
    <Route
      path="learner/courses/:courseId/pdf-assignments/:pdfId"
      element={<LearnerPdfAssignmentPage />}
    />
    <Route
      path="learner/courses/:courseId/exams/:assignmentId"
      element={<LearnerExamPage />}
    />
    <Route
      path="learner/courses/:courseId/quizzes/:quizId"
      element={<LearnerQuizPage />}
    />
    <Route path="learner/settings" element={<LearnerSettingsPage />} />
    <Route
      path="courses/:courseId/assignments/:assignmentId/setup"
      element={<AssignmentSetupPage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/settings"
      element={<AssignmentSetupPage variant="settings" />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/exam-template"
      element={<ExamTemplatePage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/outline"
      element={<OutlinePage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/scan-batches"
      element={<ScanBatchesPage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/verify-matches"
      element={<VerifyMatchesPage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/grading-matrix"
      element={<GradingMatrixPage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/answer-groups"
      element={<AnswerGroupsPage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/review"
      element={<ReviewPage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/grading/:versionId"
      element={<GradingPage />}
    />
    <Route path="settings" element={<SettingsPage />} />
    <Route path="help" element={<HelpPage />} />
    <Route path="help/:slug" element={<HelpArticlePage />} />
    <Route path="login" element={<LoginPage />} />
    <Route path="forgot-password" element={<ForgotPasswordPage />} />
    <Route path="reset-password/:uid/:token" element={<ResetPasswordPage />} />
    <Route path="register" element={<RegisterPage />} />
    <Route path="join" element={<JoinCoursePage />} />
    <Route path="join/:token" element={<JoinCoursePage />} />
    <Route path="lti/deep-link" element={<LtiDeepLinkPage />} />
    <Route path="*" element={<NotFoundPage />} />
  </Route>
);

export default function App() {
  return <Routes>{appRoutes}</Routes>;
}
