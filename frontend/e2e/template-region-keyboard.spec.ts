import { expect, test, type Page } from "@playwright/test";

import { mockTemplateApis } from "./mocks/templateEditor";

/**
 * Browser keyboard-contract evidence for the exam-template region
 * editor (issue #603, A11Y-03 — previously covered only in jsdom,
 * which has no layout, no real focus behavior, and no pdf.js).
 * Fully API-mocked: nothing reaches a backend.
 *
 * Contract under test (lib/regionKeyboard.tsx):
 *  - The Add region button creates a focused, immediately
 *    keyboard-editable region.
 *  - Arrow keys move the focused region one precise step;
 *    Shift+arrows resize the bottom-right corner; geometry clamps at
 *    page edges.
 *  - Delete removes the region and focus moves to the survivor (never
 *    the document body).
 *  - Escape moves focus to the Add region button.
 *  - Visible instructions document the contract; consequential changes
 *    are announced in the editor's polite live region.
 */

/** attributes of the focused element, for focus-placement assertions. */
async function activeElementInfo(page: Page) {
  return page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    if (!el) return null;
    return {
      tag: el.tagName,
      roleDescription: el.getAttribute("aria-roledescription"),
      label: el.getAttribute("aria-label"),
      regionId: el.getAttribute("data-region-id"),
      text: el.textContent?.trim().slice(0, 60) ?? "",
    };
  });
}

test.describe("template editor region keyboard contract", () => {
  test("add, arrows move, shift+arrows resize, clamping, delete focus, escape focus", async ({
    page,
  }) => {
    await mockTemplateApis(page);
    await page.goto("/courses/c1/exams/7/exam-template");

    // The seeded name region's numeric row is the ready signal.
    const nameRow = page.getByRole("listitem").filter({ hasText: "NAME region" });
    await expect(nameRow.getByLabel("X (0–1 of page width)")).toBeVisible();

    // The keyboard contract is documented in visible instructions.
    await expect(
      page.getByText(/Keyboard: Tab to a region, then use arrow keys to move it/),
    ).toBeVisible();
    await expect(
      page.getByText(/Escape to leave it \(focus moves to the Add region button\)/),
    ).toBeVisible();

    // One region box renders on the visible page (the name region on
    // page 1; the question region is on page 2). Its accessible name
    // carries identity and live coordinates.
    const boxes = page.locator('[aria-roledescription="editable region"]');
    await expect(boxes).toHaveCount(1);
    await expect(boxes.first()).toHaveAttribute(
      "aria-label",
      /NAME region on page 1, x 0\.100, y 0\.100, width 0\.500, height 0\.100/,
    );

    // Add region: creates a default-sized region, focused and
    // immediately keyboard-editable, announced in the live region.
    await page.getByRole("button", { name: "Add region" }).click();
    await expect(boxes).toHaveCount(2);
    const focused = await activeElementInfo(page);
    expect(focused?.roleDescription).toBe("editable region");
    expect(focused?.label ?? "").toMatch(
      /NAME region on page 1, x 0\.110, y 0\.110, width 0\.300, height 0\.150/,
    );
    await expect(
      page.getByText(/NAME region on page 1 created — x 0\.110/).first(),
    ).toBeAttached();

    // Arrow keys move precisely one step (0.005) per press — visible in
    // the accessible name AND the numeric x input of the region's row,
    // the non-spatial equivalent control.
    const newRegionRow = page
      .getByRole("listitem")
      .filter({ hasText: "NAME region" })
      .nth(1);
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowDown");
    await expect(async () => {
      const info = await activeElementInfo(page);
      expect(info?.label ?? "").toMatch(/x 0\.115, y 0\.115/);
    }).toPass();
    await expect(newRegionRow.getByLabel("X (0–1 of page width)")).toHaveValue("0.115");
    await expect(newRegionRow.getByLabel("Y (0–1 of page height)")).toHaveValue("0.115");
    // The settled move is announced (trailing-edge debounced, so the
    // final geometry — not a per-keystroke flood — is what appears).
    await expect(
      page.getByText(/NAME region on page 1 moved — x 0\.115, y 0\.115/).first(),
    ).toBeAttached();

    // Shift+arrows resize the bottom-right corner.
    await page.keyboard.press("Shift+ArrowRight");
    await page.keyboard.press("Shift+ArrowDown");
    await expect(async () => {
      const info = await activeElementInfo(page);
      expect(info?.label ?? "").toMatch(/width 0\.305, height 0\.155/);
    }).toPass();
    await expect(newRegionRow.getByLabel("Width (0–1)")).toHaveValue("0.305");
    await expect(
      page.getByText(/NAME region on page 1 resized — /).first(),
    ).toBeAttached();

    // Clamping: the region cannot move off the left/top page edge.
    for (let i = 0; i < 30; i += 1) await page.keyboard.press("ArrowLeft");
    for (let i = 0; i < 30; i += 1) await page.keyboard.press("ArrowUp");
    await expect(async () => {
      const info = await activeElementInfo(page);
      expect(info?.label ?? "").toMatch(/x 0\.000, y 0\.000/);
    }).toPass();
    // Nor resize past the right edge.
    for (let i = 0; i < 300; i += 1) await page.keyboard.press("Shift+ArrowRight");
    await expect(async () => {
      const info = await activeElementInfo(page);
      expect(info?.label ?? "").toMatch(/width 1\.000/);
    }).toPass();

    // Delete removes the focused region and focus moves to the
    // survivor shifting into its position — the question region, which
    // lives on page 2 and therefore focuses its numeric x input rather
    // than an on-canvas box. Focus never drops to the document body.
    await page.keyboard.press("Delete");
    await expect(boxes).toHaveCount(1);
    await expect(
      page.getByText(/NAME region on page 1 removed\./).first(),
    ).toBeAttached();
    const questionRow = page
      .getByRole("listitem")
      .filter({ hasText: "Question: Question 1" });
    await expect(questionRow.getByLabel("X (0–1 of page width)")).toBeFocused();

    // Escape on a region moves focus to the Add region button — the
    // documented stable landmark — never the document body.
    await page.getByRole("button", { name: "Add region" }).click();
    expect((await activeElementInfo(page))?.roleDescription).toBe("editable region");
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "Add region" })).toBeFocused();

    // Removing the last region also lands focus on the Add button.
    await page.getByRole("button", { name: "Add region" }).click();
    await page.keyboard.press("Delete");
    // Survivor is again the question row input; remove the visible name
    // region too via its own keyboard path: focus it first through Add.
    // (The contract assertion here: focus is never body.)
    const info = await activeElementInfo(page);
    expect(info?.tag).not.toBe("BODY");
  });
});
