import type { Page } from "@playwright/test";

import { mockBaseStaffApis } from "./templateEditor";

/**
 * Shared API-mocked harness for the staff grading matrix
 * (/courses/c1/exams/7/grading-matrix). The default fixture is the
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
  active_claimant_names: { "12": ["Tessa Assistant"] },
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
      cell_scores: { "11": "5.00" },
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
      cell_scores: {},
    },
  ],
};

function denseRows(questions: { id: number; title: string; points: string }[]) {
  // The full 60-row result set. Page 1 of the matrix document serves the
  // first 50 (page_size 50, count 60); rows 51-60 exist logically so the
  // whole-set summary and grading progress can be derived consistently.
  return Array.from({ length: 60 }, (_, i) => {
    const missing = i % 17 === 4;
    const excluded = i % 23 === 6;
    const cells: Record<string, string> = {};
    const cellScores: Record<string, string> = {};
    // Missing rows have no display version and therefore no cells. Excluded
    // rows do have a preserved display version/attempt in this fixture, and
    // the backend renders their preserved cells even though new saves are
    // no longer accepted.
    if (!missing) {
      for (const q of questions) {
        const key = String(q.id);
        cells[key] = (i + q.id) % 3 === 0 ? "ungraded" : "graded";
        if (cells[key] === "graded") cellScores[key] = `${(i + q.id) % 10}.00`;
      }
    }
    const firstUngraded = missing
      ? null
      : (questions.find((q) => cells[String(q.id)] !== "graded")?.id ?? null);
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
      first_ungraded_question_id: firstUngraded,
      cells,
      cell_scores: cellScores,
    };
  });
}

/** Grading-progress payload derived from a matrix row set, mirroring the
 * backend contract (``grading_progress`` in services.py): every leaf
 * question applies to every eligible version in this uploaded-scans
 * fixture, so cell counts come straight from the rows' graded/ungraded
 * cell states; the exposed serializer does not include the service-internal
 * applicable denominator. */
function progressFor(
  rows: ReturnType<typeof denseRows>,
  questions: { id: number; title: string; points: string }[],
) {
  const eligible = rows.filter((r) => r.gradable);
  const perQuestion = questions.map((q) => {
    const graded = eligible.filter((r) => r.cells[String(q.id)] === "graded").length;
    return {
      question_id: q.id,
      title: q.title,
      draft: 0,
      graded,
      first_grader_emails: graded > 0 ? ["instructor@example.com"] : [],
      last_grader_emails: graded > 0 ? ["instructor@example.com"] : [],
    };
  });
  const totalCells = eligible.length * questions.length;
  const gradedCount = perQuestion.reduce((n, q) => n + q.graded, 0);
  return {
    refreshed_at: "2026-01-03T00:00:00Z",
    leaf_question_count: questions.length,
    eligible_version_count: eligible.length,
    total_cells: totalCells,
    draft_count: 0,
    graded_count: gradedCount,
    ungraded_count: totalCells - gradedCount,
    percent_graded: totalCells
      ? ((gradedCount / totalCells) * 100).toFixed(2)
      : null,
    per_question: perQuestion,
    submissions: {
      eligible: eligible.length,
      missing: rows.filter((r) => r.state === "missing").length,
      excluded: rows.filter((r) => r.state === "excluded").length,
      import_failed: 0,
      pending_replacement: 0,
    },
  };
}

function denseFixture() {
  const questions = Array.from({ length: 8 }, (_, i) => ({
    id: 11 + i,
    title: `Part ${String.fromCharCode(65 + i)}`,
    points: "10.00",
  }));
  const rows = denseRows(questions);
  const missingCount = rows.filter((r) => r.state === "missing").length;
  const excludedCount = rows.filter((r) => r.state === "excluded").length;
  const matrix = {
    count: 60,
    page: 1,
    page_size: 50,
    supports_answer_groups: true,
    active_claimant_names: {},
    questions,
    summary: {
      leaf_question_count: 8,
      eligible: rows.length - missingCount - excludedCount,
      missing: missingCount,
      excluded: excludedCount,
      import_failed: 0,
      pending_replacement: 0,
    },
    // Page 1 of a page_size-50 document: exactly 50 rows of the 60-row
    // result set, so a page 2 exists and pagination controls render.
    results: rows.slice(0, 50),
  };
  return { matrix, progress: progressFor(rows, questions), rows };
}

function smallFixture() {
  const questions = SMALL_MATRIX.questions;
  const rows = SMALL_MATRIX.results;
  return {
    matrix: SMALL_MATRIX,
    progress: progressFor(rows as ReturnType<typeof denseRows>, questions),
    rows,
  };
}

export async function mockMatrixApis(page: Page, opts: { dense?: boolean } = {}) {
  await mockBaseStaffApis(page);
  const fixture = opts.dense ? denseFixture() : smallFixture();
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
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/matrix\/(\?.*)?$/, (route) => {
    const requestedPage = Math.max(
      1,
      Number(new URL(route.request().url()).searchParams.get("page") ?? "1") || 1,
    );
    const pageSize = fixture.matrix.page_size;
    route.fulfill({
      json: {
        ...fixture.matrix,
        page: requestedPage,
        results: fixture.rows.slice((requestedPage - 1) * pageSize, requestedPage * pageSize),
      },
    });
  });
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/progress\/$/, (route) =>
    route.fulfill({ json: fixture.progress }),
  );
}
