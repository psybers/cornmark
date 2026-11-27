import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 4 outline-editor walkthrough against a live seeded demo backend
 * (P04-GATE browser evidence). Requires the demo dataset seeded with
 * CORNMARK_DEMO_MODE=1 — it contains "Exam 1 - Written" in Biology 101
 * with points_possible = 100.00.
 *
 * Covers the PLAN.md Phase 4 gate UI flow: build a nested outline through
 * the real UI, verify derived parent totals and the completion/mismatch
 * banner, prove the tree survives a reload, exercise reparent/reorder via
 * the keyboard-accessible button alternatives, preview subtree deletion,
 * and confirm TAs get a read-only view.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/outline-workflow.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};
const TA = { email: "ta@demo.cornmark.com", password: "cornmark-demo" };

async function login(page: Page, user: { email: string; password: string }) {
  await page.goto("/login");
  await page.getByLabel("Email address").fill(user.email);
  await page.getByLabel("Password").fill(user.password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL("/");
}

async function csrf(page: Page): Promise<string> {
  const res = await page.request.get("/api/v1/auth/csrf/");
  return ((await res.json()) as { csrf_token: string }).csrf_token;
}

async function apiPost(
  page: Page,
  url: string,
  data: Record<string, unknown>,
): Promise<{ status: () => number; json: () => Promise<unknown> }> {
  return page.request.post(url, {
    data,
    headers: { "X-CSRFToken": await csrf(page) },
  });
}

async function demoCourseAndAssignment(page: Page) {
  const coursesRes = await page.request.get("/api/v1/courses/");
  expect(coursesRes.status()).toBe(200);
  const courses = (await coursesRes.json()).results as { id: number; name: string }[];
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
  expect(assignment, "seeded Exam 1 - Written assignment").toBeTruthy();
  return { courseId: course!.id, assignmentId: assignment!.id };
}

/**
 * The <li> row for a question title. Titles render in a span inside the
 * row; `xpath=ancestor::li[1]` picks the *nearest* li so ancestor rows
 * (which contain descendant titles in their text) are not matched.
 */
function row(page: Page, title: string) {
  return page
    .getByText(title, { exact: true })
    .locator("xpath=ancestor::li[1]");
}

/** The control cluster (first direct div) inside a row's <li>. */
function controls(page: Page, title: string) {
  return row(page, title).locator(":scope > div").first();
}

/** The completion banner — dnd-kit renders its own empty role=status live region. */
function banner(page: Page) {
  return page.locator('div[role="status"]').filter({ hasText: /\S/ });
}

test.describe("outline editor workflow", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("instructor builds, edits, reparents, and deletes a nested outline", async ({
    page,
  }) => {
    await login(page, INSTRUCTOR);
    const { courseId, assignmentId } = await demoCourseAndAssignment(page);
    const outlineUrl = `/courses/${courseId}/assignments/${assignmentId}/outline`;

    // Reach the editor through the course exams page, like an instructor would.
    await page.goto(`/courses/${courseId}/exams`);
    await page
      .getByRole("row", { name: /Exam 1 - Written/ })
      .getByRole("link", { name: "Outline" })
      .click();
    await expect(page).toHaveURL(outlineUrl);

    // Empty outline: completion banner names the blocker.
    await expect(banner(page)).toContainText(
      "Add at least one leaf question",
    );

    // Create a top-level node and rename it.
    await page.getByRole("button", { name: "+ Add question" }).click();
    await expect(page.getByText("New question")).toBeVisible();
    await controls(page, "New question")
      .getByRole("button", { name: "Edit" })
      .click();
    await page.getByLabel("Title for New question").fill("Section A");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("Section A")).toBeVisible();

    // Two leaf children with points 40 + 60 = LMS maximum 100.
    for (const [title, points] of [
      ["Question 1", "40"],
      ["Question 2", "60"],
    ] as const) {
      await controls(page, "Section A")
        .getByRole("button", { name: "+ Child" })
        .click();
      await expect(page.getByText("New question")).toBeVisible();
      await controls(page, "New question")
        .getByRole("button", { name: "Edit" })
        .click();
      await page.getByLabel("Title for New question").fill(title);
      await page.getByLabel("Points for New question").fill(points);
      await page.getByRole("button", { name: "Save" }).click();
      await expect(page.getByText(title)).toBeVisible();
    }

    // Derived parent total + completion banner.
    await expect(controls(page, "Section A")).toContainText("total 100");
    await expect(banner(page)).toContainText("Outline complete");
    await expect(banner(page)).toContainText("100");

    // The nested outline survives a reload (gate criterion).
    await page.reload();
    await expect(page.getByText("Section A")).toBeVisible();
    await expect(page.getByText("Question 1")).toBeVisible();
    await expect(page.getByText("Question 2")).toBeVisible();
    await expect(controls(page, "Section A")).toContainText("total 100");
    // DOM nesting proves the parent/child relationship persisted.
    await expect(
      row(page, "Section A").locator("li", { hasText: "Question 2" }),
    ).toBeVisible();

    // Reparent via the button alternative: outdent Question 2 to top
    // level, then indent it back under Section A.
    await page.getByRole("button", { name: "Outdent Question 2" }).click();
    await expect(
      row(page, "Section A").locator("li", { hasText: "Question 2" }),
    ).toHaveCount(0);
    await page
      .getByRole("button", { name: "Indent Question 2 under previous sibling" })
      .click();
    await expect(
      row(page, "Section A").locator("li", { hasText: "Question 2" }),
    ).toBeVisible();

    // Reorder siblings via buttons: move Question 2 above Question 1.
    await page.getByRole("button", { name: "Move Question 2 up" }).click();
    await expect(row(page, "Section A").locator("ul li").first()).toContainText(
      "Question 2",
    );
    await page.getByRole("button", { name: "Move Question 2 down" }).click();
    await expect(row(page, "Section A").locator("ul li").first()).toContainText(
      "Question 1",
    );

    // LMS-total mismatch is visible in the completion banner.
    await controls(page, "Question 2")
      .getByRole("button", { name: "Edit" })
      .click();
    await page.getByLabel("Points for Question 2").fill("50");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(banner(page)).toContainText("does not match");
    await expect(banner(page)).toContainText("90");

    // Phase 4 gate: a mismatched outline cannot be published — the
    // server rejects and the alert surfaces the reason.
    await page
      .getByRole("button", { name: "Publish grading setup" })
      .click();
    await expect(page.locator('[role="alert"]')).toContainText(
      /Cannot publish|does not match/i,
    );

    // Restore the matching total.
    await controls(page, "Question 2")
      .getByRole("button", { name: "Edit" })
      .click();
    await page.getByLabel("Points for Question 2").fill("60");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(banner(page)).toContainText("Outline complete");

    // Phase 7 readiness guard: additive leaves need at least one rubric
    // item before grading setup can publish. Seed one item per leaf via
    // the API (rubric editing itself is covered by rubric-workflow).
    const outlineRes = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/`,
    );
    expect(outlineRes.status()).toBe(200);
    const outline = (await outlineRes.json()) as {
      questions: { id: number; parent_id: number | null }[];
    };
    const parentIds = new Set(
      outline.questions.map((q) => q.parent_id).filter((id) => id !== null),
    );
    for (const leaf of outline.questions.filter((q) => !parentIds.has(q.id))) {
      const res = await apiPost(
        page,
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/${leaf.id}/rubric/entries/`,
        { kind: "item", title: "Core answer", points: "10.00" },
      );
      expect(res.status(), `rubric item for question ${leaf.id}`).toBe(201);
    }

    // Publishing a valid outline locks the draft until unpublish.
    await page
      .getByRole("button", { name: "Publish grading setup" })
      .click();
    await expect(page.getByText(/Grading setup published/)).toBeVisible();
    await expect(page.getByText(/unpublish to edit/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Edit" })).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "+ Add question" }),
    ).toHaveCount(0);
    await page
      .getByRole("button", { name: "Unpublish grading setup" })
      .click();
    await expect(
      controls(page, "Section A").getByRole("button", { name: "Edit" }),
    ).toBeVisible();

    // Leaf deletion with inline preview.
    await page.getByRole("button", { name: "+ Add question" }).click();
    await page.getByRole("button", { name: "Delete New question" }).click();
    await expect(page.getByText("Delete?")).toBeVisible();
    await page.getByRole("button", { name: "Confirm" }).click();
    await expect(page.getByText("New question")).toHaveCount(0);

    // Subtree deletion preview names the descendant count.
    await page.getByRole("button", { name: "Delete Section A" }).click();
    await expect(page.getByText("Delete and its 2 descendant(s)?")).toBeVisible();
    await page.getByRole("button", { name: "Confirm" }).click();
    await expect(page.getByText("Section A")).toHaveCount(0);
    await expect(banner(page)).toContainText(
      "Add at least one leaf question",
    );
  });

  test("TA sees a read-only outline", async ({ page, browser }) => {
    await login(page, TA);
    // Discover ids with the TA session (members may read).
    const { courseId, assignmentId } = await demoCourseAndAssignment(page);

    // Seed one question through the API as the instructor (TAs cannot
    // mutate), using a separate browser context so sessions stay clean.
    const instructorContext = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    try {
      const instructorPage = await instructorContext.newPage();
      await login(instructorPage, INSTRUCTOR);
      const csrfRes = await instructorPage.request.get("/api/v1/auth/csrf/");
      const { csrf_token } = (await csrfRes.json()) as { csrf_token: string };
      const createRes = await instructorPage.request.post(
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/`,
        {
          headers: {
            "X-CSRFToken": csrf_token,
            "Content-Type": "application/json",
          },
          data: { title: "TA-visible question", points: "5.00" },
        },
      );
      expect(createRes.status()).toBe(201);
    } finally {
      await instructorContext.close();
    }

    await page.goto(`/courses/${courseId}/assignments/${assignmentId}/outline`);
    await expect(page.getByText("TA-visible question")).toBeVisible();
    await expect(page.getByText(/read-only/)).toBeVisible();
    await expect(page.getByRole("button", { name: "+ Add question" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Edit" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Delete/ })).toHaveCount(0);
  });
});
