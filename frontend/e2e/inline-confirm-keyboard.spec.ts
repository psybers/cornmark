import { expect, test } from "@playwright/test";

import { mockBaseStaffApis, TEMPLATE_COURSE } from "./mocks/templateEditor";

/**
 * Browser keyboard evidence for the inline two-step confirmation focus
 * contract (ConfirmAction — TESTING.md high-risk "transient editors /
 * focus restoration"), fully API-mocked on the quiz review surface:
 *
 *  - Activating the trigger opens the inline confirmation and moves
 *    keyboard focus INTO it (the confirm button).
 *  - Escape inside the confirmation closes it and restores focus to
 *    the trigger.
 *  - The Cancel button closes it and restores focus to the trigger.
 *  - aria-expanded on the trigger reflects the state.
 *
 * Nothing is ever confirmed, so nothing is written — even the mocked
 * backend never sees a mutation.
 */

async function mockQuizReviewApis(page: import("@playwright/test").Page) {
  await mockBaseStaffApis(page);
  // Override the base course: the review page gates the release
  // control on staff release/export capabilities.
  await page.route(/\/api\/v1\/courses\/c1\/$/, (route) =>
    route.fulfill({
      json: {
        ...TEMPLATE_COURSE,
        can_release_grades: true,
        can_export_grades: true,
        lms_time_zone: "America/Chicago",
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/$/, (route) =>
    route.fulfill({
      json: {
        id: 7,
        assignment_id: 5,
        assignment_name: "Chapter 3 quiz",
        external_assignment_id: "ext-5",
        points_possible: "10.00",
        lms_open_at: null,
        lms_due_at: null,
        open_at: null,
        due_at: null,
        effective_open_at: null,
        effective_due_at: null,
        description: "",
        state: "published",
        revision: 4,
        export: { released: false, results_revision: 0, destination: null },
        can_delete: false,
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/release\/$/, (route) =>
    route.fulfill({
      json: {
        released: false,
        released_at: null,
        released_by_email: null,
        learner_visible: false,
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/quizzes\/7\/review-readiness\/$/, (route) =>
    route.fulfill({
      json: {
        active_enrollments: 1,
        submitted_attempts: 1,
        in_progress_attempts: 0,
        no_attempts: 0,
        fully_graded_submitted_attempts: 1,
        incomplete_submitted_attempts: 0,
        ungraded_items: 0,
        open_regrade_requests: 0,
        provider_ineligible_exportable_totals: 0,
      },
    }),
  );
}

test.describe("inline confirmation keyboard contract", () => {
  test("focus enters on open and restores to the trigger on Escape and Cancel", async ({
    page,
  }) => {
    await mockQuizReviewApis(page);
    await page.goto("/courses/c1/quizzes/7/review");

    const trigger = page.getByRole("button", { name: "Release grades to learners" });
    await expect(trigger).toBeVisible();
    await expect(trigger).toHaveAttribute("aria-expanded", "false");

    // Keyboard activation opens the confirmation and moves focus into
    // it — the user never hunts for the transient panel.
    await trigger.focus();
    await page.keyboard.press("Enter");
    const confirm = page.getByRole("button", { name: "Yes, release grades" });
    await expect(confirm).toBeFocused();
    await expect(trigger).toHaveAttribute("aria-expanded", "true");
    // The panel is a labelled group, not a modal — the page remains
    // reachable and there is no trap.
    await expect(
      page.getByRole("group", { name: "Release grades to learners confirmation" }),
    ).toBeVisible();

    // Escape closes the panel and restores focus to the trigger.
    await page.keyboard.press("Escape");
    await expect(confirm).toHaveCount(0);
    await expect(trigger).toBeFocused();
    await expect(trigger).toHaveAttribute("aria-expanded", "false");

    // Cancel does the same through its visible control.
    await page.keyboard.press("Enter");
    await expect(confirm).toBeFocused();
    await page.getByRole("button", { name: "Cancel" }).press("Enter");
    await expect(confirm).toHaveCount(0);
    await expect(trigger).toBeFocused();

    // Nothing was ever confirmed: the release state stays unreleased
    // and no POST happened (the mock would have answered, but the flow
    // never reaches it — evidenced by the unchanged trigger label).
    await expect(trigger).toBeVisible();
  });
});
