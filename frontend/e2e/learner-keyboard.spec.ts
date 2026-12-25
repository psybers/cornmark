import { expect, test } from "@playwright/test";

import {
  mockLearnerExamApis,
  mockLearnerPdfApis,
  mockLearnerProjectApis,
  mockLearnerQuizApis,
} from "./mocks/learner";

/**
 * Keyboard walkthroughs of the high-risk learner workflows. Controls are
 * activated with Enter/Space and text is typed through the keyboard; the only
 * exception is the native file input, where browsers intentionally prevent
 * synthetic selection of a local file. These tests complement the axe scans
 * by asserting focus movement, aria state, editing, disclosure, and submission
 * behavior rather than only static accessibility-tree correctness.
 */

test.describe("learner keyboard walkthroughs", () => {
  test("PDF upload, page selection, and released review", async ({ page }) => {
    await mockLearnerPdfApis(page, { emptyUpload: true, gradeReleased: false });
    await page.goto("/learner/courses/c1/assignments/7");

    // Native file picker selection is the only programmatic step. The
    // committing upload control itself is keyboard activated.
    await page.getByLabel("Choose PDF file").setInputFiles("e2e/fixtures/exam-scan-2page.pdf");
    await page.getByRole("button", { name: "Upload PDF" }).press("Enter");
    await expect(page.getByText(/Upload complete/)).toBeVisible();
    await expect(page.getByRole("heading", { name: "Page selections" })).toBeVisible();
    await expect(page.locator(".react-pdf__Page canvas").first()).toBeVisible();

    const pageOne = page.getByRole("button", { name: /^Page 1 —/ });
    await expect(pageOne).toHaveAttribute("aria-pressed", "true");
    await pageOne.press("Space");
    // Q1 initially names only page 1. Removing that sole selected page uses
    // the editor's explicit empty-means-whole-document model, so the visible
    // chip summary and dirty state are the reliable keyboard-effect signals.
    await expect(page.getByRole("button", { name: /Q1 Problem 1/ })).toContainText("Whole document");
    await expect(page.getByText("Not saved — use Save selections.")).toBeVisible();
    await page.getByRole("button", { name: "Save selections" }).press("Enter");
    await expect(page.getByText("Saved.")).toBeVisible();

    // Reload after the mocked staff release moment. The same keyboard-only
    // flow then reaches the released grade review and its per-question rubric
    // detail without relying on the PDF canvas.
    await page.reload();
    await expect(page.getByRole("heading", { name: "Your grades" })).toBeVisible();
    await expect(page.getByText("Core method")).toBeVisible();
    await page.locator("summary", { hasText: "Text transcript of the PDF" }).first().press("Enter");
    await expect(page.getByText(/Problem 1 answer text/).first()).toBeVisible();
  });

  test("quiz start, answer entry, paginated navigation, and confirm-submit", async ({ page }) => {
    await mockLearnerQuizApis(page, { paginated: true });
    await page.goto("/learner/courses/c1/quizzes/5");

    const start = page.getByRole("button", { name: "Start quiz" });
    await start.press("Enter");
    const firstAnswer = page.getByRole("textbox", { name: "Define osmosis" });
    await expect(firstAnswer).toBeVisible();

    await firstAnswer.pressSequentially("water moves across a membrane");
    const next = page.getByRole("button", { name: "Next →" });
    await next.press("Enter");
    await expect(page.getByRole("textbox", { name: "Question in A" })).toBeVisible();
    // Repeated step navigation deliberately keeps focus on the step control.
    await expect(next).toBeFocused();
    await expect(page.getByRole("status")).toContainText(/Page 2 of 3/);

    // Direct jumps move focus to the section heading so keyboard and screen
    // reader users land at the start of the newly exposed content.
    await page.getByRole("button", { name: "Section B" }).press("Enter");
    await expect(page.getByRole("textbox", { name: "Question in B" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Section B" })).toBeFocused();
    await page.getByRole("textbox", { name: "Question in B" }).pressSequentially("answer");

    await page.getByRole("button", { name: "Submit quiz" }).press("Enter");
    await expect(page.getByText(/questions are unanswered or incomplete/)).toBeVisible();
    await page.getByRole("button", { name: "Yes, submit" }).press("Enter");
    await expect(page.getByText(/Submitted/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Submit quiz" })).toHaveCount(0);
  });

  test("exam question navigation is keyboard operable and updates results", async ({ page }) => {
    await mockLearnerExamApis(page);
    await page.goto("/learner/courses/c1/exams/11");
    await expect(page.getByRole("heading", { name: "Midterm" })).toBeVisible();

    const q2Overview = page.getByRole("button", {
      name: "View details for Question 2",
    });
    await q2Overview.press("Enter");
    await expect(
      page.getByRole("heading", { level: 2, name: "Question 2" }),
    ).toBeFocused();
    const q2 = page.getByRole("button", { name: /Question 2: 5\.00/ });
    await q2.press("Enter");
    await expect(q2).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByLabel("Question", { exact: true })).toHaveValue("2");
    await expect(page.getByRole("heading", { level: 2, name: "Question 2" })).toBeVisible();
    await expect(page.getByText("Adjustment: -1.00 pt")).toBeVisible();
    await expect(page).toHaveURL(/question=2/);

    await page.getByRole("button", { name: "Previous question" }).press("Enter");
    await expect(page.getByLabel("Question", { exact: true })).toHaveValue("1");
    await expect(page.getByRole("heading", { level: 2, name: "Question 1" })).toBeVisible();
    await expect(page.getByText("Good work overall.", { exact: true })).toBeVisible();
  });

  test("overview navigation scrolls the focused question into view in the stacked layout", async ({
    page,
  }) => {
    // Below the lg breakpoint the detail panel stacks below the full-height
    // PDF pane; the focus movement must be visible, not land off-screen.
    await page.setViewportSize({ width: 400, height: 800 });
    await mockLearnerExamApis(page);
    await page.goto("/learner/courses/c1/exams/11");
    await expect(page.getByRole("heading", { name: "Midterm" })).toBeVisible();

    const heading = page.getByRole("heading", { level: 2, name: "Question 2" });
    await page
      .getByRole("button", { name: "View details for Question 2" })
      .press("Enter");
    await expect(heading).toBeFocused();
    await expect(heading).toBeInViewport();
  });

  test("project attempt accordion, annotation jump, and regrade dispute", async ({ page }) => {
    await mockLearnerProjectApis(page);
    await page.goto("/learner/courses/c1/code-projects/7");
    await expect(page.getByRole("heading", { name: "Build a parser" })).toBeVisible();

    const attempt = page.getByRole("button", { name: /Attempt 1/ });
    await expect(attempt).toHaveAttribute("aria-expanded", "false");
    await attempt.press("Enter");
    await expect(attempt).toHaveAttribute("aria-expanded", "true");
    await expect(page.getByText("Source & annotations")).toBeVisible();

    const jump = page.getByRole("button", { name: /^Jump to annotation at solution\.py/ });
    await jump.press("Enter");
    await expect(jump).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator(".source-viewer mark").first()).toBeVisible();

    // The annotated source fragment itself is keyboard focusable and exposes
    // the same annotation body as its description/tooltip.
    const mark = page.locator('.source-viewer mark[tabindex="0"]').first();
    await mark.focus();
    await expect(mark).toBeFocused();
    const describedBy = await mark.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    await expect(page.locator(`#${describedBy}`)).toContainText("Nice start.");
    await page.keyboard.press("Escape");
    await expect(jump).toHaveAttribute("aria-pressed", "false");

    const dispute = page.getByRole("button", { name: "Request a regrade" }).first();
    await dispute.press("Enter");
    const reason = page.getByLabel(/Why should this grade be reviewed/);
    await expect(reason).toBeFocused();
    await reason.pressSequentially("Please recheck this result.");
    await page.getByRole("button", { name: "Submit request" }).press("Enter");
    await expect(page.getByText("Pending").first()).toBeVisible();
    await expect(page.getByText("Please recheck this result.")).toBeVisible();
  });
});
