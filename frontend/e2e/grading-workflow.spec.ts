import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 7 grading-workspace walkthrough against a live seeded demo
 * backend (P07-GATE browser evidence). Requires the demo dataset seeded
 * with GRADELY_DEMO_MODE=1 — "Exam 1 - Written" in Biology 101 has
 * gradable fixture submissions (multi-page, multi-file, graded-zero,
 * replacement attempt).
 *
 * Covers the PLAN.md Phase 7 gate UI flow: a TA grades an answer to
 * zero points and a reload shows identical inputs/status; multi-file
 * and multi-page navigation plus per-user saved views work; a failed
 * save retains inputs; typing shortcut keys inside the comment field
 * does not navigate or toggle rubric items; and the core grading flow
 * is operable by keyboard alone.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 GRADELY_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && GRADELY_E2E_LIVE=1 pnpm exec playwright test e2e/grading-workflow.spec.ts
 */

const LIVE = Boolean(process.env.GRADELY_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.gradely.test",
  password: "gradely-demo",
};
const TA = { email: "ta@demo.gradely.test", password: "gradely-demo" };

const LEAF_A_TITLE = "Gate Part A";
const LEAF_B_TITLE = "Gate Part B";

let courseId = 0;
let assignmentId = 0;
let leafAId = 0;
let leafBId = 0;
let setupDone = false;

type QueueVersion = {
  version_id: number;
  student_name: string;
  graded_question_ids: number[];
};

async function login(page: Page, user: { email: string; password: string }) {
  // The login endpoint is throttled (10/min per IP); back-to-back runs can
  // exhaust it, so retry once after the window slides.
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

async function csrf(page: Page): Promise<string> {
  const res = await page.request.get("/api/v1/auth/csrf/");
  expect(res.status()).toBe(200);
  return ((await res.json()) as { csrf_token: string }).csrf_token;
}

async function apiPost(
  page: Page,
  url: string,
  data: unknown,
): Promise<import("@playwright/test").APIResponse> {
  return page.request.post(url, {
    headers: {
      "X-CSRFToken": await csrf(page),
      "Content-Type": "application/json",
    },
    data,
  });
}

/** Ensure Biology 101 / Exam 1 has a published two-leaf grading setup. */
async function ensureGradingSetup(page: Page) {
  const coursesRes = await page.request.get("/api/v1/courses/");
  expect(coursesRes.status()).toBe(200);
  const courses = (await coursesRes.json()).results as {
    id: number;
    name: string;
  }[];
  const course = courses.find((c) => c.name.includes("Biology 101"));
  expect(course, "seeded Biology 101 course").toBeTruthy();
  courseId = course!.id;

  const assignmentsRes = await page.request.get(
    `/api/v1/courses/${courseId}/assignments/`,
  );
  expect(assignmentsRes.status()).toBe(200);
  const assignments = (await assignmentsRes.json()).results as {
    id: number;
    name: string;
  }[];
  const assignment = assignments.find((a) => a.name === "Exam 1 - Written");
  expect(assignment, "seeded Exam 1 - Written assignment").toBeTruthy();
  assignmentId = assignment!.id;

  type OutlineQuestion = {
    id: number;
    parent_id: number | null;
    title: string;
    descendant_count: number;
  };
  const outlineRes = await page.request.get(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/`,
  );
  expect(outlineRes.status()).toBe(200);
  const outline = (await outlineRes.json()) as {
    questions: OutlineQuestion[];
    published_at: string | null;
  };

  if (!outline.published_at) {
    // Start from a clean draft so leaf points sum to the LMS maximum.
    for (const q of outline.questions.filter((x) => x.parent_id === null)) {
      await page.request.delete(
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/${q.id}/?confirm_subtree=true`,
        { headers: { "X-CSRFToken": await csrf(page) } },
      );
    }
    const created: number[] = [];
    for (const [title, points] of [
      [LEAF_A_TITLE, "60.00"],
      [LEAF_B_TITLE, "40.00"],
    ] as const) {
      const res = await apiPost(
        page,
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/`,
        { title, points },
      );
      expect(res.status(), `create ${title}`).toBe(201);
      const body = (await res.json()) as {
        questions: OutlineQuestion[];
      };
      const found = body.questions.find((x) => x.title === title);
      expect(found, `created ${title}`).toBeTruthy();
      created.push(found!.id);
    }
    for (const qid of created) {
      const res = await apiPost(
        page,
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/${qid}/rubric/entries/`,
        { kind: "item", title: "Core answer", points: "10.00" },
      );
      expect(res.status(), `rubric item for ${qid}`).toBe(201);
    }
    const pub = await apiPost(
      page,
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/publish/`,
      {},
    );
    expect(pub.status(), "publish grading setup").toBe(200);
  }

  const fresh = (await (
    await page.request.get(
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/`,
    )
  ).json()) as { questions: OutlineQuestion[] };
  const leaves = fresh.questions.filter((q) => q.descendant_count === 0);
  const leafA =
    leaves.find((q) => q.title === LEAF_A_TITLE) ?? leaves[0];
  const leafB =
    leaves.find((q) => q.title === LEAF_B_TITLE && q.id !== leafA?.id) ??
    leaves.find((q) => q.id !== leafA?.id) ??
    leafA;
  expect(leafA, "at least one leaf question").toBeTruthy();
  leafAId = leafA!.id;
  leafBId = leafB ? leafB.id : leafAId;
}

