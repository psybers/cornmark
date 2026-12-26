import { expect, test } from "@playwright/test";

import { mockQuizGradingApis } from "./mocks/quizGrading";

/**
 * Browser keyboard evidence for paginated quiz navigation (TESTING.md
 * high-risk list: "paginated quiz navigation"). Fully API-mocked.
 *
 * The quiz grading workspace paginates attempts with MatrixPagination;
 * the controls are native buttons, so the meaningful browser evidence
 * is: keyboard activation pages forward and backward, the page status
 * text updates accessibly, focus moves predictably to an enabled paging
 * control at boundaries, the boundary states disable correctly, and typing
 * in the URL-backed search input does not steal focus on each keystroke.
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

    // Search-parameter navigation is not a new page: the shared pagination
    // control keeps focus on a predictable enabled button. At the last-page
    // boundary Next is disabled, so focus moves to Previous.
    const prev = page.getByRole("button", { name: "← Previous" });
    await expect(prev).toBeFocused();
    await expect(page.getByRole("button", { name: "Next →" })).toBeDisabled();

    // Previous pages back by keyboard; at the first-page boundary it is
    // disabled and focus moves to Next.
    await page.keyboard.press("Enter");
    await expect(page.getByText("Page 1 of 2 (55 submissions)")).toBeVisible();
    await expect(page.getByRole("button", { name: "← Previous" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Next →" })).toBeFocused();

    // URL-backed table search remains keyboard-operable across every
    // keystroke rather than surrendering focus to the shell on each
    // search-parameter navigation.
    const search = page.getByLabel("Search student");
    await search.focus();
    await page.keyboard.type("Learner 5");
    await expect(search).toBeFocused();
    await expect(search).toHaveValue("Learner 5");
  });
});
