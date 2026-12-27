import { describe, expect, it } from "vitest";

import type { PhaseStep } from "../components/PhaseStepper";
import {
  codeProjectWorkflowSteps,
  pdfAssignmentWorkflowSteps,
  quizWorkflowSteps,
} from "./assessmentWorkflows";

function phase(steps: PhaseStep[], label: string): PhaseStep {
  const step = steps.find((candidate) => candidate.label === label);
  if (!step) throw new Error(`Missing workflow step ${label}`);
  return step;
}

describe("pdfAssignmentWorkflowSteps", () => {
  it("keeps submissions plain until outline setup completes", () => {
    const steps = pdfAssignmentWorkflowSteps("1", 5, {
      hasOutline: false,
      hasSubmissions: false,
      hasGrades: false,
    });

    expect(phase(steps, "Outline").done).toBe(false);
    expect(phase(steps, "Submissions").done).toBeUndefined();
  });

  it("marks submissions current after setup until learner work exists", () => {
    const steps = pdfAssignmentWorkflowSteps("1", 5, {
      hasOutline: true,
      hasSubmissions: false,
      hasGrades: false,
    });

    expect(phase(steps, "Submissions").done).toBe(false);
    expect(phase(steps, "Grading").done).toBe(false);
  });

  it("marks submissions completed once learner work exists", () => {
    const steps = pdfAssignmentWorkflowSteps("1", 5, {
      hasOutline: true,
      hasSubmissions: true,
      hasGrades: false,
    });

    expect(phase(steps, "Submissions").done).toBe(true);
    expect(phase(steps, "Grading").done).toBe(false);
  });
});

describe("quiz and code-project submission phases", () => {
  it("are current after publication until learner work exists", () => {
    const state = { published: true, hasSubmissions: false, hasGrades: false };

    expect(phase(quizWorkflowSteps("1", 7, state), "Submissions").done).toBe(false);
    expect(phase(codeProjectWorkflowSteps("1", 4, state), "Submissions").done).toBe(false);
  });

  it("are completed once learner work exists", () => {
    const state = { published: true, hasSubmissions: true, hasGrades: true };

    for (const steps of [
      quizWorkflowSteps("1", 7, state),
      codeProjectWorkflowSteps("1", 4, state),
    ]) {
      expect(phase(steps, "Submissions").done).toBe(true);
      expect(phase(steps, "Grading").done).toBe(true);
      expect(phase(steps, "Review").done).toBe(false);
    }
  });
});