async function gradingQueue(page: Page): Promise<QueueVersion[]> {
  const res = await page.request.get(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/queue/`,
  );
  expect(res.status()).toBe(200);
  return ((await res.json()) as { versions: QueueVersion[] }).versions;
}

function queueEntry(page: Page, namePart: string): Promise<QueueVersion> {
  return gradingQueue(page).then((versions) => {
    const found = versions.find((v) =>
      v.student_name.toLowerCase().includes(namePart.toLowerCase()),
    );
    expect(found, `queue entry for ${namePart}`).toBeTruthy();
    return found!;
  });
}

function gradingUrl(versionId: number, questionId: number) {
  return `/courses/${courseId}/assignments/${assignmentId}/grading/${versionId}?question=${questionId}`;
}

test.describe("grading workflow", () => {
  test.skip(!LIVE, "requires GRADELY_E2E_LIVE=1 and a seeded demo backend");
  test.describe.configure({ mode: "serial" });

  test.beforeEach(async ({ browser }) => {
    // Instructor session only for idempotent grading-setup seeding —
    // run once per worker to stay under the login throttle.
    if (setupDone) return;
    const context = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    try {
      const page = await context.newPage();
      await login(page, INSTRUCTOR);
      await ensureGradingSetup(page);
      setupDone = true;
    } finally {
      await context.close();
    }
  });

  test("multi-file and multi-page navigation plus saved views", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await login(page, TA);
    const frank = await queueEntry(page, "frank");
    await page.goto(gradingUrl(frank.version_id, leafAId));
    await expect(
      page.getByRole("heading", { name: /Grading — Frank Files/ }),
    ).toBeVisible();

    // Two attached files; switch to the two-page second file.
    const fileSelect = page.getByLabel("Submission file");
    await expect(fileSelect.locator("option")).toHaveCount(2);
    await fileSelect.selectOption({ index: 1 });
    await expect(fileSelect.locator("option:checked")).toContainText(
      "work-part-b.pdf",
    );
    // A saved view from a previous run may restore page 2 — pin page 1.
    await page.getByLabel("Page number").fill("1");
    await expect(page.getByLabel("Page number")).toHaveValue("1");
    await expect(page.getByText("/ 2")).toBeVisible();

    // Multi-page: advance to page 2, then zoom in.
    await page.getByRole("button", { name: "Next page" }).click();
    await expect(page.getByLabel("Page number")).toHaveValue("2");
    const zoom = page.getByText(/^\d+%$/);
    const before = await zoom.textContent();
    await page.getByRole("button", { name: "Zoom in" }).click();
    await expect(zoom).not.toHaveText(before ?? "");
    const zoomed = await zoom.textContent();
    const partBValue = await fileSelect
      .locator("option", { hasText: "work-part-b.pdf" })
      .getAttribute("value");

    // Saved view persists file/page/zoom for this user+version+question.
    await page.getByRole("button", { name: "Save view" }).click();
    await expect(page.getByText("View saved.")).toBeVisible();
    await page.reload();
    await expect(
      page.getByRole("heading", { name: /Grading — Frank Files/ }),
    ).toBeVisible();
    await expect(fileSelect).toHaveValue(partBValue ?? "");
    await expect(page.getByLabel("Page number")).toHaveValue("2");
    await expect(zoom).toHaveText(zoomed ?? "");
  });

  test("grades an answer to zero; reload shows identical inputs and status", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await login(page, TA);
    const blake = await queueEntry(page, "blake");
    await page.goto(gradingUrl(blake.version_id, leafAId));
    await expect(
      page.getByRole("heading", { name: /Grading — Blake Student/ }),
    ).toBeVisible();
    // Wait for the controls' initial load so it cannot overwrite input.
    await expect(page.getByRole("checkbox").first()).toBeVisible();

    // Zero points: no rubric items selected, comment records the attempt.
    const comment = page.getByLabel("Comment");
    await comment.fill("Gate check: attempted but earns zero credit.");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByTestId("save-state")).toHaveAttribute(
      "data-state",
      "saved",
      { timeout: 10_000 },
    );
    // Idempotent across reruns: the result may already be graded.
    const markGraded = page.getByRole("button", { name: "Mark graded" });
    if ((await markGraded.count()) > 0) {
      await markGraded.click();
      await expect(page.getByTestId("save-state")).toHaveAttribute(
        "data-state",
        "saved",
        { timeout: 10_000 },
      );
    }
    const zeroScore = page.getByText(/0\.00\s*\/\s*\d+\.\d+/);
    await expect(zeroScore).toBeVisible();

    await page.reload();
    await expect(
      page.getByRole("heading", { name: /Grading — Blake Student/ }),
    ).toBeVisible();
    // Identical inputs and status after reload.
    await expect(comment).toHaveValue(
      "Gate check: attempted but earns zero credit.",
    );
    await expect(zeroScore).toBeVisible();
    await expect(page.getByText(/Graded · rev/)).toBeVisible();
    await expect(
      page.getByRole("group", { name: /per-question grading status/i }),
    ).toContainText("Graded");
    // Every rubric item remains unchecked (zero selection persisted).
    for (const box of await page.getByRole("checkbox").all()) {
      await expect(box).not.toBeChecked();
    }
  });

  test("a failed save retains all inputs", async ({ page }) => {
    test.setTimeout(120_000);
    await login(page, TA);
    const emery = await queueEntry(page, "emery");
    await page.goto(gradingUrl(emery.version_id, leafBId));
    await expect(
      page.getByRole("heading", { name: /Grading — Emery Zero/ }),
    ).toBeVisible();
    await expect(page.getByRole("checkbox").first()).toBeVisible();

    const firstItem = page.getByRole("checkbox").first();
    await firstItem.check();
    const adjustment = page.getByLabel("Adjustment");
    await adjustment.fill("1.25");
    const comment = page.getByLabel("Comment");
    await comment.fill("Inputs that must survive a failed save.");

    // Force the result write to fail, then retry after unroute.
    await page.route(/\/grading\/results\//, (route) =>
      route.request().method() === "GET" ? route.continue() : route.abort(),
    );
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(
      page.getByRole("alert").filter({ hasText: /save failed/i }),
    ).toBeVisible({ timeout: 10_000 });
    await page.unroute(/\/grading\/results\//);

    await expect(firstItem).toBeChecked();
    await expect(adjustment).toHaveValue("1.25");
    await expect(comment).toHaveValue(
      "Inputs that must survive a failed save.",
    );
    await expect(page.getByTestId("save-state")).toHaveAttribute(
      "data-state",
      "failed",
    );
  });

  test("typing shortcut keys in the comment does not navigate or toggle", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await login(page, TA);
    const gray = await queueEntry(page, "gray");
    await page.goto(gradingUrl(gray.version_id, leafAId));
    await expect(
      page.getByRole("heading", { name: /Grading — Gray Retry/ }),
    ).toBeVisible();
    await expect(page.getByRole("checkbox").first()).toBeVisible();

    const counter = page.getByText(/^\d+ \/ \d+$/).first();
    const position = await counter.textContent();
    const questionSelect = page.getByLabel("Question", { exact: true });
    const questionBefore = await questionSelect.inputValue();
    const firstItem = page.getByRole("checkbox").first();
    const checkedBefore = await firstItem.isChecked();

    const comment = page.getByLabel("Comment");
    await comment.click();
    await page.keyboard.press("z");
    await page.keyboard.press(".");
    await page.keyboard.press(",");
    await page.keyboard.press("1");
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("PageDown");
    await page.keyboard.press("?");

    await expect(counter).toHaveText(position ?? "");
    await expect(questionSelect).toHaveValue(questionBefore);
    if (checkedBefore) {
      await expect(firstItem).toBeChecked();
    } else {
      await expect(firstItem).not.toBeChecked();
    }
    await expect(
      page.getByRole("dialog", { name: "Keyboard shortcuts" }),
    ).toHaveCount(0);
  });

  test("core grading workflow is operable by keyboard", async ({ page }) => {
    test.setTimeout(120_000);
    await login(page, TA);
    const blake = await queueEntry(page, "blake");
    await page.goto(gradingUrl(blake.version_id, leafAId));
    await expect(
      page.getByRole("heading", { name: /Grading — Blake Student/ }),
    ).toBeVisible();
    await expect(page.getByRole("checkbox").first()).toBeVisible();

    // "?" opens help; Close is focused so Enter dismisses it.
    await page.keyboard.press("?");
    const help = page.getByRole("dialog", { name: "Keyboard shortcuts" });
    await expect(help).toBeVisible();
    await page.keyboard.press("Enter");
    await expect(help).toHaveCount(0);

    // "." steps to the next leaf question; "1" toggles its first item.
    await page.keyboard.press(".");
    await expect(page.getByLabel("Question", { exact: true })).toHaveValue(String(leafBId));
    // Wait for the new question's rubric/result fetches so "1" cannot
    // hit the previous question's stale shortcut closure.
    await page.waitForLoadState("networkidle");
    const firstItem = page.getByRole("checkbox").first();
    await expect(firstItem).toBeVisible();
    const before = await firstItem.isChecked();
    await page.keyboard.press("1");
    if (before) {
      await expect(firstItem).not.toBeChecked();
    } else {
      await expect(firstItem).toBeChecked();
    }
    // The toggle dirtied the form; let autosave finish so the
    // navigation guard does not intercept ArrowRight.
    await expect(page.getByTestId("save-state")).toHaveAttribute(
      "data-state",
      "saved",
      { timeout: 15_000 },
    );

    // ArrowRight moves to the next queue submission (Blake → Emery).
    await page.keyboard.press("ArrowRight");
    await expect(
      page.getByRole("heading", { name: /Grading — Emery Zero/ }),
    ).toBeVisible();
    await expect(page.getByText("Next submission: Emery Zero")).toBeAttached();
  });
});
