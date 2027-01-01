import type { Assignment } from "../api/client";
import type { PhaseStep } from "../components/PhaseStepper";
import { submissionCollectionDone } from "./workflowStates";

export function examWorkflowSteps(
  courseId: string,
  assignment: Assignment,
  isStaff: boolean,
): PhaseStep[] {
  return [
    {
      label: "Outline",
      to: `/courses/${courseId}/exams/${assignment.id}/outline`,
      done: assignment.has_outline === true,
    },
    ...(isStaff
      ? [
          {
            label: "Template",
            to: `/courses/${courseId}/exams/${assignment.id}/exam-template`,
            done: assignment.has_template === true,
          },
          {
            label: "Batches",
            to: `/courses/${courseId}/exams/${assignment.id}/scan-batches`,
            enabled: assignment.has_template,
            done: assignment.has_batches === true,
            hint: "Upload an exam template",
          },
          {
            label: "Matches",
            to: `/courses/${courseId}/exams/${assignment.id}/verify-matches`,
            enabled: assignment.has_batches,
            done: assignment.has_confirmed_matches === true,
            hint: "Upload and split a scan batch",
          },
        ]
      : []),
    {
      label: "Grading",
      to: `/courses/${courseId}/exams/${assignment.id}/grading-matrix`,
      enabled: assignment.has_confirmed_matches,
      done: assignment.grading_complete === true,
      hint: "Confirm at least one packet match",
    },
    {
      label: "Review",
      to: `/courses/${courseId}/exams/${assignment.id}/review`,
      enabled: assignment.has_grades,
      done: false,
      current: assignment.grading_complete === true,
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
    gradingComplete: boolean;
  },
): PhaseStep[] {
  return [
    {
      label: "Outline",
      to: `/courses/${courseId}/assignments/${assignmentId}/outline`,
      done: state.hasOutline,
    },
    {
      label: "Submissions",
      to: `/courses/${courseId}/assignments/${assignmentId}/submissions`,
      done: submissionCollectionDone(state.hasSubmissions, state.hasOutline),
    },
    {
      label: "Grading",
      to: `/courses/${courseId}/assignments/${assignmentId}/grading-matrix`,
      enabled: state.hasOutline && state.hasSubmissions,
      done: state.gradingComplete,
      hint: state.hasOutline ? "Receive a submission" : "Set up the outline",
    },
    {
      label: "Review",
      to: `/courses/${courseId}/assignments/${assignmentId}/review`,
      enabled: state.hasGrades,
      done: false,
      current: state.gradingComplete,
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
    gradingComplete: boolean;
  },
): PhaseStep[] {
  return [
    {
      label: "Outline",
      to: `/courses/${courseId}/quizzes/${quizId}/outline`,
      done: state.published,
    },
    {
      label: "Submissions",
      to: `/courses/${courseId}/quizzes/${quizId}/submissions`,
      enabled: state.published || state.hasSubmissions,
      done: submissionCollectionDone(state.hasSubmissions, state.published),
      hint: "Publish the quiz",
    },
    {
      label: "Grading",
      to: `/courses/${courseId}/quizzes/${quizId}/grading`,
      enabled: state.hasSubmissions,
      done: state.gradingComplete,
      hint: state.published ? "Receive a submission" : "Publish the quiz",
    },
    {
      label: "Review",
      to: `/courses/${courseId}/quizzes/${quizId}/review`,
      enabled: state.hasGrades,
      done: false,
      current: state.gradingComplete,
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
    gradingComplete: boolean;
  },
): PhaseStep[] {
  return [
    {
      label: "Tests",
      to: `/courses/${courseId}/code-projects/${projectId}/tests`,
      done: state.published,
    },
    {
      label: "Submissions",
      to: `/courses/${courseId}/code-projects/${projectId}/submissions`,
      enabled: state.published || state.hasSubmissions,
      done: submissionCollectionDone(state.hasSubmissions, state.published),
      hint: "Publish the project",
    },
    {
      label: "Grading",
      to: `/courses/${courseId}/code-projects/${projectId}/grading`,
      enabled: state.hasSubmissions,
      done: state.gradingComplete,
      hint: state.published ? "Receive a submission" : "Publish the project",
    },
    {
      label: "Review",
      to: `/courses/${courseId}/code-projects/${projectId}/review`,
      enabled: state.hasGrades,
      done: false,
      current: state.gradingComplete,
      hint: "Save at least one grade",
    },
  ];
}
