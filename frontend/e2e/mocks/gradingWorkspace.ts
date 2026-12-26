import { readFileSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

import type { Page } from "@playwright/test";

import { mockBaseStaffApis } from "./templateEditor";

/**
 * Shared API-mocked harness for the staff grading workspace
 * (/courses/c1/assignments/7/grading/<versionId>?question=2). The
 * fixture set mirrors the jsdom GradingPage.test.tsx mock surface, but
 * serves a real PDF binary for the submission files because react-pdf
 * actually runs pdf.js in a browser — the scan/keyboard behavior under
 * test depends on a genuinely rendered, zoomable, pannable viewer.
 *
 * Fully API-mocked: nothing is written anywhere; result PATCH/POST
 * writes are intercepted and answered in-memory.
 */

const PDF_1PAGE = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "fixtures", "exam-blank-1page.pdf"));
const PDF_2PAGE = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "fixtures", "exam-scan-2page.pdf"));

const STUDENTS: Record<number, { name: string; submission: number }> = {
  11: { name: "Stu Dent", submission: 21 },
  12: { name: "Amy Poe", submission: 22 },
};

function workspaceFor(versionId: number) {
  const student = STUDENTS[versionId] ?? STUDENTS[11];
  return {
    version: {
      id: versionId,
      attempt: 1,
      source_type: "exam_packet",
      superseded: false,
      excused: false,
      student_name: student.name,
      state: "submitted",
    },
    files: [
      { id: 101, filename: "front.pdf", position: 0, page_count: 2, status: "imported" },
      { id: 102, filename: "back.pdf", position: 1, page_count: 1, status: "imported" },
    ],
    results: [
      { question_id: 2, status: "graded" },
      { question_id: 3, status: null },
    ],
    question_regions: {},
    page_selections: [],
    applicable_question_ids: null,
  };
}

