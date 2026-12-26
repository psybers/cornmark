import type { Assignment } from "../api/client";
import type { PhaseStep } from "../components/PhaseStepper";

export function examWorkflowSteps(
  courseId: string,
  assignment: Assignment,
  isStaff: boolean,
): PhaseStep[] {
  return [
    {
      label: "Outline",
      to: `/courses/${courseId}/exams/${assignment.id}/outline`,
    },
    ...(isStaff
      ? [
          {
            label: "Template",
            to: `/courses/${courseId}/exams/${assignment.id}/exam-template`,
          },
          {
            label: "Batches",
            to: `/courses/${courseId}/exams/${assignment.id}/scan-batches`,
            enabled: assignment.has_template,
            hint: "Upload an exam template",
          },
          {
            label: "Matches",
            to: `/courses/${courseId}/exams/${assignment.id}/verify-matches`,
            enabled: assignment.has_batches,
            hint: "Upload and split a scan batch",
          },
        ]
      : []),
    {
      label: "Grading",
      to: `/courses/${courseId}/assignments/${assignment.id}/grading-matrix`,
      enabled: assignment.has_confirmed_matches,
      hint: "Confirm at least one packet match",
    },
    {
      label: "Review",
      to: `/courses/${courseId}/assignments/${assignment.id}/review`,
      enabled: assignment.has_grades,
      hint: "Save at least one grade",
    },
  ];
}

export function pdfAssignmentWorkflowSteps(
  courseId: string,
  assignmentId: string | number,
  state: {
    hasOutline: boolean;
    hasSubmissions: boolean;
    hasGrades: boolean;
  },
): PhaseStep[] {
  return [
    {
      label: "Outline",
      to: `/courses/${courseId}/assignments/${assignmentId}/outline`,
    },
    {
      label: "Submissions",
      to: `/courses/${courseId}/assignments/${assignmentId}/submissions`,
    },
    {
      label: "Grading",
      to: `/courses/${courseId}/assignments/${assignmentId}/grading-matrix`,
      enabled: state.hasOutline && state.hasSubmissions,
      hint: state.hasOutline ? "Receive a submission" : "Set up the outline",
    },
    {
      label: "Review",
      to: `/courses/${courseId}/assignments/${assignmentId}/review`,
      enabled: state.hasGrades,
      hint: "Save at least one grade",
    },
  ];
}

export function quizWorkflowSteps(
  courseId: string,
  quizId: number,
  state: {
    published: boolean;
    hasSubmissions: boolean;
    hasGrades: boolean;
  },
): PhaseStep[] {
  return [
    { label: "Outline", to: `/courses/${courseId}/quizzes/${quizId}/outline` },
    {
      label: "Submissions",
      to: `/courses/${courseId}/quizzes/${quizId}/submissions`,
      enabled: state.published || state.hasSubmissions,
      hint: "Publish the quiz",
    },
    {
      label: "Grading",
      to: `/courses/${courseId}/quizzes/${quizId}/grading`,
      enabled: state.hasSubmissions,
      hint: state.published ? "Receive a submission" : "Publish the quiz",
    },
    {
      label: "Review",
      to: `/courses/${courseId}/quizzes/${quizId}/review`,
      enabled: state.hasGrades,
      hint: "Save at least one grade",
    },
  ];
}

export function codeProjectWorkflowSteps(
  courseId: string,
  projectId: number,
  state: {
    published: boolean;
    hasSubmissions: boolean;
    hasGrades: boolean;
  },
): PhaseStep[] {
  return [
    { label: "Tests", to: `/courses/${courseId}/code-projects/${projectId}/tests` },
    {
      label: "Submissions",
      to: `/courses/${courseId}/code-projects/${projectId}/submissions`,
      enabled: state.published || state.hasSubmissions,
      hint: "Publish the project",
    },
    {
      label: "Grading",
      to: `/courses/${courseId}/code-projects/${projectId}/grading`,
      enabled: state.hasSubmissions,
      hint: state.published ? "Receive a submission" : "Publish the project",
    },
    {
      label: "Review",
      to: `/courses/${courseId}/code-projects/${projectId}/review`,
      enabled: state.hasGrades,
      hint: "Save at least one grade",
    },
  ];
}
