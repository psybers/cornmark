import { expect, test, type Page } from "@playwright/test";

/**
 * Browser accessibility evidence for assessment/extension creation dialogs.
 * The spec is deliberately non-destructive: it opens representative dialogs,
 * verifies keyboard focus/reflow behavior, and cancels without creating any
 * assessment or extension. It uses the seeded Biology 101/202 demo courses
 * and demo instructor but does not require a pristine per-file reset.
 *
 * Run after seeding demo data and starting Django/Celery:
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/creation-dialogs.spec.ts --workers=1
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};

async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email address").fill(INSTRUCTOR.email);
  await page.getByLabel("Password").fill(INSTRUCTOR.password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page).toHaveURL("/");
}

async function courseIdByName(page: Page, name: string): Promise<number> {
  const res = await page.request.get("/api/v1/courses/");
  expect(res.status()).toBe(200);
  const courses = ((await res.json()) as { results?: { id: number; name: string }[] })
    .results;
  const course = (courses ?? []).find((c) => c.name.includes(name));
  expect(course, `seeded ${name} course`).toBeTruthy();
  return course!.id;
}

function assignmentIsUnmapped(a: {
  has_template?: boolean;
  has_batches?: boolean;
  has_confirmed_matches?: boolean;
  has_outline?: boolean;
  has_grades?: boolean;
  has_code_project?: boolean;
  has_pdf_assignment?: boolean;
  has_quiz?: boolean;
}): boolean {
  return (
    !a.has_template &&
    !a.has_batches &&
    !a.has_confirmed_matches &&
    !a.has_outline &&
    !a.has_grades &&
    !a.has_code_project &&
    !a.has_pdf_assignment &&
    !a.has_quiz
  );
}

async function quizTargetAssignmentId(page: Page, courseId: number): Promise<string> {
  const res = await page.request.get(`/api/v1/courses/${courseId}/assignments/`);
  expect(res.status()).toBe(200);
  const assignments = ((await res.json()) as {
    results?: ({
      id: string;
      name: string;
    } & Parameters<typeof assignmentIsUnmapped>[0])[];
  }).results ?? [];
  // Biology 202's written midterm is deliberately left without any typed
  // CornMark assessment in the demo seed, making it a deterministic positive
  // query-string preselection target. Its provider-submission fixtures are
  // not a quiz/exam/project/PDF-assignment mapping.
  const target = assignments.find((a) => a.name === "Midterm - Written");
  expect(target, "seeded Biology 202 midterm").toBeTruthy();
  expect(
    assignmentIsUnmapped(target!),
    "Biology 202 midterm is an unmapped creation target",
  ).toBe(true);
  return target!.id;
}

test.describe("creation dialogs", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("keyboard operation, focus restoration, query entry, and 320px reflow", async ({ page }) => {
    // This spec often runs in its own CI Playwright process; allow for a
    // cold Vite dependency scan plus first backend page loads.
    test.slow();
    await page.setViewportSize({ width: 320, height: 800 });
    await login(page);
    const courseId = await courseIdByName(page, "Biology 101");

    // Representative complex assessment dialog: keyboard activation moves
    // focus into the first control, both trap boundaries cycle, Escape
    // closes, and focus returns to the invoking button.
    await page.goto(`/courses/${courseId}/assignments`);
    const newAssignment = page.getByRole("button", { name: "New assignment" });
    await newAssignment.press("Enter");
    const assignmentDialog = page.getByRole("dialog", { name: "New assignment" });
    await expect(assignmentDialog).toBeVisible();
    await expect(assignmentDialog).toHaveAttribute("aria-modal", "true");
    const assignmentSelect = assignmentDialog.locator("#pdf-assignment");
    await expect(assignmentSelect).toBeFocused();

    const dialogBox = await assignmentDialog.boundingBox();
    expect(dialogBox, "assignment dialog geometry").toBeTruthy();
    expect(dialogBox!.x).toBeGreaterThanOrEqual(0);
    expect(dialogBox!.x + dialogBox!.width).toBeLessThanOrEqual(321);
    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }));
    expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.innerWidth + 1);

    await page.keyboard.press("Shift+Tab");
    await expect(assignmentDialog.getByRole("button", { name: "Cancel" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(assignmentSelect).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(assignmentDialog).not.toBeVisible();
    await expect(newAssignment).toBeFocused();

    // A query-string creation entry point auto-opens the same modal and
    // places keyboard focus inside it without a click. The assignment
    // parameter selects an eligible assignment when one is supplied.
    const quizCourseId = await courseIdByName(page, "Biology 202");
    const assignmentId = await quizTargetAssignmentId(page, quizCourseId);
    await page.goto(`/courses/${quizCourseId}/quizzes?new=1&assignment=${assignmentId}`);
    const quizDialog = page.getByRole("dialog", { name: "New quiz" });
    await expect(quizDialog).toBeVisible();
    const quizSelect = quizDialog.locator("#quiz-assignment");
    await expect(quizSelect).toBeFocused();
    await expect(quizSelect).toHaveValue(assignmentId);
    await page.keyboard.press("Escape");
    await expect(quizDialog).not.toBeVisible();

    // Extension creation uses the same keyboard modal contract and restores
    // focus to its own section action.
    await page.goto(`/courses/${courseId}/extensions`);
    const newProjectExtension = page.getByRole("button", { name: "New project extension" });
    await newProjectExtension.press("Enter");
    const extensionDialog = page.getByRole("dialog", { name: "New project extension" });
    await expect(extensionDialog).toBeVisible();
    await expect(extensionDialog.locator("#ext-project")).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(extensionDialog).not.toBeVisible();
    await expect(newProjectExtension).toBeFocused();
  });
});
