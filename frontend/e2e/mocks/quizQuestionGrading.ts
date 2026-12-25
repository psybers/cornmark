import type { Page } from "@playwright/test";

import { mockBaseStaffApis } from "./templateEditor";

/**
 * Shared API-mocked harness for the per-question quiz grading surface
 * (/courses/c1/quizzes/7/grading/11) — the answer-grouping grading page
 * where staff grade one question across many learners. Fixture shapes
 * mirror QuizQuestionGradePage.test.tsx.
 */

const QUESTION = {
  id: 11,
  parent_id: null,
  position: 0,
  depth: 0,
  title: "Define osmosis",
  body: "",
  kind: "leaf",
  question_type: "short_answer",
  selection_mode: null,
  points: "5.00",
  expected: null,
  options: [],
  match_items: [],
};

const QUESTIONS = {
  revision: 4,
  questions: [
    QUESTION,
    { ...QUESTION, id: 12, position: 1, title: "Explain diffusion" },
    { ...QUESTION, id: 13, position: 2, kind: "group", question_type: null, title: "Section B" },
    { ...QUESTION, id: 14, parent_id: 13, position: 0, depth: 1, title: "Label the cell" },
  ],
};

const GROUPS = {
  question: QUESTION,
  correct_answer: {
    question_type: "short_answer",
    accepted: ["water"],
    strip_spaces: false,
    lowercase: false,
    regex_enabled: false,
  },
  groups: [
    {
      key: '{"text":"water"}',
      label: '{"text":"water"}',
      answer_feedback: {
        question_type: "short_answer",
        status: "correct",
        answered: true,
        details: {
          accepted: ["water"],
          regex_enabled: false,
          strip_spaces: false,
          lowercase: false,
        },
      },
      members: [
        {
          attempt_id: 7,
          enrollment_id: 42,
          student_name: "Learner One",
          anon_id: "AB12CD345",
          attempt_state: "submitted",
          submitted_at: "2026-01-02T12:00:00Z",
          response: { question_id: 11, revision: 1, payload: { text: "water" }, file: null },
          grade: {
            state: "graded",
            points: "5.00",
            max_points: "5.00",
            source: "auto",
            comment: "",
            revision: 2,
          },
        },
        {
          attempt_id: 8,
          enrollment_id: 43,
          student_name: "Learner Two",
          anon_id: "ZZ99YY888",
          attempt_state: "submitted",
          submitted_at: "2026-01-02T12:00:00Z",
          response: { question_id: 11, revision: 1, payload: { text: "water" }, file: null },
          grade: null,
        },
      ],
    },
    {
      key: null,
      label: "No answer",
      answer_feedback: {
        question_type: "short_answer",
        status: "unanswered",
        answered: false,
        details: {
          accepted: ["water"],
          regex_enabled: false,
          strip_spaces: false,
          lowercase: false,
        },
      },
      members: [
        {
          attempt_id: 9,
          enrollment_id: 44,
          student_name: "Learner Three",
          anon_id: "",
          attempt_state: "in_progress",
          submitted_at: null,
          response: { question_id: 11, revision: 0, payload: {}, file: null },
          grade: null,
        },
      ],
    },
  ],
};

export async function mockQuizQuestionGradingApis(page: Page) {
  await mockBaseStaffApis(page);
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/$/, (route) =>
    route.fulfill({
      json: {
        id: 7,
        assignment_id: 5,
        assignment_name: "Chapter 3 quiz",
        external_assignment_id: "ext-5",
        points_possible: "10.00",
        lms_open_at: null,
        lms_due_at: null,
        open_at: null,
        due_at: null,
        effective_open_at: null,
        effective_due_at: null,
        description: "",
        state: "published",
        revision: 4,
        export: { released: false, results_revision: 0, destination: null },
        can_delete: false,
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/questions\/(\?.*)?$/, (route) =>
    route.fulfill({ json: QUESTIONS }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/questions\/\d+\/grading-groups\/(\?.*)?$/, (route) =>
    route.fulfill({ json: GROUPS }),
  );
}
