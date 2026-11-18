import { expect, test } from "@playwright/test";

/**
 * Phase 3 uploaded-exam walkthrough against a live seeded demo backend
 * (P03-GATE browser evidence). Requires the demo dataset seeded with
 * GRADELY_DEMO_MODE=1 — it contains an uploaded-exam assignment
 * ("Exam 1 - Written" in Biology 101) with a template revision, two
 * READY scan batches, and four candidate packets.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 GRADELY_DEMO_MODE=1 uv run python manage.py seed_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && GRADELY_E2E_LIVE=1 pnpm exec playwright test e2e/exam-workflow.spec.ts
 */

const LIVE = Boolean(process.env.GRADELY_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.gradely.test",
  password: "gradely-demo",
};

test.describe("uploaded-exam verify-matches workflow", () => {
  test.skip(!LIVE, "requires GRADELY_E2E_LIVE=1 and a seeded demo backend");

  test("instructor reviews packets and confirms/excludes matches", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email address").fill(INSTRUCTOR.email);
    await page.getByLabel("Password").fill(INSTRUCTOR.password);
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page).toHaveURL("/");

    // Discover the seeded course/assignment ids through the real API.
    const coursesRes = await page.request.get("/api/v1/courses/");
    expect(coursesRes.status()).toBe(200);
    const courses = (await coursesRes.json()).results as {
      id: number;
      name: string;
    }[];
    const course = courses.find((c) => c.name.includes("Biology 101"));
    expect(course, "seeded Biology 101 course").toBeTruthy();

    const assignmentsRes = await page.request.get(
      `/api/v1/courses/${course!.id}/assignments/`,
    );
    expect(assignmentsRes.status()).toBe(200);
    const assignments = (await assignmentsRes.json()).results as {
      id: number;
      name: string;
    }[];
    const assignment = assignments.find((a) => a.name === "Exam 1 - Written");
    expect(assignment, "seeded uploaded-exam assignment").toBeTruthy();

    // Walk the UI: course page → exam template (batches) → Verify Matches.
    await page.goto(`/courses/${course!.id}`);
    await page
      .getByRole("row", { name: /Exam 1 - Written/ })
      .getByRole("link", { name: "Template" })
      .click();
    await expect(page).toHaveURL(
      `/courses/${course!.id}/assignments/${assignment!.id}/exam-template`,
    );

    // The template page lists both READY scan batches with packets.
    await expect(page.getByText("batch-a.pdf")).toBeVisible();
    await expect(page.getByText("batch-b.pdf")).toBeVisible();
    await expect(page.getByText(/2 packets, ready/).first()).toBeVisible();

    await page.getByRole("link", { name: "Verify matches →" }).click();
    await expect(page).toHaveURL(
      `/courses/${course!.id}/assignments/${assignment!.id}/verify-matches`,
    );

    // All four packets are candidates awaiting review. Packet indexes
    // restart per batch, so target cards by list position.
    await expect(
      page.getByText(/Verification incomplete — 4 of 4 packets still need review/),
    ).toBeVisible();
    const cards = page
      .locator("section")
      .filter({ has: page.getByRole("heading", { name: /Packet \d/ }) });
    await expect(cards).toHaveCount(4);

    // First packet (batch A, packet 1): review identity crops, then
    // confirm to a roster student.
    const packet1 = cards.nth(0);
    await packet1.getByRole("button", { name: "Show identity crops" }).click();
    await expect(
      packet1.getByRole("img", { name: /name crop/ }),
    ).toBeVisible();
    await expect(
      packet1.getByRole("img", { name: /id crop/ }),
    ).toBeVisible();

    await packet1.getByLabel("Search roster").fill("Blake");
    await packet1.getByRole("button", { name: "Search", exact: true }).click();
    await packet1
      .getByRole("listitem")
      .filter({ hasText: "Blake Student" })
      .getByRole("button", { name: "Confirm" })
      .click();
    await expect(
      packet1.locator("p", { hasText: "Matched to:" }),
    ).toContainText("Blake Student");

    // Second packet (batch A, packet 2): exclude with a recorded reason.
    const packet2 = cards.nth(1);
    await packet2
      .getByLabel("Exclusion reason")
      .fill("Duplicate scan of packet 1");
    await packet2.getByRole("button", { name: "Exclude", exact: true }).click();
    await expect(
      packet2.locator("p", { hasText: "Excluded:" }),
    ).toContainText("Duplicate scan of packet 1");

    // The verification rollup reflects both resolutions; two candidates
    // remain and the workflow is still incomplete.
    await expect(
      page.getByText(/2 of 4 packets still need review/),
    ).toBeVisible();
  });
});
