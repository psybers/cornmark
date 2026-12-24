import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { mockGradingWorkspaceApis } from "./mocks/gradingWorkspace";
import { mockQuizGradingApis } from "./mocks/quizGrading";
import { mockBaseStaffApis, mockTemplateApis } from "./mocks/templateEditor";

/**
 * axe-core WCAG A/AA scans of representative staff/public surfaces —
 * ADA-PLAN regression-strategy items 1–2. Fully API-mocked: every scan
 * runs against the real component tree with realistic data but nothing
 * reaches a backend, so these run in the standard browser matrix
 * without touching shared state.
 *
 * Policy:
 *  - serious/critical violations FAIL the scan — they are compliance
 *    bugs in already-remediated work.
 *  - moderate/minor violations are reported explicitly (test output +
 *    attached JSON report) without failing, so regressions in the
 *    serious tier are never masked by the noise floor.
 *  - Exclusions are narrow, selector-scoped, and documented. The only
 *    current exclusion is the pdf.js text layer: transparent,
 *    absolutely-positioned selection spans whose "contrast" is a known
 *    axe false positive (the ADA-PLAN strategy names it) — the visible
 *    text is the rendered canvas image underneath.
 */

const WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

async function scan(
  page: Page,
  surface: string,
  info: import("@playwright/test").TestInfo,
  configure?: (builder: AxeBuilder) => AxeBuilder,
): Promise<void> {
  let builder = new AxeBuilder({ page }).withTags(WCAG_TAGS);
  if (configure) builder = configure(builder);
  const results = await builder.analyze();

  const summarize = (impact: string[]) =>
    results.violations
      .filter((v) => impact.includes(v.impact ?? ""))
      .map((v) => ({
        id: v.id,
        impact: v.impact ?? "",
        nodes: v.nodes.length,
        help: v.help,
        selectors: v.nodes.slice(0, 5).map((n) => n.target.join(" ")),
      }));

  const serious = summarize(["serious", "critical"]);
  const moderate = summarize(["moderate", "minor"]);
  await info.attach(`axe-${surface}.json`, {
    body: JSON.stringify(
      {
        surface,
        serious,
        moderate,
        incomplete: results.incomplete.map((v) => v.id),
      },
      null,
      2,
    ),
    contentType: "application/json",
  });
  if (moderate.length > 0) {
    // Explicitly tracked, not silently tolerated: the counts land in
    // the test output and the attached report on every run.
    console.warn(
      `[axe ${surface}] moderate/minor findings (tracked, non-failing): ` +
        moderate.map((m) => `${m.id}×${m.nodes}`).join(", "),
    );
    info.annotations.push({
      type: "axe-moderate",
      description: moderate.map((m) => `${m.id} (${m.nodes} nodes)`).join("; "),
    });
  }
  expect(
    serious,
    `axe serious/critical WCAG A/AA violations on ${surface}:\n` +
      serious
        .map((v) => `- ${v.id} (${v.impact}, ${v.nodes} nodes): ${v.help}\n  ${(v as { selectors?: string[] }).selectors?.join("\n  ")}`)
        .join("\n"),
  ).toEqual([]);
}

async function mockLoginApis(page: Page) {
  await page.route(/\/api\/v1\//, (route) =>
    route.fulfill({
      status: 401,
      json: { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
    }),
  );
  await page.route(/\/api\/v1\/auth\/csrf\/$/, (route) =>
    route.fulfill({ json: { csrf_token: "test-csrf" } }),
  );
}

async function mockMatrixApis(page: Page) {
  await mockBaseStaffApis(page);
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
    route.fulfill({
      json: {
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
      },
    }),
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

test.describe("axe WCAG A/AA scans", () => {
  test("login page", async ({ page }, info) => {
    await mockLoginApis(page);
    await page.goto("/login");
    await expect(page.getByRole("button", { name: "Log in" })).toBeVisible();
    await scan(page, "login", info);
  });

  test("settings page", async ({ page }, info) => {
    await mockBaseStaffApis(page);
    await page.goto("/settings");
    await expect(
      page.getByRole("checkbox", { name: /Enable single-character keyboard shortcuts/i }),
    ).toBeVisible();
    await scan(page, "settings", info);
  });

  test("help index and article", async ({ page }, info) => {
    await mockBaseStaffApis(page);
    await page.goto("/help");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await scan(page, "help-index", info);
    // Article links are the list entries linking to /help/<slug>; the
    // h2/h3 headings are section/category titles outside the links.
    const firstArticle = page.locator('ul a[href^="/help/"]').first();
    await expect(firstArticle).toHaveCount(1);
    await firstArticle.click();
    await expect(page).not.toHaveURL(/\/help$/);
    await scan(page, "help-article", info);
  });

  test("exam template editor", async ({ page }, info) => {
    await mockTemplateApis(page);
    await page.goto("/courses/c1/exams/7/exam-template");
    await expect(
      page
        .getByRole("listitem")
        .filter({ hasText: "NAME region" })
        .getByLabel("X (0–1 of page width)"),
    ).toBeVisible();
    await scan(page, "template-editor", info);
  });

  test("grading matrix", async ({ page }, info) => {
    await mockMatrixApis(page);
    await page.goto("/courses/c1/assignments/7/grading-matrix");
    await expect(
      page.getByRole("table").first(),
    ).toBeVisible();
    await scan(page, "grading-matrix", info);
  });

  test("quiz grading workspace", async ({ page }, info) => {
    await mockQuizGradingApis(page);
    await page.goto("/courses/c1/quizzes/7/grading");
    await expect(page.getByText("Learner 1").first()).toBeVisible();
    await scan(page, "quiz-grading", info);
  });

  test("grading workspace", async ({ page }, info) => {
    await mockGradingWorkspaceApis(page);
    await page.goto("/courses/c1/assignments/7/grading/11?question=2");
    await expect(
      page.getByRole("heading", { name: /Grading — Stu Dent/ }),
    ).toBeVisible();
    await expect(page.getByRole("checkbox").first()).toBeVisible();
    await scan(page, "grading-workspace", info, (builder) =>
      // Documented false positive: the pdf.js text layer is transparent
      // absolutely-positioned spans existing only for text selection —
      // the visible glyphs are the rendered canvas bitmap underneath,
      // so color-contrast on these spans cannot represent a real
      // barrier. Scoped to the text layer only; the rest of the
      // workspace is fully scanned.
      builder.exclude(".react-pdf__Page__textContent"),
    );
  });
});
