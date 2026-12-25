import type {
  LearnerPdfAssignment,
  LearnerProject,
  LearnerQuizSummary,
} from "../api/client";
import {
  pdfSubmissionAvailability,
  projectSubmissionAvailability,
  quizSubmissionAvailability,
} from "./submissionAvailability";

/**
 * State-specific learner coursework actions. The labels name the learner's
 * next task rather than the generic destination, and the availability model
 * is the same one used by the detail pages so list state and page behavior
 * do not disagree.
 */
export function projectCourseworkAction(
  project: LearnerProject,
  now: number,
): string | null {
  const availability = projectSubmissionAvailability(project, now);
  if (project.released) return "View grade";
  if (availability.state === "upcoming") return "View details";
  if (availability.canSubmit) {
    return project.attempts_used > 0 ? "Resubmit project" : "Submit project";
  }
  if (project.attempts_used > 0) return "Review submission";
  return null;
}

export function pdfCourseworkAction(
  pdf: LearnerPdfAssignment,
  now: number,
): string | null {
  const availability = pdfSubmissionAvailability(pdf, now);
  if (pdf.grade_released) return pdf.submission ? "View grade" : null;
  if (availability.state === "upcoming") return "View details";
  if (pdf.submission) {
    return availability.canSubmit ? "Resubmit assignment" : "Review submission";
  }
  return availability.canSubmit ? "Submit assignment" : null;
}

export function quizCourseworkAction(
  quiz: LearnerQuizSummary,
  now: number,
): string | null {
  const availability = quizSubmissionAvailability(quiz, now);
  if (quiz.attempt_state === "submitted") {
    return quiz.released ? "View grade" : "Review submission";
  }
  if (quiz.attempt_state === "in_progress") {
    // A timed attempt may remain writable past the nominal quiz deadline
    // through extra time; the detail page owns that exact writable state.
    return quiz.grade_released ? "Review quiz" : "Continue quiz";
  }
  if (availability.state === "upcoming") return "View details";
  return availability.canSubmit ? "Start quiz" : null;
}
