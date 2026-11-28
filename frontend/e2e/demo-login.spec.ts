import { expect, test } from "@playwright/test";

/**
 * React↔Django login/logout verification against a live seeded demo
 * backend (Phase 1 gate evidence). Skipped unless CORNMARK_E2E_LIVE=1 is
 * set and a demo backend is serving on CORNMARK_API_ORIGIN (default
 * http://localhost:8000) with `seed_demo` data present.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/demo-login.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const USERS = [
  { email: "instructor@demo.cornmark.com", role: "instructor" },
  { email: "ta@demo.cornmark.com", role: "ta" },
  { email: "blake.student@demo.cornmark.com", role: "learner" },
] as const;

test.describe("demo login/logout against live Django", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  for (const user of USERS) {
    test(`${user.role} can log in and out through the React UI`, async ({ page }) => {
      await page.goto("/login");
      await page.getByLabel("Email address").fill(user.email);
      await page.getByLabel("Password").fill("cornmark-demo");
      await page.getByRole("button", { name: "Log in" }).click();

      // Successful login navigates home and the account menu shows
      // logout (the navbar no longer displays the user's name).
      await expect(page).toHaveURL("/");
      await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();

      // The Django session is real: /api/v1/auth/me/ resolves through the
      // Vite proxy using the browser's cookies.
      const me = await page.request.get("/api/v1/auth/me/");
      expect(me.status()).toBe(200);
      expect((await me.json()).email).toBe(user.email);

      await page.getByRole("button", { name: "Log out" }).click();
      await expect(page).toHaveURL("/login");
      await expect(page.getByRole("link", { name: "Log in" })).toBeVisible();

      // Session revoked server-side, not just hidden in the UI.
      const after = await page.request.get("/api/v1/auth/me/");
      expect(after.status()).toBe(401);
    });
  }

  test("invalid credentials show an error and stay on /login", async ({ page }) => {
    await page.goto("/login");
    await page.getByLabel("Email address").fill("instructor@demo.cornmark.com");
    await page.getByLabel("Password").fill("wrong-password");
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(page).toHaveURL("/login");
  });
});
