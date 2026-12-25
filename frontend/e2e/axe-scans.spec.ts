import { expect, test, type Page } from "@playwright/test";

import { scanAxeWcagAA } from "./axe-helper";
import { mockCodeProjectAttemptApis } from "./mocks/codeProjectAttempt";
import { mockMatrixApis } from "./mocks/gradingMatrix";
import { mockGradingWorkspaceApis } from "./mocks/gradingWorkspace";
import { mockQuizGradingApis } from "./mocks/quizGrading";
import { mockQuizQuestionGradingApis } from "./mocks/quizQuestionGrading";
import { mockBaseStaffApis, mockTemplateApis } from "./mocks/templateEditor";

/**
 * axe-core WCAG A/AA scans of representative staff/public surfaces —
 * ADA-PLAN regression-strategy items 1–2. Fully API-mocked: every scan
 * runs against the real component tree with realistic data but nothing
 * reaches a backend, so these run in the standard browser matrix
 * without touching shared state.
 *
 * Policy: see ./axe-helper.ts — serious/critical violations FAIL, and
 * serious/critical INCOMPLETE results also fail unless suppressed per
 * node with a documented narrowly-scoped reason (the ADA-01
 * prohibited-ARIA defect appeared in exactly that incomplete bucket).
 * The only builder-level exclusion is the pdf.js text layer:
 * transparent, absolutely-positioned selection spans whose "contrast"
 * is a verified axe false positive — the visible text is the rendered
 * canvas image underneath.
 */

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

