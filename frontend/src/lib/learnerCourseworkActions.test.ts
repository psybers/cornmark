import { describe, expect, it } from "vitest";

import type {
  LearnerPdfAssignment,
  LearnerProject,
  LearnerQuizSummary,
} from "../api/client";
import {
  pdfCourseworkAction,
  projectCourseworkAction,
  quizCourseworkAction,
} from "./learnerCourseworkActions";

const NOW = Date.parse("2026-01-15T12:00:00Z");

function project(overrides: Partial<LearnerProject>): LearnerProject {
  return {
    id: 1,
    assignment_name: "Project",
    state: "published",
    language: "python",
    open_at: null,
    due_at: "2099-01-01T00:00:00Z",
    allow_late_submissions: false,
    late_acceptance_deadline: null,
    attempt_limit: 3,
    cooldown: null,
    group_submissions: false,
    group_max_size: null,
    allow_student_dependencies: false,
    description: "",
    attempts_used: 0,
    attempts_remaining: 3,
    has_extension: false,
    cooldown_until: null,
    published: true,
    released: false,
    grade_released: false,
    time_zone: null,
    ...overrides,
  };
}

function pdf(overrides: Partial<LearnerPdfAssignment>): LearnerPdfAssignment {
  return {
    id: 2,
    assignment_id: 3,
    name: "Assignment",
    points_possible: "10.00",
    description: "",
    effective_open_at: null,
    effective_due_at: "2099-01-01T00:00:00Z",
    allow_late_submissions: false,
    late_acceptance_deadline: null,
    group_submissions: false,
    group_max_size: null,
    time_zone: null,
    grade_released: false,
    submission_format: "free",
    template_available: false,
    submission: null,
    can_upload: true,
    ...overrides,
  };
}

function quiz(overrides: Partial<LearnerQuizSummary>): LearnerQuizSummary {
  return {
    id: 4,
    title: "Quiz",
    description: "",
    state: "published",
    points_possible: "10.00",
    opens_at: null,
    due_at: "2099-01-01T00:00:00Z",
    allow_late_submissions: false,
    late_acceptance_deadline: null,
    attempt_state: null,
    released: false,
    grade_released: false,
    time_zone: null,
    ...overrides,
  };
}

describe("learner coursework actions", () => {
  it("uses submission state-specific project actions", () => {
    expect(projectCourseworkAction(project({}), NOW)).toBe("Submit project");
    expect(projectCourseworkAction(project({ attempts_used: 1 }), NOW)).toBe(
      "Resubmit project",
    );
    expect(
      projectCourseworkAction(
        project({ open_at: "2099-01-01T00:00:00Z" }),
        NOW,
      ),
    ).toBe("View details");
    expect(
      projectCourseworkAction(
        project({ attempts_used: 1, due_at: "2020-01-01T00:00:00Z" }),
        NOW,
      ),
    ).toBe("Review submission");
    expect(
      projectCourseworkAction(
        project({ released: true, grade_released: true, due_at: "2020-01-01T00:00:00Z" }),
        NOW,
      ),
    ).toBe("View grade");
    expect(
      projectCourseworkAction(
        project({ due_at: "2020-01-01T00:00:00Z" }),
        NOW,
      ),
    ).toBeNull();
  });

  it("uses submission state-specific PDF assignment actions", () => {
    expect(pdfCourseworkAction(pdf({}), NOW)).toBe("Submit assignment");
    expect(pdfCourseworkAction(pdf({ submission: {} }), NOW)).toBe(
      "Resubmit assignment",
    );
    expect(
      pdfCourseworkAction(
        pdf({ effective_open_at: "2099-01-01T00:00:00Z" }),
        NOW,
      ),
    ).toBe("View details");
    expect(
      pdfCourseworkAction(
        pdf({ submission: {}, effective_due_at: "2020-01-01T00:00:00Z", can_upload: false }),
        NOW,
      ),
    ).toBe("Review submission");
    expect(
      pdfCourseworkAction(pdf({ grade_released: true, submission: {} }), NOW),
    ).toBe("View grade");
    expect(pdfCourseworkAction(pdf({ grade_released: true }), NOW)).toBeNull();
  });

  it("uses attempt-aware quiz actions", () => {
    expect(quizCourseworkAction(quiz({}), NOW)).toBe("Start quiz");
    expect(
      quizCourseworkAction(quiz({ attempt_state: "in_progress" }), NOW),
    ).toBe("Continue quiz");
    expect(
      quizCourseworkAction(quiz({ attempt_state: "submitted" }), NOW),
    ).toBe("Review submission");
    expect(
      quizCourseworkAction(
        quiz({ attempt_state: "submitted", released: true, grade_released: true }),
        NOW,
      ),
    ).toBe("View grade");
    expect(
      quizCourseworkAction(
        quiz({ opens_at: "2099-01-01T00:00:00Z" }),
        NOW,
      ),
    ).toBe("View details");
  });
});
