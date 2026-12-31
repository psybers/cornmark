import { expect, test, type Page } from "@playwright/test";

import { mockGradingWorkspaceApis } from "./mocks/gradingWorkspace";
import { mockMatrixApis } from "./mocks/gradingMatrix";
import { mockBaseStaffApis } from "./mocks/templateEditor";

/**
 * Browser keyboard evidence for two ADA-PLAN high-risk interactions
 * (TESTING.md "keyboard-only browser tests" layer), fully API-mocked:
 *
 *  1. PDF viewer page/zoom/pan — the grading workspace viewer is
 *     focusable and pans with arrows (Shift for large steps), zooms
 *     with +/-, resets with Home; viewer-focused PageUp/PageDown pan
 *     vertically instead of changing the PDF page, while the same keys
 *     at workspace level step pages. Handled keys must not leak to the
 *     workspace shortcuts (ArrowRight must not advance the submission
 *     while the viewer is panning).
 *  2. Scroll-container keyboard access (A11Y-20) — an overflowing
 *     scroll region enters the tab order and scrolls by keyboard.
 */

const GRADING_URL = "/courses/c1/exams/7/grading/11?question=2";

async function panOf(page: Page): Promise<[number, number]> {
  return page.evaluate(() => {
    const el = document.querySelector('[data-testid="pdf-transform"]');
    const m = /translate\(([-+\deE.]+)px(?:,\s*([-+\deE.]+)px)?\)/.exec(
      el?.getAttribute("style") ?? "",
    );
    return m ? [Number(m[1]), Number(m[2] ?? 0)] : [NaN, NaN];
  });
}

test.describe("PDF viewer keyboard operation", () => {
  test("workspace keys page, viewer keys pan/zoom/reset without leaking", async ({
    page,
  }) => {
    await mockGradingWorkspaceApis(page);
    await page.goto(GRADING_URL);
    await expect(
      page.getByRole("heading", { name: /Grading — Stu Dent/ }),
    ).toBeVisible();
    // pdf.js really renders the two-page fixture in the browser.
    const pageInput = page.getByLabel("Page number");
    await expect(pageInput).toHaveValue("1");
    await expect(page.getByText("/ 2")).toBeVisible();

    // Workspace level: PageDown/PageUp step the PDF page.
    await page.keyboard.press("PageDown");
    await expect(pageInput).toHaveValue("2");
    await page.keyboard.press("PageUp");
    await expect(pageInput).toHaveValue("1");

    // Focus the viewer viewport itself: it is a labelled, focusable
    // group — the documented keyboard interaction target.
    const viewport = page.getByTestId("pdf-viewport");
    await expect(viewport).toHaveAttribute("role", "group");
    await viewport.focus();

    // Zoom with +: the toolbar's live percentage readout increases.
    const zoom = page
      .getByRole("toolbar", { name: "PDF controls" })
      .getByText(/^\d+%$/);
    const zoomBefore = await zoom.textContent();
    await page.keyboard.press("+");
    await expect(zoom).not.toHaveText(zoomBefore ?? "");
    // Zoom back out with -.
    await page.keyboard.press("-");
    await expect(zoom).toHaveText(zoomBefore ?? "");

    // Arrows pan: small steps plain, large steps with Shift. The pan
    // offset is the translate() of the page transform element. Wait for
    // the post-navigation refit to settle into a measurable transform.
    await expect(async () => {
      const [xs] = await panOf(page);
      expect(Number.isNaN(xs)).toBe(false);
    }).toPass();
    const [x0] = await panOf(page);
    await page.keyboard.press("ArrowRight");
    await expect(async () => {
      const [x1] = await panOf(page);
      expect(x1).toBeCloseTo(x0 - 40, 0);
    }).toPass();
    // Shift+ArrowRight pans a large step (200px) — and crucially does
    // NOT leak to the workspace's ArrowRight = next-submission
    // shortcut: the heading must stay on Stu Dent throughout.
    const [x1] = await panOf(page);
    await page.keyboard.press("Shift+ArrowRight");
    await expect(async () => {
      const [x2] = await panOf(page);
      expect(x2).toBeCloseTo(x1 - 200, 0);
    }).toPass();
    await expect(
      page.getByRole("heading", { name: /Grading — Stu Dent/ }),
    ).toBeVisible();

    // Viewer-focused PageDown pans vertically — it does not change the
    // PDF page (that is the unfocused workspace-level behavior).
    const [, yBefore] = await panOf(page);
    await page.keyboard.press("PageDown");
    await expect(async () => {
      const [, y1] = await panOf(page);
      expect(y1).toBeCloseTo(yBefore - 200, 0);
    }).toPass();
    await expect(pageInput).toHaveValue("1");

    // Home resets the pan offset to the page origin.
    await page.keyboard.press("Home");
    await expect(async () => {
      const [xh, yh] = await panOf(page);
      expect(xh).toBeCloseTo(0, 0);
      expect(yh).toBeCloseTo(0, 0);
    }).toPass();
  });
});


