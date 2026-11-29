import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 21/22 gate browser evidence for PDF assignments (P21-GATE,
 * P22-GATE): the staff create → configure → outline/publish →
 * view-submissions path; the learner discover → group → upload →
 * resubmit → page-selection path; and the staff review with a page-
 * selection override. Requires the demo dataset seeded with
 * CORNMARK_DEMO_MODE=1 — it contains "Problem Set 1 - PDF", an unclaimed
 * Canvas assignment in Biology 101 (full roster, so learners have
 * classmates to group with).
 *
 * Tests run in order against one seeded database: the staff test creates
 * and publishes the assignment, the learner test uploads through it, and
 * the final staff test reviews the resulting group submission.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/pdf-assignment-workflow.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};
const LEARNER = {
  email: "blake.student@demo.cornmark.com",
  password: "cornmark-demo",
};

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
): Promise<{ status: () => number }> {
  return page.request.post(url, {
    data,
    headers: { "X-CSRFToken": await csrf(page) },
  });
}

async function bio101CourseId(page: Page): Promise<number> {
  const res = await page.request.get("/api/v1/courses/");
  expect(res.status()).toBe(200);
  const courses = ((await res.json()) as { results?: { id: number; name: string }[] })
    .results;
  const course = (courses ?? []).find((c) => c.name.includes("Biology 101"));
  expect(course, "seeded Biology 101 course").toBeTruthy();
  return course!.id;
}

