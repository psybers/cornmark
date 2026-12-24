import { expect, test } from "@playwright/test";

import {
  applyTextSpacingOverride,
  demoCourseAndExamVersion,
  demoProjectAttempt,
  expectNoDocumentOverflow,
  expectWithinViewport,
  mockDenseGradingWorkspace,
  REFLOW_VIEWPORT,
  reflowLogin,
} from "./reflow-helpers";

/**
 * WCAG reflow regression checks for the two workflows where the
 * accessibility probe measured document-level horizontal overflow.
 * Requires a live seeded demo backend (see narrow-viewport.spec.ts);
 * the test itself is read-only. API route mocks below only make the
 * rendered state dense enough to exercise every wrapping branch — they
 * do not write demo data.
 *
 * Run:
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/reflow-zoom.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);
const VIEWPORT = REFLOW_VIEWPORT;

test.describe("320px reflow regressions", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("grading workspace and code-project attempt detail stay reflowed", async ({ page }) => {
    test.setTimeout(180_000);
    await page.setViewportSize(VIEWPORT);
    await reflowLogin(page);
    const { courseId, assignmentId, versionId } = await demoCourseAndExamVersion(page);
    await mockDenseGradingWorkspace(page, versionId);

    await page.goto(`/courses/${courseId}/assignments/${assignmentId}/grading/${versionId}`);
    await expect(page.getByRole("heading", { name: /Grading —/ })).toBeVisible();
    await expect(page.getByRole("toolbar", { name: "PDF controls" })).toBeVisible();
    // These controls only appear together in the dense scan/page-selection
    // state, so their presence proves the regression fixture is active.
    await expect(page.getByLabel("Submission file")).toBeVisible();
    await expect(page.getByRole("switch", { name: "Ink: original" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Save view" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Page selections" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Answer groups" })).toBeVisible();
    // A11Y-18 regression: in the narrow stacked layout the PDF viewport
    // must have real height — the percentage-height chain is indefinite
    // without the lg shell, and the viewer collapsed to zero height
    // (canvas clipped invisible) before the viewport floor was added.
    const vpHeight = await page
      .getByTestId("pdf-viewport")
      .evaluate((el) => el.clientHeight);
    expect(
      vpHeight,
      `PDF viewport height ${vpHeight}px collapses in the narrow layout`,
    ).toBeGreaterThanOrEqual(300);
    await expectNoDocumentOverflow(page, "dense exam grading workspace");
    await expectWithinViewport(
      page,
      page.getByRole("toolbar", { name: "PDF controls" }),
      "PDF controls toolbar",
    );
    await applyTextSpacingOverride(page);
    await expectNoDocumentOverflow(page, "exam grading workspace with text-spacing overrides");

    const { projectId, attemptId } = await demoProjectAttempt(page, courseId);
    const attemptBase =
      `/api/v1/courses/${courseId}/code-projects/${projectId}/attempts/${attemptId}`;
    await page.route(`${attemptBase}/files/`, async (route) => {
      const text =
        "def add(left, right):\n" +
        "    return left + right\n\n" +
        "print(add(1, 2))\n";
      await route.fulfill({
        json: { files: [{ path: "src/main.py", size: text.length, text }] },
      });
    });
    await page.route(`${attemptBase}/annotations/`, async (route) => {
      if (route.request().method() === "GET") await route.fulfill({ json: [] });
      else await route.continue();
    });

    await page.goto(`/courses/${courseId}/code-projects/${projectId}/submissions/${attemptId}`);
    await expect(
      page.getByRole("heading", { name: /attempt \d+/ }),
    ).toBeVisible();
    await expect(page.getByRole("heading", { name: "Manual criteria" })).toBeVisible();
    await expectNoDocumentOverflow(page, "code-project attempt detail");

    const manualRegion = page.getByRole("region", { name: "Manual criteria table" });
    const manualTable = manualRegion.locator("table");
    const tableMetrics = await manualTable.evaluate((table) => ({
      scrollWidth: table.scrollWidth,
      width: table.getBoundingClientRect().width,
      wrapperWidth: table.parentElement?.clientWidth ?? 0,
    }));
    expect(
      tableMetrics.scrollWidth,
      "manual criteria table should stack rather than scroll at 320px",
    ).toBeLessThanOrEqual(tableMetrics.wrapperWidth + 1);
    // Because the stacked content fits, the A11Y-20 scroll region remains
    // inert rather than adding a useless keyboard stop.
    expect(
      await manualRegion.getAttribute("tabindex"),
      "manual criteria scroll region should be inert when stacked content fits",
    ).toBeNull();
    const regionMetrics = await manualRegion.evaluate((region) => ({
      scrollWidth: region.scrollWidth,
      clientWidth: region.clientWidth,
    }));
    expect(
      regionMetrics.scrollWidth,
      "manual criteria scroll region should not overflow horizontally in stacked mode",
    ).toBeLessThanOrEqual(regionMetrics.clientWidth + 1);

    await page.getByRole("button", { name: "Debug" }).click();
    const debugDialog = page.getByRole("dialog", { name: /Debug — attempt/ });
    await expect(debugDialog).toBeVisible();
    await expectWithinViewport(page, debugDialog, "debug dialog");
    await page.keyboard.press("Escape");
    await expect(debugDialog).toBeHidden();

    // Select a few characters in the mocked source file and confirm the
    // floating annotation editor stays inside the viewport and remains
    // Escape-dismissible at the narrow width.
    await page.evaluate(() => {
      const pre = document.querySelector("pre.source-viewer");
      if (!pre) throw new Error("source viewer missing");
      const walker = document.createTreeWalker(pre, NodeFilter.SHOW_TEXT);
      const first = walker.nextNode();
      if (!first || !first.textContent) throw new Error("source text missing");
      const range = document.createRange();
      range.setStart(first, 0);
      range.setEnd(first, Math.min(5, first.textContent.length));
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
      pre.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    });
    const editor = page.getByRole("dialog", { name: /^Annotating / });
    await expect(editor).toBeVisible();
    await expectWithinViewport(page, editor, "floating Markdown editor");
    await applyTextSpacingOverride(page);
    await expectNoDocumentOverflow(page, "code-project attempt with text-spacing overrides");
    await expectWithinViewport(
      page,
      editor,
      "floating Markdown editor with text-spacing overrides",
    );
    await page.keyboard.press("Escape");
    await expect(editor).toBeHidden();

    // 640 CSS px is the effective layout width of a 1280px-wide window at
    // 200% browser zoom (320px likewise represents the 400% worst case).
    // This does not replace manual zoom review, but guards the responsive
    // breakpoint behavior under the same narrow-layout constraint.
    await page.setViewportSize({ width: 640, height: VIEWPORT.height });
    await expectNoDocumentOverflow(
      page,
      "code-project attempt detail at 640px effective width",
    );
  });
});
