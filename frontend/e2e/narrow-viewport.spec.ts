import { expect, test, type Page } from "@playwright/test";

/**
 * Narrow-viewport usability check (TESTING.md: core flows must remain
 * usable on small screens). Requires a live seeded demo backend, same
 * setup as review-export.spec.ts:
 *
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd backend && DJANGO_DEBUG=1 uv run celery -A config worker -Q sync,celery,extract --pool=threads --concurrency=1
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/narrow-viewport.spec.ts
 *
 * Logs in once as the demo instructor at a 375px-wide viewport and walks
 * every primary route, asserting the document never scrolls horizontally
 * (wide tables must scroll inside their own containers) and that each
 * page's main landmark and heading render.
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const VIEWPORT = { width: 375, height: 800 };

async function login(page: Page) {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.goto("/login");
    await page.getByLabel("Email address").fill("instructor@demo.cornmark.com");
    await page.getByLabel("Password").fill("cornmark-demo");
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

/** Document must not scroll horizontally at the narrow viewport. */
async function expectNoHorizontalOverflow(page: Page, route: string) {
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    innerWidth: window.innerWidth,
  }));
  expect(
    overflow.scrollWidth,
    `${route} overflows horizontally: scrollWidth ${overflow.scrollWidth} > innerWidth ${overflow.innerWidth}`,
  ).toBeLessThanOrEqual(overflow.innerWidth + 1);
}

test.describe("narrow viewport (375px) core flows", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("primary routes render without horizontal overflow", async ({ page }) => {
    test.setTimeout(240_000);
    await page.setViewportSize(VIEWPORT);
    await login(page);

    const coursesRes = await page.request.get("/api/v1/courses/");
    expect(coursesRes.status()).toBe(200);
    const courses = (await coursesRes.json()).results as {
      id: number;
      name: string;
    }[];
    const course = courses.find((c) => c.name.includes("Biology 202"));
    expect(course, "seeded Biology 202 course").toBeTruthy();
    const courseId = course!.id;

    const assignmentsRes = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/`,
    );
    expect(assignmentsRes.status()).toBe(200);
    const assignments = (await assignmentsRes.json()).results as {
      id: number;
      name: string;
    }[];
    const assignment = assignments.find((a) => a.name === "Midterm - Written");
    expect(assignment, "seeded Midterm - Written assignment").toBeTruthy();
    const assignmentId = assignment!.id;

    const base = `/courses/${courseId}/exams/${assignmentId}`;

    // The grading/PDF view needs a real submission version id.
    const apiBase = `/api/v1/courses/${courseId}/assignments/${assignmentId}`;
    const queueRes = await page.request.get(`${apiBase}/grading/queue/`);
    expect(queueRes.status()).toBe(200);
    const versions = ((await queueRes.json()) as {
      versions: { version_id: number }[];
    }).versions;
    expect(versions.length, "seeded grading queue").toBeGreaterThan(0);
    const versionId = versions[0].version_id;

    const routes = [
      "/",
      `/courses/${courseId}`,
      `/courses/${courseId}/exams`,
      `/courses/${courseId}/roster`,
      `${base}/outline`,
      `${base}/verify-matches`,
      `${base}/grading-matrix`,
      `${base}/review`,
      `${base}/exam-template`,
      `${base}/grading/${versionId}`,
    ];

    for (const route of routes) {
      await page.goto(route);
      await page.waitForLoadState("networkidle");
      // Each page renders a level-1 heading inside main.
      const main = page.getByRole("main");
      await expect(main, `${route} missing <main>`).toBeVisible();
      await expect(
        main.getByRole("heading", { level: 1 }),
        `${route} missing h1`,
      ).toBeVisible();
      await expectNoHorizontalOverflow(page, route);
    }

    // Login page is also a core entry point.
    await page.goto("/login");
    await expect(page.getByLabel("Email address")).toBeVisible();
    await expectNoHorizontalOverflow(page, "/login");
  });
});
