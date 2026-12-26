import { expect, test } from "@playwright/test";

test("app shell renders with accessible landmarks", async ({ page }) => {
  await page.goto("/");
  // "/" shows the marketing landing to anonymous sessions (a live
  // backend answers getMe with 401) and the signed-in "Welcome"
  // overview when the session probe fails (backend-less dev server).
  await expect(
    page
      .getByRole("heading", {
        name: "Grade exams, quizzes, and code projects without the spreadsheet gymnastics",
      })
      .or(page.getByRole("heading", { name: "Welcome to CornMark" }))
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "CornMark", exact: true })
  ).toBeVisible();
  await expect(page.getByRole("main")).toBeVisible();
});

test("deep link renders the SPA shell", async ({ page }) => {
  await page.goto("/courses/42/bogus");
  await expect(
    page.getByRole("heading", { name: "Page not found" })
  ).toBeVisible();
});

test("skip link is keyboard reachable", async ({ page }) => {
  await page.goto("/");
  const skipLink = page.getByRole("link", { name: "Skip to main content" });
  await expect(skipLink).toBeAttached();
  await page.keyboard.press("Tab");
  await expect(skipLink).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("main")).toBeFocused();
});
