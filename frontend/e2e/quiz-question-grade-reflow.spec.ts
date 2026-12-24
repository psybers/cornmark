import { expect, test } from "@playwright/test";

import { mockQuizQuestionGradingApis } from "./mocks/quizGrading";
import {
  applyTextSpacingOverride,
  expectNoDocumentOverflow,
  expectWithinViewport,
  REFLOW_VIEWPORT,
} from "./reflow-helpers";

/**
 * WCAG 1.4.10/1.4.12 regression coverage for the densest question-level
 * quiz grading navigation state: both neighbors, "Next ungraded", and
 * the shortcut-help button. Fully API-mocked; no live/demo backend state
 * is required or mutated.
 */

test.describe("quiz question grading reflow", () => {
  test("navigation controls wrap and remain visible/focusable at 320px", async ({
    page,
  }) => {
    await page.setViewportSize(REFLOW_VIEWPORT);
    await mockQuizQuestionGradingApis(page);
    await page.goto("/courses/c1/quizzes/7/grading/12");

    const nav = page.getByRole("navigation", { name: "Question navigation" });
    await expect(nav).toBeVisible();
    await expect(
      page.getByRole("heading", {
        name: "Compare osmosis and diffusion in a selectively permeable membrane",
      }),
    ).toBeVisible();

    const previous = page.getByRole("link", { name: /← Define osmosis/ });
    const nextUngraded = page.getByRole("button", { name: "Next ungraded" });
    const nextQuestion = page.getByRole("link", {
      name: /Explain water potential using precise biological terminology →/,
    });
    const shortcuts = page.getByRole("button", { name: "Shortcuts (?)" });
    const controls = [previous, nextUngraded, nextQuestion, shortcuts];

    for (const control of controls) {
      await expect(control).toBeVisible();
      await expectWithinViewport(page, control, "question navigation control");
    }
    await expectNoDocumentOverflow(page, "question-level quiz grading navigation");

    // The navigation preserves logical focus order through its native
    // controls: previous question, student action, next question, help.
    await previous.focus();
    await expect(previous).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(nextUngraded).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(nextQuestion).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(shortcuts).toBeFocused();

    await applyTextSpacingOverride(page);
    await expectNoDocumentOverflow(
      page,
      "question-level quiz grading navigation with text-spacing override",
    );
    for (const control of controls) {
      await expect(control).toBeVisible();
      await expectWithinViewport(
        page,
        control,
        "question navigation control with text-spacing override",
      );
    }

    // Keyboard activation still reaches the student-navigation action in
    // the narrow layout.
    await nextUngraded.focus();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("button", { name: "Hide grade editor" }),
    ).toBeVisible();
  });
});