test.describe("axe WCAG A/AA scans", () => {
  test("login page", async ({ page }, info) => {
    await mockLoginApis(page);
    await page.goto("/login");
    await expect(page.getByRole("button", { name: "Log in" })).toBeVisible();
    await scanAxeWcagAA(page, "login", info);
  });

  test("settings page", async ({ page }, info) => {
    await mockBaseStaffApis(page);
    await page.goto("/settings");
    await expect(
      page.getByRole("checkbox", { name: /Enable single-character keyboard shortcuts/i }),
    ).toBeVisible();
    await scanAxeWcagAA(page, "settings", info);
  });

  test("help index and article", async ({ page }, info) => {
    await mockBaseStaffApis(page);
    await page.goto("/help");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await scanAxeWcagAA(page, "help-index", info);
    // Article links are the list entries linking to /help/<slug>; the
    // h2/h3 headings are section/category titles outside the links.
    const firstArticle = page.locator('ul a[href^="/help/"]').first();
    await expect(firstArticle).toHaveCount(1);
    await firstArticle.click();
    await expect(page).not.toHaveURL(/\/help$/);
    await scanAxeWcagAA(page, "help-article", info);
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
    await scanAxeWcagAA(page, "template-editor", info);
  });

  test("grading matrix", async ({ page }, info) => {
    await mockMatrixApis(page);
    await page.goto("/courses/c1/assignments/7/grading-matrix");
    await expect(
      page.getByRole("table").first(),
    ).toBeVisible();
    await scanAxeWcagAA(page, "grading-matrix", info);
  });

  test("dense grading matrix", async ({ page }, info) => {
    await mockMatrixApis(page, { dense: true });
    await page.goto("/courses/c1/assignments/7/grading-matrix");
    await expect(page.getByRole("table").first()).toBeVisible();
    // Dense fixture: fifty rows on page one of a sixty-learner matrix
    // across eight leaf questions. Assert the progress and pagination
    // chrome explicitly so the scan cannot silently cover a degenerate
    // table-only render.
    await expect(page.getByText("Learner 50").first()).toBeVisible();
    await expect(
      page.getByRole("progressbar", { name: "Part A graded progress" }),
    ).toBeVisible();
    await expect(page.getByText("Page 1 of 2 (60 submissions)")).toBeVisible();
    await expect(page.getByRole("button", { name: "Next →" })).toBeEnabled();
    await scanAxeWcagAA(page, "grading-matrix-dense", info);
  });

  test("quiz grading workspace", async ({ page }, info) => {
    await mockQuizGradingApis(page);
    await page.goto("/courses/c1/quizzes/7/grading");
    await expect(page.getByText("Learner 1").first()).toBeVisible();
    await scanAxeWcagAA(page, "quiz-grading", info);
  });

  test("grading workspace", async ({ page }, info) => {
    await mockGradingWorkspaceApis(page);
    await page.goto("/courses/c1/assignments/7/grading/11?question=2");
    await expect(
      page.getByRole("heading", { name: /Grading — Stu Dent/ }),
    ).toBeVisible();
    await expect(page.getByRole("checkbox").first()).toBeVisible();
    // Wait for the current pdf.js render rather than scanning whatever
    // transient canvas/text-layer state happens to exist when grading data
    // arrives. PdfPane exposes this only after render success for the active
    // page/zoom/rotation key.
    await expect(page.getByTestId("pdf-viewport")).toHaveAttribute(
      "data-render-complete",
      "true",
    );
    // Keep the transcript disclosure inside the browser viewport before
    // scanning. Axe's color-contrast stack builder cannot reliably evaluate
    // clipped offscreen-below-the-fold content even when it is reachable by
    // document scrolling; this is exposure stabilization, not an exclusion.
    const transcript = page.locator("summary", { hasText: "Text transcript of the PDF" });
    await transcript.scrollIntoViewIfNeeded();
    await transcript.click();
    await expect(
      page.getByText("The answer to question one is forty-two."),
    ).toBeVisible();
    await scanAxeWcagAA(page, "grading-workspace", info, {
      configure: (builder) =>
        // Documented false positive: the pdf.js text layer is transparent
        // absolutely-positioned spans existing only for text selection —
        // the visible glyphs are the rendered canvas bitmap underneath,
        // so color-contrast on these spans cannot represent a real
        // barrier. Scoped to the text layer only; the rest of the
        // workspace is fully scanned.
        builder.exclude(".react-pdf__Page__textContent"),
    });
  });

  test("quiz question grading", async ({ page }, info) => {
    await mockQuizQuestionGradingApis(page);
    await page.goto("/courses/c1/quizzes/7/grading/11");
    await expect(page.getByText("Learner One").first()).toBeVisible();
    await scanAxeWcagAA(page, "quiz-question-grading", info);
  });

  test("code project source review", async ({ page }, info) => {
    await mockCodeProjectAttemptApis(page);
    await page.goto("/courses/c1/code-projects/2/submissions/7");
    await expect(
      page.getByRole("heading", { name: /Ada Learner — attempt 2/ }),
    ).toBeVisible();
    await expect(page.getByText("Nice start.")).toBeVisible();
    // Prism highlighting is asynchronous; wait for real token markup so the
    // scan cannot race it and scan only unhighlighted plaintext.
    await expect(
      page.locator(".source-viewer .token.keyword", { hasText: "def" }).first(),
    ).toBeVisible();
    await scanAxeWcagAA(page, "code-project-attempt", info);
  });

  test("LTI deep-link assignment selection", async ({ page }, info) => {
    await mockBaseStaffApis(page);
    await page.route(/\/api\/v1\/lti\/deep-link\/courses\/\?/, (route) =>
      route.fulfill({
        json: {
          mode: "assignment",
          course: { id: 1, name: "Bio 101" },
          context: { id: "ctx-1", title: "LMS Biology section" },
          accept_lineitem: true,
        },
      }),
    );
    await page.route(/\/api\/v1\/lti\/deep-link\/assignments\/\?/, (route) =>
      route.fulfill({
        json: {
          course: { id: 1, name: "Bio 101" },
          accept_lineitem: true,
          assignments: [
            { id: 5, name: "Exam 1", points_possible: "100.00" },
            { id: 6, name: "Lab report", points_possible: "25.00" },
          ],
        },
      }),
    );
    await page.goto("/lti/deep-link?state=test-state");
    await expect(
      page.getByRole("heading", { name: "Link a CornMark assignment" }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: /Exam 1/ })).toBeVisible();
    await scanAxeWcagAA(page, "lti-deep-link", info);
  });
});
