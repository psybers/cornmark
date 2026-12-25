import { expect, test } from "@playwright/test";

import {
  LONG_UNBROKEN_ANSWER,
  LONG_UNBROKEN_FILENAME,
  LONG_UNBROKEN_REGEX,
  LONG_UNBROKEN_STUDENT_NAME,
  LONG_UNBROKEN_TITLE,
  mockQuizQuestionGradingApis,
} from "./mocks/quizGrading";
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
    const heading = page.getByRole("heading", { name: LONG_UNBROKEN_TITLE });
    await expect(heading).toBeVisible();
    await expectWithinViewport(page, heading, "long unbroken question heading");
    await expect(page.getByText(LONG_UNBROKEN_ANSWER)).toBeVisible();
    await expect(page.getByText(LONG_UNBROKEN_STUDENT_NAME)).toBeVisible();
    // The correct-answer frame renders the long unbroken regex key.
    await expect(page.getByText(LONG_UNBROKEN_REGEX)).toBeVisible();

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

    // Reverse then forward sequential tabbing after the text-spacing
    // override proves the controls remain keyboard-reachable in the
    // inflated layout without relying on direct programmatic focus.
    await page.keyboard.press("Shift+Tab");
    await expect(nextQuestion).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(nextUngraded).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(previous).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(nextUngraded).toBeFocused();

    // Keyboard activation still reaches the student-navigation action in
    // the narrow layout.
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("button", { name: "Hide grade editor" }),
    ).toBeVisible();
  });

  test("production-shaped file-upload groups wrap long filenames at 320px", async ({
    page,
  }) => {
    await page.setViewportSize(REFLOW_VIEWPORT);
    await mockQuizQuestionGradingApis(page);
    await page.goto("/courses/c1/quizzes/7/grading/14");

    await expect(
      page.getByRole("heading", { name: /File upload/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("link", { name: LONG_UNBROKEN_FILENAME }),
    ).toBeVisible();
    await expectNoDocumentOverflow(page, "file-upload quiz grading route");

    await applyTextSpacingOverride(page);
    await expectNoDocumentOverflow(
      page,
      "file-upload quiz grading route with text-spacing override",
    );
  });

});
