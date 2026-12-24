import { expect, test } from "@playwright/test";

import { mockQuizGradingApis } from "./mocks/quizGrading";

/**
 * Browser keyboard evidence for paginated quiz navigation (TESTING.md
 * high-risk list: "paginated quiz navigation"). Fully API-mocked.
 *
 * The quiz grading workspace paginates attempts with MatrixPagination;
 * the controls are native buttons, so the meaningful browser evidence
 * is: keyboard activation pages forward and backward, the page status
 * text updates accessibly, the control the user activated stays
 * usable/focused (no focus loss on re-render), and the boundary states
 * disable correctly.
 */

test.describe("quiz grading pagination keyboard navigation", () => {
  test("next/previous page controls are keyboard-operable with predictable focus", async ({
    page,
  }) => {
    await mockQuizGradingApis(page, { attemptCount: 55 });
    await page.goto("/courses/c1/quizzes/7/grading");

    // 55 attempts over a page size of 50: two pages.
    await expect(page.getByText("Page 1 of 2 (55 submissions)")).toBeVisible();
    await expect(page.getByText("Learner 1").first()).toBeVisible();

    // Activate Next with the keyboard alone: focus the button and press
    // Enter — no pointer anywhere in the flow.
    const next = page.getByRole("button", { name: "Next →" });
    await next.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Page 2 of 2 (55 submissions)")).toBeVisible();
    // Page 2 shows the overflow rows only.
    await expect(page.getByText("Learner 55").first()).toBeVisible();

    // Focus is never lost to the document body: paging updates the URL
    // search params, which is an SPA navigation, and the shell's
    // documented route-change behavior moves focus to the main
    // landmark so keyboard/screen-reader users start at the new page
    // content with the top-of-content scroll position.
    const focusedId = await page.evaluate(() =>
      document.activeElement?.id,
    );
    expect(focusedId).toBe("main-content");

    // The boundary state: on the last page Next is disabled, and
    // Previous pages back by keyboard.
    await expect(page.getByRole("button", { name: "Next →" })).toBeDisabled();
    const prev = page.getByRole("button", { name: "← Previous" });
    await prev.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Page 1 of 2 (55 submissions)")).toBeVisible();
    await expect(page.getByRole("button", { name: "← Previous" })).toBeDisabled();
  });
});