test.describe("PDF assignment workflow", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");
  // Tests 2-3 depend on state created by test 1 (published assignment) and
  // test 2 (group + uploads); serial mode skips dependents on failure
  // instead of cascading.
  test.describe.configure({ mode: "serial" });

  test("staff creates, configures, publishes the outline, and reviews submissions", async ({
    page,
  }) => {
    await login(page, INSTRUCTOR);
    const courseId = await bio101CourseId(page);

    await page.goto(`/courses/${courseId}/pdf-assignments`);
    await expect(
      page.getByRole("link", { name: "Assignments" }).first(),
    ).toHaveAttribute("aria-current", "page");
    await expect(page.getByText("No PDF assignments yet")).toBeVisible();

    // Create: pick the spare Canvas assignment; already-used ones are
    // disabled with reasons (exam/project/PDF exclusivity).
    await page.getByRole("button", { name: "New assignment" }).click();
    const select = page.locator("#pdf-assignment");
    const psOption = select.locator("option", { hasText: "Problem Set 1 - PDF" });
    const psValue = await psOption.getAttribute("value");
    expect(psValue, "Problem Set 1 - PDF option").toBeTruthy();
    await expect(
      select.locator("option", { hasText: "Exam 1 - Written" }),
    ).toBeDisabled();
    await select.selectOption(psValue!);

    // Configure: group submissions + description.
    await page.getByRole("checkbox", { name: "Group submissions" }).check();
    await page.getByLabel("Max group size").fill("3");
    await page
      .getByLabel("Description (Markdown, shown to students)")
      .fill("Upload your **problem set** as a single PDF.");
    await page.getByRole("button", { name: "Create assignment" }).click();

    // Lands on the assignment detail page.
    await expect(page).toHaveURL(/\/pdf-assignments\/\d+/);
    await expect(
      page.getByRole("heading", { name: "Problem Set 1 - PDF" }),
    ).toBeVisible();

    // Settings save is keyboard-operable: focus + Enter submits the form.
    const saveButton = page.getByRole("button", { name: "Save settings" });
    await saveButton.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Settings saved.")).toBeVisible();

    // Outline/rubric: one leaf question whose points match the 25.00 LMS
    // maximum, then publish.
    await page.getByRole("link", { name: "Outline & rubric →" }).click();
    await page.getByRole("button", { name: "+ Add question" }).click();
    await page
      .locator("li", { hasText: "New question" })
      .getByRole("button", { name: "Edit" })
      .click();
    await page.getByLabel("Title for New question").fill("Problem 1");
    await page.getByLabel("Points for New question").fill("25");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("Problem 1")).toBeVisible();

    // Publishing requires each leaf to carry rubric items or manual
    // scoring; seed one rubric item per leaf via the API (rubric editing
    // itself is covered by rubric-workflow).
    const pdfsRes = await page.request.get(
      `/api/v1/courses/${courseId}/pdf-assignments/`,
    );
    expect(pdfsRes.status()).toBe(200);
    const pdfDoc = (
      (await pdfsRes.json()) as {
        id: number;
        assignment_name: string;
        assignment_id: number;
      }[]
    ).find((p) => p.assignment_name === "Problem Set 1 - PDF");
    expect(pdfDoc, "created PDF assignment").toBeTruthy();
    const outlineRes = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/${pdfDoc!.assignment_id}/outline/`,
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
        `/api/v1/courses/${courseId}/assignments/${pdfDoc!.assignment_id}/outline/questions/${leaf.id}/rubric/entries/`,
        { kind: "item", title: "Core answer", points: "25.00" },
      );
      expect(res.status(), `rubric item for question ${leaf.id}`).toBe(201);
    }

    await page
      .getByRole("button", { name: "Publish grading setup" })
      .click();
    await expect(page.getByText(/Grading setup published/)).toBeVisible();

    // Back to the assignment, then the submissions overview (empty until
    // learners upload).
    await page
      .getByRole("link", { name: /Problem Set 1 - PDF/ })
      .first()
      .click();
    await page.getByRole("link", { name: "Submissions →" }).click();
    await expect(page.getByText("No submissions yet")).toBeVisible();
  });

  test("learner discovers the assignment, forms a group, uploads, and resubmits", async ({
    page,
  }) => {
    await login(page, LEARNER);

    // Discovery: coursework hub card links to the assignment.
    await page.getByRole("link", { name: /Biology 101/ }).first().click();
    const card = page.locator("li", { hasText: "Problem Set 1 - PDF" }).first();
    await expect(card.getByText(/25\.00 pts/)).toBeVisible();
    await card.getByRole("link", { name: "Open assignment" }).click();

    await expect(
      page.getByRole("heading", { name: "Problem Set 1 - PDF" }),
    ).toBeVisible();
    await expect(
      page.getByText(/Upload your/).first(),
    ).toBeVisible();

    // Group: add a roster classmate — keyboard-operable via focus+Enter.
    const groupSection = page.locator("section", {
      has: page.getByRole("heading", { name: "Your group" }),
    });
    const candidateSelect = groupSection.getByLabel("Add a classmate");
    const caseyValue = await candidateSelect
      .locator("option", { hasText: /Casey/ })
      .getAttribute("value");
    expect(caseyValue, "Casey Learner candidate option").toBeTruthy();
    await candidateSelect.selectOption(caseyValue!);
    const startGroup = groupSection.getByRole("button", { name: "Start group" });
    await startGroup.focus();
    await page.keyboard.press("Enter");
    await expect(groupSection.getByText(/Casey/)).toBeVisible();
    await expect(groupSection.getByText("(you)")).toBeVisible();

    // Upload attempt 1 (multipart PDF), then resubmit attempt 2.
    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles("e2e/fixtures/exam-blank-1page.pdf");
    const uploadButton = page.getByRole("button", { name: "Upload PDF" });
    await uploadButton.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Attempt 1")).toBeVisible();
    await expect(page.getByText("latest — graded")).toBeVisible();
    await expect(
      page.getByRole("link", { name: "exam-blank-1page.pdf" }),
    ).toBeVisible();

    await fileInput.setInputFiles("e2e/fixtures/exam-scan-2page.pdf");
    await page.getByRole("button", { name: "Upload PDF" }).click();
    await expect(page.getByText("Attempt 2")).toBeVisible();
    await expect(page.getByText("latest — graded")).toHaveCount(1);

    // P22-GATE: page selections on the active attempt (attempt 2 is a
    // 2-page PDF). Pick page 2 for the leaf question and save.
    const selections = page.locator("section", {
      has: page.getByRole("heading", { name: "Page selections" }),
    });
    await expect(
      selections.locator("fieldset", { hasText: "Problem 1" }),
    ).toBeVisible();
    const picker = selections.getByRole("group", {
      name: "Pages for Problem 1",
    });
    await picker.getByLabel("p2").check();
    await selections
      .getByRole("button", { name: "Save selection" })
      .click();
    await expect(selections.getByText("Saved.")).toBeVisible();
    await expect(picker.getByLabel("p2")).toBeChecked();
  });

  test("staff reviews the group submission with both attempts", async ({
    page,
  }) => {
    await login(page, INSTRUCTOR);
    const courseId = await bio101CourseId(page);

    // Find the PDF assignment id through the staff list API.
    const listRes = await page.request.get(
      `/api/v1/courses/${courseId}/pdf-assignments/`,
    );
    expect(listRes.status()).toBe(200);
    const pdfs = (await listRes.json()) as { id: number; assignment_name: string }[];
    const pdf = pdfs.find((p) => p.assignment_name === "Problem Set 1 - PDF");
    expect(pdf, "created PDF assignment").toBeTruthy();

    await page.goto(`/courses/${courseId}/pdf-assignments/${pdf!.id}/submissions`);
    // One group subject ("Group <id>"), two attempts.
    const row = page.getByRole("link", { name: /Group/ }).first();
    await expect(row).toBeVisible();
    await row.click();
    await expect(page.getByText("Attempt 2")).toBeVisible();
    await expect(page.getByText("Attempt 1")).toBeVisible();
    await expect(page.getByText("latest — graded")).toHaveCount(1);
    await expect(
      page.getByRole("button", { name: "exam-scan-2page.pdf" }),
    ).toBeVisible();

    // P22-GATE: staff sees the learner's page selection on the active
    // attempt and overrides it (attempt 2: p2 → p1 only).
    const attempt2 = page
      .locator("li")
      .filter({ has: page.getByRole("heading", { name: /Attempt 2/ }) });
    const staffPicker = attempt2.getByRole("group", {
      name: "Pages for Problem 1",
    });
    await expect(staffPicker.getByLabel("p2")).toBeChecked();
    await staffPicker.getByLabel("p2").uncheck();
    await staffPicker.getByLabel("p1").check();
    await attempt2
      .getByRole("button", { name: "Save selection" })
      .click();
    await expect(attempt2.getByText("Saved.")).toBeVisible();
    await expect(staffPicker.getByLabel("p1")).toBeChecked();
    await expect(staffPicker.getByLabel("p2")).not.toBeChecked();
  });
});
