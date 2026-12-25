import { expect, test } from "@playwright/test";

import { scanAxeWcagAA } from "./axe-helper";
import {
  mockBaseLearnerApis,
  mockLearnerCourseworkApis,
  mockLearnerExamApis,
  mockLearnerPdfApis,
  mockLearnerProjectApis,
  mockLearnerQuizApis,
  quizAttempt,
  RELEASED_QUIZ_ATTEMPT,
} from "./mocks/learner";

/**
 * axe-core WCAG A/AA scans of representative learner surfaces — the learner
 * half of the ADA-PLAN regression strategy. They intentionally reuse the
 * exact enforcement helper and policy of axe-scans.spec.ts: serious/critical
 * fail, moderate/minor are attached/tracked, and pdf.js text-layer contrast
 * remains the only documented false-positive exclusion.
 *
 * These are scans of distinct real component trees and states, not workflow
 * re-tests; keyboard behavioral evidence lives in learner-keyboard.spec.ts.
 */

test.describe("learner axe WCAG A/AA scans", () => {
  test("coursework list", async ({ page }, info) => {
    await mockLearnerCourseworkApis(page);
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Your courses" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Deadlines and next actions" })).toBeVisible();
    await expect(page.getByRole("list", { name: "Cross-course deadlines and next actions" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Currently open" })).toBeVisible();
    await expect(page.getByRole("link", { name: /Start quiz|Resubmit assignment|View grade/ }).first()).toBeVisible();
    await scanAxeWcagAA(page, "learner-coursework", info);
  });

  test("assignment initial upload", async ({ page }, info) => {
    await mockLearnerPdfApis(page, { emptyUpload: true, gradeReleased: false });
    await page.goto("/learner/courses/c1/assignments/7");
    await expect(page.getByRole("heading", { name: "Lab report" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Choose PDF" })).toBeVisible();
    await expect(page.getByText("No submissions yet")).toBeVisible();
    await scanAxeWcagAA(page, "learner-assignment-upload", info);
  });

  test("assignment page selection and released review", async ({ page }, info) => {
    await mockLearnerPdfApis(page);
    await page.goto("/learner/courses/c1/assignments/7");
    await expect(page.getByRole("heading", { name: "Page selections" })).toBeVisible();
    await expect(page.getByRole("button", { name: /Page 1 —/ })).toBeVisible();
    // Strong render signal: the real pdf.js thumbnail canvas exists before
    // scanning, so this is not just the pre-pdf skeleton state.
    await expect(page.locator(".react-pdf__Page canvas").first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "Your grades" })).toBeVisible();
    await expect(page.getByText("Pending").first()).toBeVisible();
    await scanAxeWcagAA(page, "learner-assignment-selection-review", info, {
      suppressions: [
        {
          rule: "color-contrast",
          selector: "span[data-thumb-page-badge]",
          reason:
            "Page-number badges sit on a semi-transparent slate-900 overlay directly above " +
            "arbitrary learner-scanned PDF thumbnail content, so no programmatic contrast " +
            "ratio is determinable — this is the audit's documented inherently indeterminate " +
            "document-content case, not a product colour token. The badge text is white on a " +
            "70%-opaque near-black scrim, which the audit visually verified as the correct " +
            "treatment for legibility over unknown document scans.",
        },
      ],
    });
  });

  test("quiz start screen", async ({ page }, info) => {
    await mockLearnerQuizApis(page, { attempt: null });
    await page.goto("/learner/courses/c1/quizzes/5");
    await expect(page.getByRole("heading", { name: "Quiz 1" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Start quiz" })).toBeVisible();
    await scanAxeWcagAA(page, "learner-quiz-start", info);
  });

  test("quiz in progress with paginated navigation", async ({ page }, info) => {
    await mockLearnerQuizApis(page, {
      attempt: quizAttempt(),
      paginated: true,
    });
    await page.goto("/learner/courses/c1/quizzes/5");
    await expect(page.getByText("Page 1 of 3")).toBeVisible();
    await expect(page.getByRole("textbox", { name: "Define osmosis" })).toBeVisible();
    await scanAxeWcagAA(page, "learner-quiz-in-progress", info);
  });

  test("timed quiz in progress", async ({ page }, info) => {
    await mockLearnerQuizApis(page, {
      timed: true,
      attempt: quizAttempt({
        started_at: new Date(Date.now() - 5 * 60_000).toISOString(),
        auto_submit_at: new Date(Date.now() + 25 * 60_000).toISOString(),
      }),
    });
    await page.goto("/learner/courses/c1/quizzes/5");
    // The genuinely timed state: the countdown is running and answer
    // controls are editable.
    await expect(page.getByText(/time remaining/i).first()).toBeVisible();
    await expect(page.getByRole("textbox", { name: "Define osmosis" })).toBeVisible();
    await scanAxeWcagAA(page, "learner-quiz-timed", info);
  });

  test("quiz submitted review", async ({ page }, info) => {
    await mockLearnerQuizApis(page, { attempt: RELEASED_QUIZ_ATTEMPT });
    await page.goto("/learner/courses/c1/quizzes/5");
    await expect(page.getByText(/Score 9\.00 \/ 10\.00 pts/)).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Request a regrade" }).first(),
    ).toBeVisible();
    await scanAxeWcagAA(page, "learner-quiz-submitted-review", info);
  });

  test("quiz regrade dispute form", async ({ page }, info) => {
    await mockLearnerQuizApis(page, { attempt: RELEASED_QUIZ_ATTEMPT });
    await page.goto("/learner/courses/c1/quizzes/5");
    await page
      .getByRole("button", { name: "Request a regrade" })
      .first()
      .click();
    await expect(
      page.getByLabel(/Why should this grade be reviewed/),
    ).toBeFocused();
    await scanAxeWcagAA(page, "learner-regrade-dispute-form", info);
  });

  test("exam released review", async ({ page }, info) => {
    await mockLearnerExamApis(page);
    await page.goto("/learner/courses/c1/exams/11");
    await expect(page.getByRole("heading", { name: "Midterm" })).toBeVisible();
    await expect(page.getByLabel("Question", { exact: true })).toBeVisible();
    // The real PDF page must finish rendering before scanning: canvas
    // existence alone is transient, and scanning mid-render can make axe
    // report spurious overlap indeterminacy for the toolbar/transcript.
    // Selecting the question first renders at 100%, then auto-frames its
    // region and re-renders at the fitted zoom. Wait for that zoom commit
    // and then for the region overlay, which is emitted only from the
    // render-success path for the current zoom.
    await expect(page.locator(".react-pdf__Page canvas").first()).toBeVisible();
    const zoomPercent = page
      .getByRole("toolbar", { name: "PDF controls" })
      .getByText(/^\d+%$/);
    await expect(zoomPercent).not.toHaveText("100%");
    await expect(page.getByTestId("region-rect").first()).toBeVisible();
    // The text transcript is inside a native details disclosure; open it so
    // both representations are part of the scanned exposed state.
    await page.locator("summary", { hasText: "Text transcript of the PDF" }).click();
    await expect(page.getByText(/Question one handwritten answer/)).toBeVisible();
    await scanAxeWcagAA(page, "learner-exam-review", info, {
      configure: (builder) =>
        // Same verified pdf.js transparent-selection-layer false positive as
        // the staff grading workspace; scoped only to that layer. The
        // canvas-adjacent glyph zoom/navigation controls are covered by the
        // shared harness's exact-button suppressions; no broader section-level
        // suppression is needed here.
        builder.exclude(".react-pdf__Page__textContent"),
    });
  });

  test("code project attempt review", async ({ page }, info) => {
    await mockLearnerProjectApis(page);
    await page.goto("/learner/courses/c1/code-projects/7");
    await expect(page.getByRole("heading", { name: "Build a parser" })).toBeVisible();
    await page.getByRole("button", { name: /Attempt 1/ }).click();
    await expect(page.getByRole("heading", { name: "Source & annotations" })).toBeVisible();
    await expect(page.getByText("Nice start.")).toBeVisible();
    // Prism highlighting is asynchronous; wait for real token markup so the
    // scan cannot race it and scan only unhighlighted plaintext.
    await expect(
      page.locator(".source-viewer .token.keyword", { hasText: "def" }).first(),
    ).toBeVisible();
    await scanAxeWcagAA(page, "learner-project-attempt", info);
  });

  test("learner settings", async ({ page }, info) => {
    await mockBaseLearnerApis(page);
    await page.goto("/learner/settings");
    await expect(
      page.getByRole("heading", { level: 1, name: "Settings" }),
    ).toBeVisible();
    await expect(
      page.getByRole("checkbox", { name: /Enable single-character keyboard shortcuts/i }),
    ).toBeVisible();
    // Reach the current notification-preference surface, including the
    // opt-in deadline reminder/digest controls merged into main.
    await expect(
      page.getByRole("checkbox", { name: /Deadline reminders/ }),
    ).toBeVisible();
    await expect(page.getByRole("radio", { name: /Off/ })).toBeChecked();
    await scanAxeWcagAA(page, "learner-settings", info);
  });

  test("learner help index and student article", async ({ page }, info) => {
    await mockBaseLearnerApis(page);
    await page.goto("/help");
    await expect(page.getByRole("heading", { level: 1, name: "Help" })).toBeVisible();
    // The signed-in learner default is the student article set, which is
    // meaningfully different from the staff set covered in axe-scans.spec.
    await expect(page.getByRole("button", { name: "Student" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await scanAxeWcagAA(page, "learner-help-index", info);

    await page.goto("/help/quizzes-learner?role=student");
    await expect(
      page.getByRole("heading", { level: 1, name: /Quizzes for students/ }),
    ).toBeVisible();
    await scanAxeWcagAA(page, "learner-help-article", info);
  });
});
