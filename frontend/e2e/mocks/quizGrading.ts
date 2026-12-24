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
        questions: [
          {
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
          },
        ],
      },
    }),
  );
}