export const GRADING_RESULT = {
  id: 77,
  submission_version_id: 11,
  question_id: 2,
  status: "graded",
  graded_at: "2026-01-01T00:00:00Z",
  score: "0.00",
  max_points: "5.00",
  selected_item_ids: [],
  manual_score: null,
  adjustment: "0.00",
  comment: "",
  revision: 3,
  first_grader_email: null,
  last_grader_email: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const QUEUE = {
  versions: [
    {
      version_id: 11,
      submission_id: 21,
      student_name: "Stu Dent",
      attempt: 1,
      graded_question_ids: [2],
    },
    {
      version_id: 12,
      submission_id: 22,
      student_name: "Amy Poe",
      attempt: 1,
      graded_question_ids: [],
    },
  ],
};

const PROGRESS = {
  refreshed_at: "2026-01-02T12:00:00Z",
  leaf_question_count: 2,
  eligible_version_count: 2,
  total_cells: 4,
  draft_count: 1,
  graded_count: 1,
  ungraded_count: 2,
  percent_graded: "25.00",
  per_question: [
    {
      question_id: 2,
      title: "Question 1",
      draft: 0,
      graded: 1,
      first_grader_emails: [],
      last_grader_emails: [],
    },
    {
      question_id: 3,
      title: "Question 2",
      draft: 0,
      graded: 0,
      first_grader_emails: [],
      last_grader_emails: [],
    },
  ],
  submissions: { eligible: 2, missing: 0, excluded: 0 },
};

export const GRADING_OUTLINE = {
  supports_answer_groups: false,
  questions: [
    { id: 1, parent_id: null, title: "Section A", points: null, position: 0, depth: 0 },
    { id: 2, parent_id: 1, title: "Question 1", points: "5.00", position: 0, depth: 1 },
    { id: 3, parent_id: 1, title: "Question 2", points: "5.00", position: 1, depth: 1 },
  ],
  summary: {},
};

const RUBRIC = {
  scoring_mode: "additive",
  manual_base: null,
  allow_negative: false,
  allow_over_max: false,
  ready: true,
  entries: [
    {
      id: 501,
      parent_id: null,
      kind: "item",
      title: "Correct answer",
      description: "",
      points: "5.00",
      position: 0,
      depth: 0,
    },
  ],
};

const RELEASE = {
  released: false,
  released_at: null,
  released_by_email: null,
  supported: true,
  pdf_id: null,
};

/**
 * Mock every endpoint the grading workspace reads or writes. Options:
 * - keyboardShortcutsEnabled: false simulates the WCAG 2.1.4 turn-off
 *   preference on /auth/me/.
 */
export async function mockGradingWorkspaceApis(
  page: Page,
  opts: { keyboardShortcutsEnabled?: boolean } = {},
) {
  await mockBaseStaffApis(page, opts);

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

  // Workspace: version-aware so queue navigation changes the student.
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/versions\/(\d+)\/workspace\/$/, (route) => {
    const m = /versions\/(\d+)\/workspace/.exec(route.request().url());
    route.fulfill({ json: workspaceFor(Number(m?.[1] ?? 11)) });
  });

  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/versions\/\d+\/view\/$/, (route) => {
    if (route.request().method() === "PUT") {
      return route.fulfill({
        json: { file_id: 101, page: 2, zoom: "1.25", anchor_x: "0.5000", anchor_y: "0.5000" },
      });
    }
    return route.fulfill({
      status: 404,
      json: { detail: "none", code: "not_found", request_id: "t" },
    });
  });

  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/versions\/\d+\/selections\/$/, (route) =>
    route.fulfill({ json: { selections: [] } }),
  );

  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/files\/\d+\/rotation\/$/, (route) => {
    if (route.request().method() === "PUT") {
      return route.fulfill({ json: { rotation: 0 } });
    }
    return route.fulfill({ json: { rotation: 0 } });
  });

  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/queue\/$/, (route) =>
    route.fulfill({ json: QUEUE }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/progress\/$/, (route) =>
    route.fulfill({ json: PROGRESS }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/claims\/$/, (route) => {
    const body = route.request().postDataJSON() as {
      submission_version_id: number;
      question_id: number;
    };
    return route.fulfill({
      json: {
        submission_version_id: body.submission_version_id,
        question_id: body.question_id,
        expires_at: "2026-01-02T12:05:00Z",
      },
    });
  });
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/next-ungraded\//, (route) =>
    route.fulfill({
      json: {
        exhausted: false,
        version_id: 12,
        submission_id: 22,
        student_name: "Amy Poe",
        attempt: 1,
        question_id: 2,
        question_title: "Question 1",
        position: 2,
        total: 2,
        claimed_ungraded_count: 0,
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/release\/$/, (route) =>
    route.fulfill({ json: RELEASE }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/outline\/$/, (route) =>
    route.fulfill({ json: GRADING_OUTLINE }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/outline\/questions\/\d+\/rubric\/$/, (route) =>
    route.fulfill({ json: RUBRIC }),
  );

  // Result read/write: version-scoped results fetch plus POST/PATCH.
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/versions\/\d+\/results\/$/, (route) =>
    route.fulfill({ json: GRADING_RESULT }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/results\/$/, (route) => {
    if (route.request().method() === "POST") {
      return route.fulfill({ json: { ...GRADING_RESULT, id: 78, revision: 1 } });
    }
    return route.fulfill({ json: GRADING_RESULT });
  });
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/results\/\d+\/history\/$/, (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/results\/\d+\/$/, (route) => {
    if (route.request().method() === "PATCH") {
      const body = route.request().postDataJSON() as { status?: string } | null;
      return route.fulfill({
        json: {
          ...GRADING_RESULT,
          status: typeof body?.status === "string" ? body.status : GRADING_RESULT.status,
          revision: 4,
        },
      });
    }
    return route.fulfill({ json: GRADING_RESULT });
  });

  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/questions\/\d+\/comments\/$/, (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/score-preview\/$/, (route) =>
    route.fulfill({ json: { score: "0.00", max_points: "5.00", scoring_mode: "additive" } }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/submission-files\/\d+\/page-text\/$/, (route) =>
    route.fulfill({
      json: {
        status: "complete",
        pages: [
          { page: 1, text: "", source: "redacted" },
          { page: 2, text: "The answer to question one is forty-two.", source: "ocr" },
          { page: 3, text: "", source: "none" },
        ],
      },
    }),
  );

  // The submission PDFs themselves: real binaries because pdf.js really
  // parses and renders them in the browser.
  await page.route(/\/api\/v1\/courses\/c1\/submission-files\/101\/(\?.*)?$/, (route) =>
    route.fulfill({ contentType: "application/pdf", body: PDF_2PAGE }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/submission-files\/102\/(\?.*)?$/, (route) =>
    route.fulfill({ contentType: "application/pdf", body: PDF_1PAGE }),
  );
}
