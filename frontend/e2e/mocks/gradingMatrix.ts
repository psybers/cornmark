import type { Page } from "@playwright/test";

import { mockBaseStaffApis } from "./templateEditor";

/**
 * Shared API-mocked harness for the staff grading matrix
 * (/courses/c1/assignments/7/grading-matrix). The default fixture is the
 * small two-row matrix; ``opts.dense`` renders a wide, paginated matrix —
 * eight leaf questions across sixty learners (fifty rows on page one of
 * a page_size-50 document, count 60) in mixed
 * graded/ungraded/missing/excluded states — so scans exercise the dense
 * scrollable table rather than a two-row toy. Fixture counts are
 * internally consistent: page_size matches the page size, the results
 * array length never exceeds it, and count is the full result set size.
 */

const SMALL_MATRIX = {
  count: 2,
  page: 1,
  page_size: 50,
  supports_answer_groups: true,
  questions: [
    { id: 11, title: "Part A", points: "10.00" },
    { id: 12, title: "Part B", points: "10.00" },
  ],
  summary: {
    leaf_question_count: 2,
    eligible: 1,
    missing: 1,
    excluded: 0,
    import_failed: 0,
    pending_replacement: 0,
  },
  results: [
    {
      submission_id: 5,
      student_name: "Amy First",
      state: "submitted",
      attempt: 1,
      version_id: 101,
      gradable: true,
      ungradable_reason: null,
      import_error: null,
      pending_replacement: false,
      excluded_reason: "",
      excluded_by_email: null,
      excluded_at: null,
      first_ungraded_question_id: 12,
      cells: { "11": "graded", "12": "ungraded" },
    },
    {
      submission_id: 6,
      student_name: "Missing Mike",
      state: "missing",
      attempt: null,
      version_id: null,
      gradable: false,
      ungradable_reason: "missing",
      import_error: null,
      pending_replacement: false,
      excluded_reason: "",
      excluded_by_email: null,
      excluded_at: null,
      first_ungraded_question_id: null,
      cells: {},
    },
  ],
};

function denseMatrix() {
  const questions = Array.from({ length: 8 }, (_, i) => ({
    id: 11 + i,
    title: `Part ${String.fromCharCode(65 + i)}`,
    points: "10.00",
  }));
  // Page 1 of a page_size-50 document: exactly 50 rows (count 60 total,
  // so a page 2 exists and the pagination controls render).
  const results = Array.from({ length: 50 }, (_, i) => {
    const missing = i % 17 === 4;
    const excluded = i % 23 === 6;
    const cells: Record<string, string> = {};
    if (!missing && !excluded) {
      for (const q of questions) {
        cells[String(q.id)] = (i + q.id) % 3 === 0 ? "ungraded" : "graded";
      }
    }
    return {
      submission_id: 100 + i,
      student_name: `Learner ${String(i + 1).padStart(2, "0")}`,
      state: excluded ? "excluded" : missing ? "missing" : "submitted",
      attempt: missing ? null : 1,
      version_id: missing ? null : 500 + i,
      gradable: !missing && !excluded,
      ungradable_reason: missing ? "missing" : excluded ? "excluded" : null,
      import_error: null,
      pending_replacement: false,
      excluded_reason: excluded ? "Withdrew" : "",
      excluded_by_email: excluded ? "instructor@example.com" : null,
      excluded_at: excluded ? "2026-01-02T00:00:00Z" : null,
      first_ungraded_question_id: missing || excluded ? null : 11,
      cells,
    };
  });
  const missingCount = results.filter((r) => r.state === "missing").length;
  const excludedCount = results.filter((r) => r.state === "excluded").length;
  // count 60 with page_size 50: rows 51-60 (the unrendered page 2) are plain
  // submitted gradable rows, so the whole-set summary adds 10 eligible.
  return {
    count: 60,
    page: 1,
    page_size: 50,
    supports_answer_groups: true,
    questions,
    summary: {
      leaf_question_count: 8,
      eligible: results.length - missingCount - excludedCount + 10,
      missing: missingCount,
      excluded: excludedCount,
      import_failed: 0,
      pending_replacement: 0,
    },
    results,
  };
}

export async function mockMatrixApis(page: Page, opts: { dense?: boolean } = {}) {
  await mockBaseStaffApis(page);
  const matrix = opts.dense ? denseMatrix() : SMALL_MATRIX;
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/$/, (route) =>
    route.fulfill({
      json: {
        id: "7",
        name: "Exam 1",
        points_possible: "10.00",
        ingestion_mode: "uploaded_scans",
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/matrix\/(\?.*)?$/, (route) =>
    route.fulfill({ json: matrix }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/progress\/$/, (route) =>
    route.fulfill({
      json: {
        refreshed_at: "2026-01-03T00:00:00Z",
        leaf_question_count: 2,
        eligible_version_count: 2,
        total_cells: 4,
        draft_count: 1,
        graded_count: 1,
        ungraded_count: 2,
        percent_graded: "25.00",
        per_question: [],
        submissions: { eligible: 1, missing: 1, excluded: 0 },
      },
    }),
  );
}
