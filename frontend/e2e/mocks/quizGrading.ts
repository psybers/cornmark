import type { Page } from "@playwright/test";

import { mockBaseStaffApis } from "./templateEditor";

/**
 * Shared API-mocked harness for the quiz grading workspace
 * (/courses/c1/quizzes/7/grading). ``attemptCount`` controls how many
 * submitted attempts the fixture paginates — above MATRIX_PAGE_SIZE
 * (50) the pagination controls render.
 */
export async function mockQuizGradingApis(
  page: Page,
  opts: { attemptCount?: number } = {},
) {
  await mockBaseStaffApis(page);
  const count = opts.attemptCount ?? 1;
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
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/attempts\/(\?.*)?$/, (route) =>
    route.fulfill({
      json: {
        attempts: Array.from({ length: count }, (_, i) => ({
          id: 100 + i,
          state: "submitted",
          submitted_at: "2026-01-02T12:00:00Z",
          created_at: "2026-01-01T00:00:00Z",
          enrollment_id: 42 + i,
          student_name: `Learner ${i + 1}`,
          anon_id: `ANON${String(i).padStart(4, "0")}`,
          responses: [],
          grades: {},
          grade_totals: {
            earned: "0.00",
            possible: "10.00",
            ungraded: 2,
            complete: false,
          },
        })),
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/questions\/(\?.*)?$/, (route) =>
    route.fulfill({
      json: {
        revision: 4,
        questions: [QUIZ_QUESTION_11],
      },
    }),
  );
}

const QUIZ_QUESTION_11 = {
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

const QUIZ_QUESTION_12 = {
  ...QUIZ_QUESTION_11,
  id: 12,
  position: 1,
  title: "Compare osmosis and diffusion in a selectively permeable membrane",
};

const QUIZ_QUESTION_13 = {
  ...QUIZ_QUESTION_11,
  id: 13,
  position: 2,
  title: "Explain water potential using precise biological terminology",
};

export const LONG_UNBROKEN_ANSWER = `longunbrokenresponsetoken${"0123456789".repeat(20)}`;

export const LONG_UNBROKEN_FILENAME = `labreportfinaldraftwithnotes${"x".repeat(150)}.pdf`;

/** Long unbroken regex key exercising correct-answer frame wrapping. */
export const LONG_UNBROKEN_REGEX = `^watermoleculebondingpattern[0-9a-z]{150}$`;

function quizMember(
  attemptId: number,
  grade: Record<string, unknown> | null,
  responseText = "water",
) {
  return {
    attempt_id: attemptId,
    enrollment_id: 40 + attemptId,
    student_name: `Learner ${attemptId}`,
    anon_id: `ANON${String(attemptId).padStart(4, "0")}`,
    attempt_state: "submitted",
    submitted_at: "2026-01-02T12:00:00Z",
    response: {
      question_id: QUIZ_QUESTION_12.id,
      revision: 1,
      payload: { text: responseText },
      file: null,
    },
    grade,
  };
}

function quizFileMember(attemptId: number, grade: Record<string, unknown> | null) {
  return {
    attempt_id: attemptId,
    enrollment_id: 40 + attemptId,
    student_name: `Learner ${attemptId}`,
    anon_id: `ANON${String(attemptId).padStart(4, "0")}`,
    attempt_state: "submitted",
    submitted_at: "2026-01-02T12:00:00Z",
    response: {
      question_id: QUIZ_QUESTION_12.id,
      revision: 1,
      payload: {},
      file: {
        url: `/api/v1/courses/c1/quizzes/7/files/${LONG_UNBROKEN_FILENAME}`,
        filename: LONG_UNBROKEN_FILENAME,
        size: 1024,
      },
    },
    grade,
  };
}

/**
 * Dense API-mocked fixture for the question-level grading detail route
 * (/courses/c1/quizzes/7/grading/12). The middle leaf question renders
 * both question-neighbor links, while one ungraded member keeps the
 * "Next ungraded" action visible beside the shortcut-help button.
 */
export async function mockQuizQuestionGradingApis(page: Page) {
  await mockQuizGradingApis(page);
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/questions\/(\?.*)?$/, (route) =>
    route.fulfill({
      json: {
        revision: 4,
        questions: [QUIZ_QUESTION_11, QUIZ_QUESTION_12, QUIZ_QUESTION_13],
      },
    }),
  );
  await page.route(
    /\/api\/v1\/courses\/c1\/quizzes\/7\/questions\/12\/grading-groups\/$/,
    (route) =>
      route.fulfill({
        json: {
          question: QUIZ_QUESTION_12,
          correct_answer: {
            question_type: "short_answer",
            accepted: [LONG_UNBROKEN_REGEX],
            strip_spaces: false,
            lowercase: false,
            regex_enabled: true,
          },
          groups: [
            {
              key: JSON.stringify({ text: LONG_UNBROKEN_ANSWER }),
              label: JSON.stringify({ text: LONG_UNBROKEN_ANSWER }),
              answer_feedback: {
                question_type: "short_answer",
                status: "incorrect",
                answered: true,
                details: {
                  accepted: ["water"],
                  regex_enabled: false,
                  strip_spaces: false,
                  lowercase: false,
                },
              },
              members: [
                quizMember(7, {
                  state: "graded",
                  points: "5.00",
                  max_points: "5.00",
                  source: "auto",
                  comment: "",
                  revision: 1,
                }, LONG_UNBROKEN_ANSWER),
                quizMember(8, null, LONG_UNBROKEN_ANSWER),
              ],
            },
            {
              key: `file:${LONG_UNBROKEN_FILENAME}`,
              label: LONG_UNBROKEN_FILENAME,
              answer_feedback: null,
              members: [quizFileMember(9, null)],
            },
          ],
        },
      }),
  );
}
