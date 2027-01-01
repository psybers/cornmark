import { describe, expect, it } from "vitest";

import type { Assignment } from "../api/client";
import type { PhaseStep } from "../components/PhaseStepper";
import {
  codeProjectWorkflowSteps,
  examWorkflowSteps,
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
      gradingComplete: false,
    });

    expect(phase(steps, "Outline").done).toBe(false);
    expect(phase(steps, "Submissions").done).toBeUndefined();
  });

  it("marks submissions current after setup until learner work exists", () => {
    const steps = pdfAssignmentWorkflowSteps("1", 5, {
      hasOutline: true,
      hasSubmissions: false,
      hasGrades: false,
      gradingComplete: false,
    });

    expect(phase(steps, "Submissions").done).toBe(false);
    expect(phase(steps, "Grading").done).toBe(false);
  });

  it("marks submissions completed once learner work exists", () => {
    const steps = pdfAssignmentWorkflowSteps("1", 5, {
      hasOutline: true,
      hasSubmissions: true,
      hasGrades: false,
      gradingComplete: false,
    });

    expect(phase(steps, "Submissions").done).toBe(true);
    expect(phase(steps, "Grading").done).toBe(false);
  });

  it("keeps grading current and review only available while grading is partial", () => {
    const steps = pdfAssignmentWorkflowSteps("1", 5, {
      hasOutline: true,
      hasSubmissions: true,
      hasGrades: true,
      gradingComplete: false,
    });

    expect(phase(steps, "Grading").done).toBe(false);
    expect(phase(steps, "Review").enabled).toBe(true);
    expect(phase(steps, "Review").done).toBe(false);
    expect(phase(steps, "Review").current).toBe(false);
  });

  it("completes grading and makes review current when grading is finished", () => {
    const steps = pdfAssignmentWorkflowSteps("1", 5, {
      hasOutline: true,
      hasSubmissions: true,
      hasGrades: true,
      gradingComplete: true,
    });

    expect(phase(steps, "Grading").done).toBe(true);
    expect(phase(steps, "Review").current).toBe(true);
  });
});

describe("examWorkflowSteps grading completion", () => {
  function examAssignment(gradingComplete: boolean): Assignment {
    return {
      id: "5",
      has_template: true,
      has_batches: true,
      has_confirmed_matches: true,
      has_outline: true,
      has_grades: true,
      grading_complete: gradingComplete,
    } as unknown as Assignment;
  }

  it("keeps review available rather than current during partial grading", () => {
    const steps = examWorkflowSteps("1", examAssignment(false), true);

    expect(phase(steps, "Grading").done).toBe(false);
    expect(phase(steps, "Review").enabled).toBe(true);
    expect(phase(steps, "Review").current).toBe(false);
  });

  it("moves the current marker to review after grading finishes", () => {
    const steps = examWorkflowSteps("1", examAssignment(true), true);

    expect(phase(steps, "Grading").done).toBe(true);
    expect(phase(steps, "Review").current).toBe(true);
  });
});

describe("quiz and code-project submission phases", () => {
  it("are current after publication until learner work exists", () => {
    const state = {
      published: true,
      hasSubmissions: false,
      hasGrades: false,
      gradingComplete: false,
    };

    expect(phase(quizWorkflowSteps("1", 7, state), "Submissions").done).toBe(false);
    expect(phase(codeProjectWorkflowSteps("1", 4, state), "Submissions").done).toBe(false);
  });

  it("are completed once learner work exists and grading is finished", () => {
    const state = {
      published: true,
      hasSubmissions: true,
      hasGrades: true,
      gradingComplete: true,
    };

    for (const steps of [
      quizWorkflowSteps("1", 7, state),
      codeProjectWorkflowSteps("1", 4, state),
    ]) {
      expect(phase(steps, "Submissions").done).toBe(true);
      expect(phase(steps, "Grading").done).toBe(true);
      expect(phase(steps, "Review").done).toBe(false);
      expect(phase(steps, "Review").current).toBe(true);
    }
  });

  it("keep review available rather than current while grading is partial", () => {
    const state = {
      published: true,
      hasSubmissions: true,
      hasGrades: true,
      gradingComplete: false,
    };

    for (const steps of [
      quizWorkflowSteps("1", 7, state),
      codeProjectWorkflowSteps("1", 4, state),
    ]) {
      expect(phase(steps, "Grading").done).toBe(false);
      expect(phase(steps, "Review").enabled).toBe(true);
      expect(phase(steps, "Review").current).toBe(false);
    }
  });
});
