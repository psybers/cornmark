import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 19 regrade-request walkthrough against a live seeded demo backend.
 * Requires CORNMARK_E2E_LIVE=1 plus `reset_demo`/`seed_demo` data: the demo
 * learner (blake.student@demo.cornmark.com) has an approved roster link in
 * Biology 202, a released two-question exam grade, and the staff queue on
 * the assignment review page resolves it.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/regrade-requests.spec.ts --workers=1
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const LEARNER = {
  email: "blake.student@demo.cornmark.com",
  password: "cornmark-demo",
};
const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};

async function login(page: Page, user: { email: string; password: string }) {
  // Live specs share one IP; retry once if the login throttle is warm.
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.goto("/login");
    await page.getByLabel("Email address").fill(user.email);
    await page.getByLabel("Password").fill(user.password);
    await page.getByRole("button", { name: "Log in" }).click();
    try {
      await expect(page).toHaveURL("/", { timeout: 5_000 });
      return;
    } catch {
      if (attempt === 1) throw new Error("login failed (throttled?)");
      await page.waitForTimeout(65_000);
    }
  }
}

async function logout(page: Page) {
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page).toHaveURL("/login");
}

test.describe("exam regrade request workflow", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("learner dispute is adjusted by staff and shown back to the learner", async ({
    page,
  }) => {
    // Three sequential logins plus the review UI share this budget when the
    // throttle retry path is exercised.
    test.setTimeout(240_000);

    // --- Learner files the dispute on the seeded released exam. ---
    await login(page, LEARNER);
    // The learner home page lists approved courses as tabs; the selected
    // tab's panel shows that course's coursework inline.
    await page.getByRole("tab", { name: "Biology 202" }).click();
    await expect(page).toHaveURL(/\?course=\d+$/);

    const releasedSection = page.locator("section", {
      has: page.getByRole("heading", { name: "Grades released" }),
    });
    const examCard = releasedSection
      .locator("li")
      .filter({ hasText: "Exam 2 - Written" });
    await examCard.getByRole("link", { name: "View grade" }).click();
    await expect(page).toHaveURL(/\/learner\/courses\/\d+\/exams\/\d+/);
    await expect(
      page.getByRole("heading", { name: "Exam 2 - Written" }),
    ).toBeVisible();

    // The first applicable seeded question has a persisted grade to dispute.
    await page.getByRole("button", { name: "Request a regrade" }).click();
    await page
      .getByLabel(/Why should this grade be reviewed/)
      .fill("The setup rubric item should have earned more credit.");
    await page.getByRole("button", { name: "Submit request" }).click();
    await expect(
      page.getByText("Pending", { exact: true }).first(),
    ).toBeVisible();
    await logout(page);

    // --- Staff resolves the pending request as adjusted on Review. ---
    await login(page, INSTRUCTOR);
    const coursesRes = await page.request.get("/api/v1/courses/");
    expect(coursesRes.status()).toBe(200);
    const courses = (await coursesRes.json()).results as {
      id: number;
      name: string;
    }[];
    const course = courses.find((c) => c.name.includes("Biology 202"));
    expect(course, "seeded Biology 202 course").toBeTruthy();

    const assignmentsRes = await page.request.get(
      `/api/v1/courses/${course!.id}/assignments/`,
    );
    expect(assignmentsRes.status()).toBe(200);
    const assignments = (await assignmentsRes.json()).results as {
      id: number;
      name: string;
    }[];
    const assignment = assignments.find((a) => a.name === "Exam 2 - Written");
    expect(assignment, "seeded exam assignment").toBeTruthy();

    await page.goto(
      `/courses/${course!.id}/assignments/${assignment!.id}/review`,
    );
    const requestsSection = page.locator("section", {
      has: page.getByRole("heading", { name: "Regrade requests" }),
    });
    await expect(
      requestsSection.getByRole("heading", { name: "Regrade requests" }),
    ).toBeVisible();

    const requestRow = requestsSection
      .getByRole("button")
      .filter({ hasText: "Blake Student" })
      .filter({ hasText: "Question 1 - Setup" });
    await requestRow.click();
    await expect(requestsSection.getByText("Student dispute")).toBeVisible();
    await expect(
      requestsSection.getByText(
        "The setup rubric item should have earned more credit.",
      ),
    ).toBeVisible();

    await requestsSection.getByRole("button", { name: "Resolve" }).click();
    await requestsSection.getByLabel("Outcome").selectOption("adjusted");
    await requestsSection.getByLabel("Point adjustment").fill("5.00");
    await requestsSection
      .getByLabel(/Resolution note/)
      .fill("Applied the additional setup rubric credit.");
    await requestsSection
      .getByRole("button", { name: "Resolve request" })
      .click();
    await expect(requestsSection.getByText("Adjusted").first()).toBeVisible();
    await expect(
      requestsSection.getByText(
        "Resolution note: Applied the additional setup rubric credit.",
      ),
    ).toBeVisible();
    await logout(page);

    // --- Learner sees the adjusted status and staff note. ---
    await login(page, LEARNER);
    await page.goto(
      `/learner/courses/${course!.id}/exams/${assignment!.id}`,
    );
    await expect(
      page.getByRole("heading", { name: "Exam 2 - Written" }),
    ).toBeVisible();
    const detailPanel = page.locator("#question-detail-panel");
    await expect(
      detailPanel.getByText("Adjusted", { exact: true }).first(),
    ).toBeVisible();
    await expect(
      detailPanel.getByText(/Applied the additional setup rubric credit/),
    ).toBeVisible();
  });
});
