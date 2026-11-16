import { expect, test } from "@playwright/test";

test("app shell renders with accessible landmarks", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Welcome to Gradely" })
  ).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Primary" })).toBeVisible();
  await expect(page.getByRole("main")).toBeVisible();
});

test("deep link renders the SPA shell", async ({ page }) => {
  await page.goto("/courses/42/exams");
  await expect(
    page.getByRole("heading", { name: "Page not found" })
  ).toBeVisible();
});

test("skip link is keyboard reachable", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("Tab");
  const skipLink = page.getByRole("link", { name: "Skip to main content" });
  await expect(skipLink).toBeFocused();
});
