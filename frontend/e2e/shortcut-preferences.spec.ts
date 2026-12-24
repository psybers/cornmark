import { expect, test } from "@playwright/test";

import { mockGradingWorkspaceApis } from "./mocks/gradingWorkspace";

/**
 * Browser evidence for the WCAG 2.1.4 character-key-shortcut turn-off
 * preference (issue #604, ADA-PLAN A11Y-06). Fully API-mocked: the
 * preference is controlled through the mocked /auth/me/ response, and
 * every workspace read/write is intercepted — nothing touches shared
 * state.
 *
 * Contract under test:
 *  - Preference ON (default): bare z / ? / rubric digits act in the
 *    grading workspace.
 *  - Preference OFF: those keys go inert, while out-of-scope keys
 *    (arrows, modifier saves) keep working; the shortcut-help dialog —
 *    opened through its visible button, since "?" itself is inert —
 *    shows the turned-off sync copy and marks the character keys.
 */

const GRADING_URL = "/courses/c1/assignments/7/grading/11?question=2";

async function waitForWorkspace(page: import("@playwright/test").Page) {
  await expect(
    page.getByRole("heading", { name: /Grading — Stu Dent/ }),
  ).toBeVisible();
  await expect(page.getByRole("checkbox").first()).toBeVisible();
}

test.describe("keyboard shortcut turn-off preference", () => {
  test("with the preference enabled, z/?/digits act in the grading workspace", async ({
    page,
  }) => {
    await mockGradingWorkspaceApis(page, { keyboardShortcutsEnabled: true });
    await page.goto(GRADING_URL);
    await waitForWorkspace(page);

    // "?" opens the shortcut help dialog.
    await page.keyboard.press("?");
    const help = page.getByRole("dialog", { name: "Keyboard shortcuts" });
    await expect(help).toBeVisible();
    // No turned-off copy while the preference is on.
    await expect(help.getByText(/turned off in your Settings/)).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(help).toHaveCount(0);

    // "z" advances to the next ungraded submission (Amy Poe has no
    // graded questions in the queue fixture).
    await page.keyboard.press("z");
    await expect(
      page.getByRole("heading", { name: /Grading — Amy Poe/ }),
    ).toBeVisible();

    // Digit "1" toggles the first rubric item of the current question.
    await expect(page.getByRole("checkbox").first()).toBeVisible();
    const firstItem = page.getByRole("checkbox").first();
    const before = await firstItem.isChecked();
    await page.keyboard.press("1");
    if (before) {
      await expect(firstItem).not.toBeChecked();
    } else {
      await expect(firstItem).toBeChecked();
    }
  });

  test("with the preference disabled, character keys go inert while arrows still work", async ({
    page,
  }) => {
    await mockGradingWorkspaceApis(page, { keyboardShortcutsEnabled: false });
    await page.goto(GRADING_URL);
    await waitForWorkspace(page);

    // "?" is inert: no dialog opens.
    await page.keyboard.press("?");
    await expect(
      page.getByRole("dialog", { name: "Keyboard shortcuts" }),
    ).toHaveCount(0);

    // "z" is inert: the workspace stays on Stu Dent.
    await page.keyboard.press("z");
    await expect(
      page.getByRole("heading", { name: /Grading — Stu Dent/ }),
    ).toBeVisible();

    // Rubric digit "1" is inert: the first item does not toggle. Focus
    // rests on the document body here, so the keydown reaches the
    // workspace handler path exactly as it would for a keyboard user
    // scanning the page.
    const firstItem = page.getByRole("checkbox").first();
    const before = await firstItem.isChecked();
    await page.keyboard.press("1");
    expect(await firstItem.isChecked()).toBe(before);

    // ArrowRight is a non-printable key outside WCAG 2.1.4 scope: it
    // still moves to the next queue submission.
    await page.keyboard.press("ArrowRight");
    await expect(
      page.getByRole("heading", { name: /Grading — Amy Poe/ }),
    ).toBeVisible();

    // The visible Shortcuts button remains the documented path to the
    // help dialog, and the dialog carries the turned-off sync copy.
    await page.getByRole("button", { name: /^Shortcuts/ }).click();
    const help = page.getByRole("dialog", { name: "Keyboard shortcuts" });
    await expect(help).toBeVisible();
    await expect(
      help.getByText(/Single-character shortcuts are turned off in your Settings/),
    ).toBeVisible();
    await expect(
      help.getByText(/Arrow keys, PageUp\/PageDown, and modifier shortcuts still work/),
    ).toBeVisible();
    // Character-key entries are individually marked inactive.
    await expect(help.getByText(/\(turned off in Settings\)/).first()).toBeVisible();
  });

  test("settings round-trip: unchecking the preference PATCHes and confirms", async ({
    page,
  }) => {
    await mockGradingWorkspaceApis(page, { keyboardShortcutsEnabled: true });
    const patchSeen = page.waitForRequest(
      (req) => req.method() === "PATCH" && req.url().includes("/api/v1/auth/me/"),
    );
    await page.goto("/settings");
    const toggle = page.getByRole("checkbox", {
      name: /Enable single-character keyboard shortcuts/i,
    });
    await expect(toggle).toBeChecked();
    await toggle.uncheck();
    await page.getByRole("button", { name: "Save preference" }).click();
    const req = await patchSeen;
    const body = req.postDataJSON() as { keyboard_shortcuts_enabled?: boolean };
    expect(body.keyboard_shortcuts_enabled).toBe(false);
  });
});
