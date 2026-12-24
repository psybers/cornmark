import { expect, test, type Page } from "@playwright/test";

import {
  PNG_1PX,
  TEMPLATE_OUTLINE,
  mockBaseStaffApis,
} from "./mocks/templateEditor";

/**
 * Browser keyboard-contract evidence for the multiple-choice option
 * regions editor on the answer-groups page (issue #603, A11Y-19 —
 * previously covered only in jsdom). Fully API-mocked: the config and
 * run endpoints are intercepted, and the region-preview image is a
 * static PNG; nothing reaches a backend.
 *
 * Same shared contract as the template editor (lib/regionKeyboard.tsx),
 * plus the option editor's reorder controls.
 */

const CONFIG = {
  configured: true,
  revision: 1,
  answer_kind: "multiple_choice",
  options: ["A", "B"],
  option_regions: [
    { rect: [0.1, 0.1, 0.12, 0.08] },
    { rect: [0.3, 0.1, 0.12, 0.08] },
  ],
  allow_multiple: false,
  case_policy: "fold",
};

async function mockAnswerGroupsApis(page: Page) {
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
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/outline\/$/, (route) =>
    route.fulfill({ json: { ...TEMPLATE_OUTLINE, supports_answer_groups: true } }),
  );
  await page.route(
    /\/api\/v1\/courses\/c1\/assignments\/7\/answer-questions\/901\/config\/$/,
    (route) => route.fulfill({ json: CONFIG }),
  );
  await page.route(
    /\/api\/v1\/courses\/c1\/assignments\/7\/answer-questions\/901\/runs\/$/,
    (route) => route.fulfill({ json: { results: [] } }),
  );
  await page.route(
    /\/api\/v1\/courses\/c1\/assignments\/7\/answer-questions\/901\/region-preview\/$/,
    (route) => route.fulfill({ contentType: "image/png", body: PNG_1PX }),
  );
}

async function activeElementInfo(page: Page) {
  return page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    if (!el) return null;
    return {
      tag: el.tagName,
      roleDescription: el.getAttribute("aria-roledescription"),
      label: el.getAttribute("aria-label"),
      text: el.textContent?.trim().slice(0, 60) ?? "",
    };
  });
}

test.describe("option regions editor keyboard contract", () => {
  test("add, arrows, shift+arrows, delete focus, escape focus, reorder", async ({
    page,
  }) => {
    await mockAnswerGroupsApis(page);
    await page.goto("/courses/c1/exams/7/answer-groups");

    // Expand the answer-configuration disclosure; the editor renders
    // once the multiple-choice config loads.
    await page.getByText("Answer configuration").click();
    const boxes = page.locator('[aria-roledescription="editable region"]');
    await expect(boxes).toHaveCount(2);

    // Visible instructions carry the same shared contract text.
    await expect(
      page.getByText(/Keyboard: Tab to a region, then use arrow keys to move it/),
    ).toBeVisible();

    // Existing regions expose coordinate-bearing accessible names with
    // positional identity ("option 1"/"option 2").
    await expect(boxes.nth(0)).toHaveAttribute(
      "aria-label",
      /Option region A, option 1, x 0\.100, y 0\.100, width 0\.120, height 0\.080/,
    );

    // Add region: creates a focused, immediately editable region — the
    // third position, label #3 (no option letter configured for it).
    await page.getByRole("button", { name: "Add region" }).click();
    await expect(boxes).toHaveCount(3);
    const focused = await activeElementInfo(page);
    expect(focused?.roleDescription).toBe("editable region");
    expect(focused?.label ?? "").toMatch(/Option region #3, option 3,/);
    await expect(
      page.getByText(/Option region #3 created — /).first(),
    ).toBeAttached();

    // Arrows move one step; Shift+arrows resize — same contract as the
    // template editor, reflected in the numeric inputs.
    await page.keyboard.press("ArrowRight");
    await expect(async () => {
      const info = await activeElementInfo(page);
      expect(info?.label ?? "").toMatch(/x 0\.135/);
    }).toPass();
    await expect(page.getByLabel("X (0–1) option #3")).toHaveValue("0.135");
    await page.keyboard.press("Shift+ArrowDown");
    await expect(async () => {
      const info = await activeElementInfo(page);
      expect(info?.label ?? "").toMatch(/height 0\.085/);
    }).toPass();

    // Escape moves focus to the editor's Add region button.
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "Add region" })).toBeFocused();

    // Delete removes the focused region and focus moves to the survivor
    // shifting into its position — never the document body. A fourth
    // region is created and immediately deleted: the survivor at its
    // position is the previously added region #3.
    await page.getByRole("button", { name: "Add region" }).click();
    expect((await activeElementInfo(page))?.roleDescription).toBe("editable region");
    await expect(boxes).toHaveCount(4);
    await page.keyboard.press("Delete");
    await expect(boxes).toHaveCount(3);
    await expect(
      page.getByText(/Option region #4 removed\./).first(),
    ).toBeAttached();
    const afterDelete = await activeElementInfo(page);
    expect(afterDelete?.roleDescription).toBe("editable region");
    expect(afterDelete?.label ?? "").toMatch(/Option region #3, option 3,/);

    // Reorder is keyboard-operable through the order list's labelled
    // buttons, with a positional announcement.
    await page.getByRole("button", { name: "Move option B earlier" }).click();
    await expect(
      page.getByText(/moved earlier — now first of 3\./).first(),
    ).toBeAttached();
    // Array order maps to option order: the moved region is now option 1.
    await expect(boxes.nth(0)).toHaveAttribute(
      "aria-label",
      /option 1, x 0\.300, y 0\.100/,
    );

    // Deleting the last remaining regions lands focus on the Add button.
    await page.getByRole("button", { name: "Remove option region B" }).click();
    await page.getByRole("button", { name: "Remove option region A" }).click();
    await page.getByRole("button", { name: /Remove option region/ }).click();
    await expect(boxes).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Add region" })).toBeFocused();
  });
});
