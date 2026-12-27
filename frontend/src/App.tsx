import { useEffect, useState } from "react";
import { Navigate, Outlet, Route, Routes, useParams } from "react-router";

import { ApiError, getAssignment, getPdfAssignmentByAssignmentId } from "./api/client";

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
import { ErrorState, LoadingState } from "./components/states";
import { usePageTitle } from "./lib/usePageTitle";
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
import {
  ObserverCoursePickerPage,
  ObserverCourseworkPage,
  ObserverHomePage,
  ObserverStudentLayout,
} from "./pages/ObserverPages";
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

function routeErrorDetail(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : fallback;
}

function decimalRouteId(value: string | undefined): number {
  return value && /^\d+$/.test(value) ? Number(value) : NaN;
}

function RouteErrorState({
  title,
  detail,
  onRetry,
}: {
  title: string;
  detail: string;
  onRetry?: () => void;
}) {
  usePageTitle(title);
  return <ErrorState detail={detail} onRetry={onRetry} />;
}

/** Validate the assignment object shared by canonical exam workflow routes
 * before rendering any workflow chrome. Exams do not have a separate profile
 * row during initial setup, but their routes are always scoped to a real
 * course assignment id. */
function ExamAssignmentRoute() {
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = decimalRouteId(assignmentId);
  const invalidParams = !courseId || !Number.isSafeInteger(aid) || aid < 1;
  const key = `${courseId ?? ""}:${assignmentId ?? ""}`;
  const [result, setResult] = useState<
    { key: string; error: string | null } | null
  >(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    if (invalidParams) return;
    void getAssignment(courseId, aid)
      .then((assignment) => {
        if (cancelled) return;
        if (
          assignment.has_pdf_assignment ||
          assignment.has_quiz ||
          assignment.has_code_project
        ) {
          setResult({
            key,
            error: "This coursework is configured for another workflow.",
          });
        } else {
          setResult({ key, error: null });
        }
      })
      .catch((e) => {
        if (!cancelled) {
          setResult({ key, error: routeErrorDetail(e, "Failed to load exam.") });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, aid, key, invalidParams, reloadKey]);

  if (invalidParams) {
    return <RouteErrorState title="Exam workflow error" detail="Exam not found." />;
  }
  if (!result || result.key !== key) {
    return <LoadingState label="Loading exam…" />;
  }
  if (result.error) {
    return (
      <RouteErrorState
        title="Exam workflow error"
        detail={result.error}
        onRetry={() => {
          setResult(null);
          setReloadKey((n) => n + 1);
        }}
      />
    );
  }
  return <Outlet />;
}

function PdfAssignmentWorkflowRoute({ children }: { children: React.ReactNode }) {
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = decimalRouteId(assignmentId);
  const invalidParams = !courseId || !Number.isSafeInteger(aid) || aid < 1;
  const key = `${courseId ?? ""}:${assignmentId ?? ""}`;
  const [result, setResult] = useState<
    { key: string; error: string | null } | null
  >(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    if (invalidParams) return;
    void getPdfAssignmentByAssignmentId(courseId, aid)
      .then(() => {
        if (!cancelled) setResult({ key, error: null });
      })
      .catch((e) => {
        if (!cancelled) {
          setResult({
            key,
            error: routeErrorDetail(e, "Failed to load assignment."),
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, aid, key, invalidParams, reloadKey]);

  if (invalidParams) {
    return <RouteErrorState title="Assignment workflow error" detail="Assignment not found." />;
  }
  if (!result || result.key !== key) {
    return <LoadingState label="Loading assignment…" />;
  }
  if (result.error) {
    return (
      <RouteErrorState
        title="Assignment workflow error"
        detail={result.error}
        onRetry={() => {
          setResult(null);
          setReloadKey((n) => n + 1);
        }}
      />
    );
  }
  return <>{children}</>;
}

export const appRoutes = (
  <Route element={<AppShell />}>
    <Route index element={<HomePage />} />
    <Route path="courses/:courseId" element={<CourseOverviewPage />} />
    <Route path="courses/:courseId/exams" element={<CourseDetailPage />} />
    <Route path="courses/:courseId/assignments" element={<PdfAssignmentsPage />} />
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
      path="courses/:courseId/assignments/:assignmentId"
      element={<PdfAssignmentPage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/template"
      element={<PdfTemplatePage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/outline"
      element={<PdfAssignmentOutlinePage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/submissions"
      element={<PdfAssignmentSubmissionsPage />}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/submissions/:submissionId"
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
    <Route path="observer" element={<ObserverHomePage />} />
    <Route path="observer/courses/:courseId" element={<ObserverCoursePickerPage />} />
    <Route
      path="observer/courses/:courseId/students/:enrollmentId"
      element={<ObserverStudentLayout />}
    >
      <Route index element={<ObserverCourseworkPage />} />
      <Route path="code-projects/:projectId" element={<LearnerCodeProjectPage />} />
      <Route path="assignments/:pdfId" element={<LearnerPdfAssignmentPage />} />
      <Route path="exams/:assignmentId" element={<LearnerExamPage />} />
      <Route path="quizzes/:quizId" element={<LearnerQuizPage />} />
    </Route>
    <Route
      path="learner/courses/:courseId/code-projects"
      element={<LearnerCourseworkRedirect />}
    />
    <Route
      path="learner/courses/:courseId/code-projects/:projectId"
      element={<LearnerCodeProjectPage />}
    />
    <Route
      path="learner/courses/:courseId/assignments/:pdfId"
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
      path="courses/:courseId/coursework/:assignmentId/setup"
      element={<AssignmentSetupPage />}
    />
    <Route
      path="courses/:courseId/exams/:assignmentId"
      element={<ExamAssignmentRoute />}
    >
      <Route
        path="settings"
        element={<AssignmentSetupPage variant="settings" />}
      />
      <Route path="exam-template" element={<ExamTemplatePage />} />
      <Route path="outline" element={<OutlinePage />} />
      <Route index element={<NotFoundPage />} />
      <Route path="scan-batches" element={<ScanBatchesPage />} />
      <Route path="verify-matches" element={<VerifyMatchesPage />} />
      <Route path="answer-groups" element={<AnswerGroupsPage />} />
      <Route path="grading-matrix" element={<GradingMatrixPage />} />
      <Route path="review" element={<ReviewPage />} />
      <Route path="grading/:versionId" element={<GradingPage />} />
    </Route>
    <Route
      path="courses/:courseId/assignments/:assignmentId/answer-groups"
      element={<PdfAssignmentWorkflowRoute><AnswerGroupsPage /></PdfAssignmentWorkflowRoute>}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/grading-matrix"
      element={<PdfAssignmentWorkflowRoute><GradingMatrixPage /></PdfAssignmentWorkflowRoute>}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/review"
      element={<PdfAssignmentWorkflowRoute><ReviewPage /></PdfAssignmentWorkflowRoute>}
    />
    <Route
      path="courses/:courseId/assignments/:assignmentId/grading/:versionId"
      element={<PdfAssignmentWorkflowRoute><GradingPage /></PdfAssignmentWorkflowRoute>}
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