test.describe("PDF viewer toolbar zoom", () => {
  test("zoom in keeps stepping after zooming out across cached buffer scales", async ({ page }) => {
    await mockGradingWorkspaceApis(page);
    await page.goto(GRADING_URL);
    await expect(
      page.getByRole("heading", { name: /Grading — Stu Dent/ }),
    ).toBeVisible();
    await expect(page.getByTestId("pdf-viewport")).toHaveAttribute(
      "data-render-complete",
      "true",
    );

    const zoom = page
      .getByRole("toolbar", { name: "PDF controls" })
      .getByText(/^\d+%$/);
    const zoomIn = page.getByRole("button", { name: "Zoom in" });
    const zoomOut = page.getByRole("button", { name: "Zoom out" });
    const frontCanvasWidth = () =>
      page.evaluate(() => {
        const front = [...document.querySelectorAll(".react-pdf__Page")]
          .find((el) => !el.classList.contains("hidden"));
        return front?.querySelector("canvas")?.getBoundingClientRect().width;
      });
    await expect(zoom).toHaveText("100%");
    const initialWidth = await frontCanvasWidth();
    expect(initialWidth).toBeGreaterThan(0);
    const widthError = async (expected: number) =>
      Math.abs((await frontCanvasWidth())! - expected);

    await zoomOut.click();
    await expect(zoom).toHaveText("75%");
    await page.waitForTimeout(300);
    await zoomOut.click();
    await expect(zoom).toHaveText("50%");
    await page.waitForTimeout(300);

    await zoomIn.click();
    await expect(zoom).toHaveText("75%");
    await expect.poll(() => widthError(initialWidth! * 0.75)).toBeLessThan(1);
    await zoomIn.click();
    await expect(zoom).toHaveText("100%");
    await expect.poll(() => widthError(initialWidth!)).toBeLessThan(1);
  });
});

test.describe("server-backed matrix pagination keyboard navigation", () => {
  test("keeps focus on an enabled paging control across query navigation", async ({ page }) => {
    await mockMatrixApis(page, { dense: true });
    await page.goto("/courses/c1/exams/7/grading-matrix");

    const next = page.getByRole("button", { name: "Next →" });
    const previous = page.getByRole("button", { name: "← Previous" });
    await next.focus();
    await page.keyboard.press("Enter");

    await expect(page.getByText("Learner 51").first()).toBeVisible();
    await expect(page.getByText("Page 2 of 2 (60 submissions)")).toBeVisible();
    await expect(next).toBeDisabled();
    await expect(previous).toBeFocused();

    await page.keyboard.press("Enter");
    await expect(page.getByText("Learner 01").first()).toBeVisible();
    await expect(page.getByText("Page 1 of 2 (60 submissions)")).toBeVisible();
    await expect(previous).toBeDisabled();
    await expect(next).toBeFocused();
  });
});

