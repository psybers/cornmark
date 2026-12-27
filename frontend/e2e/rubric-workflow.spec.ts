import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 5 rubric-builder walkthrough against a live seeded demo backend
 * (P05-GATE browser evidence). Requires the demo dataset seeded with
 * CORNMARK_DEMO_MODE=1 — "Exam 1 - Written" in Biology 101 has
 * points_possible = 100.00.
 *
 * Covers the PLAN.md Phase 5 gate UI flow: grouped/standalone rubric
 * items retain order after reload, mode/sign mismatches fail validation,
 * incomplete leaves block publishing, rubric copying works through the
 * picker, valid configuration publishes, and unpublish restores editing.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/rubric-workflow.spec.ts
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

/** Seed leaf questions through the real API (instructor session). */
async function seedLeaves(
  page: Page,
  courseId: number,
  assignmentId: number,
  leaves: { title: string; points: string }[],
) {
  const csrfRes = await page.request.get("/api/v1/auth/csrf/");
  const { csrf_token } = (await csrfRes.json()) as { csrf_token: string };
  for (const leaf of leaves) {
    const res = await page.request.post(
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/`,
      {
        headers: {
          "X-CSRFToken": csrf_token,
          "Content-Type": "application/json",
        },
        data: { title: leaf.title, points: leaf.points },
      },
    );
    expect(res.status(), `seed ${leaf.title}`).toBe(201);
  }
}

/** The <li> row for a question title (nearest ancestor, like outline spec). */
function row(page: Page, title: string) {
  return page
    .getByText(title, { exact: true })
    .locator("xpath=ancestor::li[1]");
}

function rubricPanel(page: Page, questionTitle: string) {
  return page.getByRole("region", { name: `Rubric for ${questionTitle}` });
}

test.describe("rubric workflow", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("instructor builds, orders, copies, and publishes rubrics", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await login(page, INSTRUCTOR);
    const { courseId, assignmentId } = await demoCourseAndAssignment(page);
    const outlineUrl = `/courses/${courseId}/exams/${assignmentId}/outline`;

    // Two leaves summing to the LMS maximum (60 + 40 = 100).
    await seedLeaves(page, courseId, assignmentId, [
      { title: "Part A", points: "60.00" },
      { title: "Part B", points: "40.00" },
    ]);
    await page.goto(outlineUrl);
    await expect(page.getByText("Part A")).toBeVisible();
    await expect(page.getByText("Part B")).toBeVisible();

    // --- Build Part A's rubric: standalone item + group + grouped item ---
    await row(page, "Part A").getByRole("button", { name: "Rubric" }).click();
    const panelA = rubricPanel(page, "Part A");
    await expect(panelA).toBeVisible();
    await panelA.getByRole("button", { name: "+ Add item" }).click();
    await panelA.getByRole("button", { name: "+ Add group" }).click();
    await panelA.getByRole("button", { name: "+ Item in group" }).click();
    await expect(panelA.getByText("New item")).toHaveCount(2);
    await expect(panelA.getByText("New group")).toBeVisible();

    // Rename for stable order assertions (sequential — first "New item"
    // is renamed before the grouped one is touched).
    await panelA.getByRole("button", { name: "Edit New item" }).first().click();
    await panelA.getByLabel("Title for New item").fill("Alpha item");
    // Nonzero positive points so the later additive→deductive switch
    // hits the sign-mismatch rejection (0.00 satisfies both signs).
    await panelA.getByLabel("Points for New item").fill("2.00");
    await panelA.getByRole("button", { name: "Save", exact: true }).click();
    await expect(panelA.getByText("Alpha item")).toBeVisible();
    await panelA
      .getByRole("button", { name: "Edit New group" })
      .click();
    await panelA.getByLabel("Title for New group").fill("Beta group");
    await panelA.getByRole("button", { name: "Save", exact: true }).click();
    await panelA.getByRole("button", { name: "Edit New item" }).click();
    await panelA.getByLabel("Title for New item").fill("Gamma item");
    await panelA.getByRole("button", { name: "Save", exact: true }).click();
    await expect(panelA.getByText("Gamma item")).toBeVisible();

    // Grouped/standalone order: Alpha item, Beta group, Gamma item (in group).
    const order = await panelA
      .locator("ul li")
      .allTextContents()
      .then((texts) => texts.join("|"));
    expect(order.indexOf("Alpha item")).toBeLessThan(order.indexOf("Beta group"));
    expect(order.indexOf("Beta group")).toBeLessThan(order.indexOf("Gamma item"));

    // --- Order survives a reload (gate criterion) ---
    await page.reload();
    await row(page, "Part A").getByRole("button", { name: "Rubric" }).click();
    const panelA2 = rubricPanel(page, "Part A");
    await expect(panelA2.getByText("Alpha item")).toBeVisible();
    await expect(panelA2.getByText("Beta group")).toBeVisible();
    await expect(panelA2.getByText("Gamma item")).toBeVisible();
    const order2 = await panelA2
      .locator("ul li")
      .allTextContents()
      .then((texts) => texts.join("|"));
    expect(order2.indexOf("Alpha item")).toBeLessThan(order2.indexOf("Beta group"));
    expect(order2.indexOf("Beta group")).toBeLessThan(order2.indexOf("Gamma item"));

    // --- Mode/sign mismatch fails validation (gate criterion) ---
    await panelA2.getByLabel("Scoring mode").selectOption("deductive");
    await panelA2.getByRole("button", { name: "Save rubric settings" }).click();
    await expect(panelA2.getByRole("alert")).toBeVisible();
    // Draft preserved: still in deductive with the rejection shown.
    await panelA2.getByLabel("Scoring mode").selectOption("additive");
    await panelA2.getByRole("button", { name: "Save rubric settings" }).click();
    await expect(panelA2.getByRole("alert")).toHaveCount(0);

    // --- Incomplete leaf blocks publishing (gate criterion) ---
    await page.getByRole("button", { name: "Publish grading setup" }).click();
    await expect(page.getByText("Publishing is blocked until:")).toBeVisible();
    await expect(page.getByText(/no rubric items/)).toBeVisible();
    // Rubric-incomplete badge on Part B only.
    await expect(row(page, "Part B").getByText("Rubric incomplete")).toBeVisible();
    await expect(row(page, "Part A").getByText("Rubric incomplete")).toHaveCount(0);

    // --- Copy Part A's rubric into Part B (gate criterion) ---
    await row(page, "Part B").getByRole("button", { name: "Rubric" }).click();
    const panelB = rubricPanel(page, "Part B");
    await panelB.getByRole("button", { name: "Copy rubric…" }).click();
    await panelB.getByLabel("Source course", { exact: true }).selectOption(String(courseId));
    await panelB.getByLabel("Source coursework", { exact: true }).selectOption(String(assignmentId));
    await panelB.getByLabel("Source question").selectOption({ label: "Part A" });
    await panelB.getByRole("button", { name: "Copy rubric", exact: true }).click();
    await expect(panelB.getByText("Alpha item")).toBeVisible();
    await expect(panelB.getByText("Beta group")).toBeVisible();
    await expect(panelB.getByText("Gamma item")).toBeVisible();
    // Copied tree keeps grouped/standalone order.
    const copiedOrder = await panelB
      .locator("ul li")
      .allTextContents()
      .then((texts) => texts.join("|"));
    expect(copiedOrder.indexOf("Alpha item")).toBeLessThan(
      copiedOrder.indexOf("Beta group"),
    );
    expect(copiedOrder.indexOf("Beta group")).toBeLessThan(
      copiedOrder.indexOf("Gamma item"),
    );

    // --- Valid configuration publishes; unpublish restores editing ---
    await page.getByRole("button", { name: "Publish grading setup" }).click();
    await expect(page.getByText(/Grading setup published/)).toBeVisible();
    await expect(page.getByText(/revision 1/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Edit" })).toHaveCount(0);
    await page.getByRole("button", { name: "Unpublish grading setup" }).click();
    await expect(
      row(page, "Part A").getByRole("button", { name: "Edit", exact: true }),
    ).toBeVisible();
  });

  test("TA sees a read-only rubric panel", async ({ page, browser }) => {
    test.setTimeout(90_000);
    await login(page, TA);
    const { courseId, assignmentId } = await demoCourseAndAssignment(page);

    // Seed a leaf + rubric item through the instructor API.
    let leafId: number | undefined;
    const instructorContext = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    try {
      const instructorPage = await instructorContext.newPage();
      await login(instructorPage, INSTRUCTOR);
      await seedLeaves(instructorPage, courseId, assignmentId, [
        { title: "TA leaf", points: "10.00" },
      ]);
      const outlineRes = await instructorPage.request.get(
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/`,
      );
      const outline = (await outlineRes.json()) as {
        questions: { id: number; title: string }[];
      };
      const found = outline.questions.find((q) => q.title === "TA leaf");
      expect(found, "seeded TA leaf").toBeTruthy();
      leafId = found!.id;
      const csrfRes = await instructorPage.request.get("/api/v1/auth/csrf/");
      const { csrf_token } = (await csrfRes.json()) as { csrf_token: string };
      const entryRes = await instructorPage.request.post(
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/${leafId}/rubric/entries/`,
        {
          headers: {
            "X-CSRFToken": csrf_token,
            "Content-Type": "application/json",
          },
          data: { kind: "item", title: "TA item", points: "1.00" },
        },
      );
      expect(entryRes.status()).toBe(201);
    } finally {
      await instructorContext.close();
    }

    await page.goto(`/courses/${courseId}/exams/${assignmentId}/outline`);
    await row(page, "TA leaf").getByRole("button", { name: "Rubric" }).click();
    const panel = rubricPanel(page, "TA leaf");
    await expect(panel.getByText("TA item")).toBeVisible();
    // Read-only: no mutation controls.
    await expect(panel.getByRole("button", { name: "+ Add item" })).toHaveCount(0);
    await expect(panel.getByRole("button", { name: "Copy rubric…" })).toHaveCount(0);
    await expect(
      panel.getByRole("button", { name: "Save rubric settings" }),
    ).toHaveCount(0);
    await expect(panel.getByLabel("Scoring mode")).toBeDisabled();

    // Unauthorized copying fails: TA is a course member but cannot write.
    const csrfRes = await page.request.get("/api/v1/auth/csrf/");
    const { csrf_token } = (await csrfRes.json()) as { csrf_token: string };
    const copyRes = await page.request.post(
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/${leafId}/rubric/copy/`,
      {
        headers: {
          "X-CSRFToken": csrf_token,
          "Content-Type": "application/json",
        },
        data: {
          source_course_id: courseId,
          source_assignment_id: assignmentId,
          source_question_id: leafId,
        },
      },
    );
    expect(copyRes.status()).toBe(403);
  });
});