test.describe("scroll-container keyboard access", () => {
  test.use({ viewport: { width: 640, height: 500 } });

  test("an overflowing matrix scroll region is focusable and scrolls by keyboard", async ({
    page,
  }) => {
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
    // Twelve question columns guarantee horizontal overflow at the
    // narrow viewport — the genuinely two-dimensional content A11Y-20
    // targets.
    const questions = Array.from({ length: 12 }, (_, i) => ({
      id: 100 + i,
      title: `Part ${String.fromCharCode(65 + i)}`,
      points: "5.00",
    }));
    const cells: Record<string, string> = {};
    for (const q of questions) cells[String(q.id)] = "ungraded";
    await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/matrix\/(\?.*)?$/, (route) =>
      route.fulfill({
        json: {
          count: 1,
          page: 1,
          page_size: 50,
          supports_answer_groups: false,
          active_claimant_names: { "100": ["Tessa Assistant"] },
          questions,
          summary: {
            leaf_question_count: 12,
            eligible: 1,
            missing: 0,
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
              first_ungraded_question_id: 100,
              cells,
              cell_scores: {},
            },
          ],
        },
      }),
    );
    await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/grading\/progress\/$/, (route) =>
      route.fulfill({
        json: {
          refreshed_at: "2026-01-03T00:00:00Z",
          leaf_question_count: 12,
          eligible_version_count: 1,
          total_cells: 12,
          draft_count: 0,
          graded_count: 0,
          ungraded_count: 12,
          percent_graded: "0.00",
          per_question: [],
          submissions: { eligible: 1, missing: 0, excluded: 0 },
        },
      }),
    );

    await page.goto("/courses/c1/exams/7/grading-matrix");
    const region = page.getByRole("region", { name: "Grading matrix table" });
    await expect(region).toBeVisible();
    // Overflowing content puts the region in the tab order.
    await expect(region).toHaveAttribute("tabindex", "0");

    // Keyboard scrolling: focus the region and arrow right — the
    // clipped columns become reachable without a pointer.
    await region.focus();
    const before = await region.evaluate((el) => el.scrollLeft);
    await page.keyboard.press("ArrowRight");
    await expect(async () => {
      const after = await region.evaluate((el) => el.scrollLeft);
      expect(after).toBeGreaterThan(before);
    }).toPass();

    await region.evaluate((el) => {
      el.scrollLeft = 160;
    });
    const claimOcclusion = await page.evaluate(() => {
      const badge = [...document.querySelectorAll("thead span")]
        .filter((el) => el.textContent?.includes("Tessa Assistant currently grading"))
        .at(-1);
      const mask = document.querySelector("thead tr th[scope='row']");
      const rowHeader = document.querySelector("tbody th");
      if (!(badge instanceof HTMLElement) || !(mask instanceof HTMLElement) || !(rowHeader instanceof HTMLElement)) {
        throw new Error("claim strip fixture elements missing");
      }
      const badgeBox = badge.getBoundingClientRect();
      const rowHeaderBox = rowHeader.getBoundingClientRect();
      const x = Math.min(rowHeaderBox.right - 8, badgeBox.right - 8);
      const y = badgeBox.top + badgeBox.height / 2;
      const hit = document.elementFromPoint(x, y);
      return {
        badgeLeft: badgeBox.left,
        badgeRight: badgeBox.right,
        studentLeft: rowHeaderBox.left,
        studentRight: rowHeaderBox.right,
        hitInsideMask: hit !== null && mask.contains(hit),
      };
    });
    expect(claimOcclusion.badgeLeft).toBeLessThan(claimOcclusion.studentRight);
    expect(claimOcclusion.badgeRight).toBeGreaterThan(claimOcclusion.studentLeft);
    expect(claimOcclusion.hitInsideMask).toBe(true);

    const positions = await region.evaluate((el) => {
      const regionBox = el.getBoundingClientRect();
      const rowHeaderBox = el.querySelector("tbody th")!.getBoundingClientRect();
      return { regionLeft: regionBox.left, rowHeaderLeft: rowHeaderBox.left };
    });
    expect(Math.abs(positions.rowHeaderLeft - positions.regionLeft)).toBeLessThan(2);

    await page.getByLabel("Question").selectOption("111");
    await page.getByRole("button", { name: "Jump to question" }).click();
    const targetHeader = page.locator("#matrix-question-111");
    await expect(targetHeader).toBeFocused();
    await expect(async () => {
      const geometry = await region.evaluate((el) => {
        const regionBox = el.getBoundingClientRect();
        const targetBox = el.querySelector("#matrix-question-111")!.getBoundingClientRect();
        return {
          regionLeft: regionBox.left,
          regionRight: regionBox.right,
          targetLeft: targetBox.left,
        };
      });
      expect(geometry.targetLeft).toBeGreaterThan(geometry.regionLeft + 150);
      expect(geometry.targetLeft).toBeLessThan(geometry.regionRight);
    }).toPass();

    await page.keyboard.press("Tab");
    await expect(
      page.getByRole("button", {
        name: "Part L score, not sorted. Activate to sort ascending",
      }),
    ).toBeFocused();
    await page.keyboard.press("Tab");
    const targetAction = page.getByRole("button", { name: "Grade next ungraded for Part L" });
    await expect(targetAction).toBeFocused();
    const actionGeometry = await region.evaluate((el) => {
      const regionBox = el.getBoundingClientRect();
      const actionBox = el
        .querySelector('#matrix-question-111 button[aria-label="Grade next ungraded for Part L"]')!
        .getBoundingClientRect();
      return { regionLeft: regionBox.left, actionLeft: actionBox.left };
    });
    expect(actionGeometry.actionLeft).toBeGreaterThanOrEqual(actionGeometry.regionLeft + 150);
  });
});
