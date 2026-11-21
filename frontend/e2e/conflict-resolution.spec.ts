import { expect, test, type Browser, type Page } from "@playwright/test";

/**
 * P08-02 conflict-resolution evidence against a live seeded demo
 * backend: two independent browser sessions grade the same submission.
 *
 * Proves the PLAN.md Phase 8 gate items for this task:
 *  - separate questions save independently across sessions;
 *  - competing same-question edits cannot silently overwrite — the
 *    second save gets HTTP 409, the preserved local edits are compared
 *    against the current server result, and an explicit reload or
 *    reapply resolves it without data loss.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 GRADELY_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && GRADELY_E2E_LIVE=1 pnpm exec playwright test e2e/conflict-resolution.spec.ts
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

async function apiPatch(
  page: Page,
  url: string,
  data: unknown,
): Promise<import("@playwright/test").APIResponse> {
  return page.request.patch(url, {
    headers: {
      "X-CSRFToken": await csrf(page),
      "Content-Type": "application/json",
    },
    data,
  });
}

/** Grade one leaf for every queue version via the real results API. */
async function gradeLeafEverywhere(
  page: Page,
  versions: QueueVersion[],
  questionId: number,
) {
  for (const v of versions) {
    const lookup = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${v.version_id}/results/?question_id=${questionId}`,
    );
    if (lookup.status() === 200) {
      const doc = (await lookup.json()) as { id: number; revision: number };
      const res = await apiPatch(
        page,
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/results/${doc.id}/`,
        { expected_revision: doc.revision, status: "graded" },
      );
      expect(res.status(), `grade ${v.student_name}`).toBe(200);
    } else {
      expect(lookup.status()).toBe(404);
      const res = await apiPost(
        page,
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/results/`,
        {
          expected_revision: 0,
          submission_version_id: v.version_id,
          question_id: questionId,
          status: "graded",
        },
      );
      expect(res.status(), `create grade ${v.student_name}`).toBe(201);
    }
  }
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
      const body = (await res.json()) as { questions: OutlineQuestion[] };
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
  const leafA = leaves.find((q) => q.title === LEAF_A_TITLE) ?? leaves[0];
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

async function queueEntry(page: Page, namePart: string): Promise<QueueVersion> {
  const versions = await gradingQueue(page);
  const found = versions.find((v) =>
    v.student_name.toLowerCase().includes(namePart.toLowerCase()),
  );
  expect(found, `queue entry for ${namePart}`).toBeTruthy();
  return found!;
}

function gradingUrl(versionId: number, questionId: number) {
  return `/courses/${courseId}/assignments/${assignmentId}/grading/${versionId}?question=${questionId}`;
}

/** Open a second logged-in browser session (separate context/cookies). */
async function secondSession(
  browser: Browser,
  user: { email: string; password: string },
): Promise<Page> {
  const context = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
  });
  const page = await context.newPage();
  await login(page, user);
  return page;
}

test.describe("grading conflict resolution", () => {
  test.skip(!LIVE, "requires GRADELY_E2E_LIVE=1 and a seeded demo backend");
  test.describe.configure({ mode: "serial" });

  test.beforeEach(async ({ browser }) => {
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

  test("separate questions save independently across two sessions", async ({
    browser,
  }) => {
    test.setTimeout(180_000);
    const taPage = await secondSession(browser, TA);
    const instPage = await secondSession(browser, INSTRUCTOR);
    try {
      // Pick a gradable submission both sessions can open.
      const probeContext = await browser.newContext({
        baseURL: test.info().project.use.baseURL,
      });
      const probe = await probeContext.newPage();
      await login(probe, TA);
      const target = await queueEntry(probe, "emery");
      await probeContext.close();

      await taPage.goto(gradingUrl(target.version_id, leafAId));
      await instPage.goto(gradingUrl(target.version_id, leafBId));
      await expect(
        taPage.getByRole("heading", { name: /Grading —/ }),
      ).toBeVisible();
      await expect(
        instPage.getByRole("heading", { name: /Grading —/ }),
      ).toBeVisible();
      await expect(taPage.getByRole("checkbox").first()).toBeVisible();
      await expect(instPage.getByRole("checkbox").first()).toBeVisible();

      const stamp = Date.now();
      await taPage.getByLabel("Comment").fill(`TA leaf-A note ${stamp}`);
      await instPage.getByLabel("Comment").fill(`Instructor leaf-B note ${stamp}`);
      await taPage.getByRole("button", { name: "Save", exact: true }).click();
      await instPage
        .getByRole("button", { name: "Save", exact: true })
        .click();
      await expect(taPage.getByTestId("save-state")).toHaveAttribute(
        "data-state",
        "saved",
        { timeout: 15_000 },
      );
      await expect(instPage.getByTestId("save-state")).toHaveAttribute(
        "data-state",
        "saved",
        { timeout: 15_000 },
      );

      // Both results persisted — different questions, no interference.
      for (const [qid, note] of [
        [leafAId, `TA leaf-A note ${stamp}`],
        [leafBId, `Instructor leaf-B note ${stamp}`],
      ] as const) {
        const res = await taPage.request.get(
          `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${target.version_id}/results/?question_id=${qid}`,
        );
        expect(res.status(), `result for question ${qid}`).toBe(200);
        const doc = (await res.json()) as { comment: string };
        expect(doc.comment).toBe(note);
      }
    } finally {
      await taPage.context().close();
      await instPage.context().close();
    }
  });

  test("competing same-question edits conflict, compare, and reapply", async ({
    browser,
  }) => {
    test.setTimeout(180_000);
    const taPage = await secondSession(browser, TA);
    const instPage = await secondSession(browser, INSTRUCTOR);
    try {
      const probeContext = await browser.newContext({
        baseURL: test.info().project.use.baseURL,
      });
      const probe = await probeContext.newPage();
      await login(probe, TA);
      const target = await queueEntry(probe, "gray");
      await probeContext.close();

      // Both sessions load the same question BEFORE either saves, so the
      // second writer holds a stale revision.
      await taPage.goto(gradingUrl(target.version_id, leafAId));
      await instPage.goto(gradingUrl(target.version_id, leafAId));
      await expect(taPage.getByRole("checkbox").first()).toBeVisible();
      await expect(instPage.getByRole("checkbox").first()).toBeVisible();

      const stamp = Date.now();
      const taNote = `TA same-question note ${stamp}`;
      const instNote = `Instructor same-question note ${stamp}`;

      // TA saves first — acknowledged.
      await taPage.getByLabel("Comment").fill(taNote);
      await taPage.getByRole("button", { name: "Save", exact: true }).click();
      await expect(taPage.getByTestId("save-state")).toHaveAttribute(
        "data-state",
        "saved",
        { timeout: 15_000 },
      );

      // Instructor's stale save must NOT silently overwrite: 409 →
      // comparison panel showing both versions.
      await instPage.getByLabel("Comment").fill(instNote);
      await instPage
        .getByRole("button", { name: "Save", exact: true })
        .click();
      const panel = instPage.getByTestId("conflict-panel");
      await expect(panel).toBeVisible({ timeout: 15_000 });
      await expect(panel).toContainText(instNote);
      await expect(panel).toContainText(taNote);
      await expect(panel).toContainText("Server rev");

      // Explicit reapply: instructor's preserved edits win by choice.
      await instPage
        .getByRole("button", { name: "Reapply my edits" })
        .click();
      await expect(instPage.getByTestId("save-state")).toHaveAttribute(
        "data-state",
        "saved",
        { timeout: 15_000 },
      );
      await expect(instPage.getByLabel("Comment")).toHaveValue(instNote);

      // Server truth: the instructor's reapplied comment persisted.
      const res = await instPage.request.get(
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${target.version_id}/results/?question_id=${leafAId}`,
      );
      expect(res.status()).toBe(200);
      const doc = (await res.json()) as { comment: string; revision: number };
      expect(doc.comment).toBe(instNote);
      expect(doc.revision).toBeGreaterThanOrEqual(2);
    } finally {
      await taPage.context().close();
      await instPage.context().close();
    }
  });

  test("progress refreshes across sessions and history shows the other grader", async ({
    browser,
  }) => {
    test.setTimeout(120_000);
    const taPage = await secondSession(browser, TA);
    const instPage = await secondSession(browser, INSTRUCTOR);
    const progressRequests: string[] = [];
    instPage.on("request", (r) => {
      if (r.url().includes("/grading/progress/")) progressRequests.push(r.url());
    });
    try {
      const probeContext = await browser.newContext({
        baseURL: test.info().project.use.baseURL,
      });
      const probe = await probeContext.newPage();
      await login(probe, TA);
      const versions = await gradingQueue(probe);
      expect(versions.length, "gradable queue entries").toBeGreaterThan(0);
      const target = versions[0];
      await probeContext.close();

      // Instructor's workspace shows the progress strip with a refresh time.
      await instPage.goto(gradingUrl(target.version_id, leafAId));
      const progressText = instPage.getByText(/Progress: /);
      await expect(progressText).toBeVisible({ timeout: 30_000 });
      await expect(instPage.getByText(/updated/)).toBeVisible();
      const summaryPattern = /Progress: [\d.]+% graded \(\d+\/\d+\)/;
      const beforeSummary = (await progressText.textContent())?.match(
        summaryPattern,
      )?.[0];
      expect(beforeSummary, "initial progress summary").toBeTruthy();
      const baseline = progressRequests.length;
      expect(baseline).toBeGreaterThan(0);

      // TA changes grading STATUS (graded <-> draft) on the same question
      // in a separate session — the progress aggregate counts graded
      // results, so this must move the displayed percentage/count.
      await taPage.goto(gradingUrl(target.version_id, leafAId));
      await expect(taPage.getByRole("checkbox").first()).toBeVisible({
        timeout: 30_000,
      });
      const statusButton = taPage.getByRole("button", {
        name: /Mark graded|Reopen/,
      });
      const statusLabel = (await statusButton.textContent()) ?? "";
      expect(
        /Mark graded|Reopen/.test(statusLabel),
        "status toggle available",
      ).toBe(true);
      await statusButton.click();
      await expect(taPage.getByTestId("save-state")).toHaveAttribute(
        "data-state",
        "saved",
        { timeout: 15_000 },
      );

      // Window focus triggers a progress refetch; the instructor's
      // displayed aggregate must reflect the TA's status change.
      await instPage.evaluate(() => window.dispatchEvent(new Event("focus")));
      await expect
        .poll(() => progressRequests.length, { timeout: 10_000 })
        .toBeGreaterThan(baseline);
      await expect
        .poll(
          async () =>
            (await progressText.textContent())?.match(summaryPattern)?.[0],
          { timeout: 15_000 },
        )
        .not.toBe(beforeSummary);

      // After reloading, the authorized append-only history shows the
      // TA's save alongside the instructor's own entries.
      await instPage.reload();
      await instPage
        .getByRole("button", { name: /Grading history/ })
        .click();
      await expect(
        instPage.getByText(TA.email).first(),
      ).toBeVisible({ timeout: 15_000 });
    } finally {
      await taPage.context().close();
      await instPage.context().close();
    }
  });

  test("next-ungraded reports exhaustion clearly once a leaf is fully graded", async ({
    browser,
  }) => {
    test.setTimeout(120_000);
    const instPage = await secondSession(browser, INSTRUCTOR);
    try {
      const probeContext = await browser.newContext({
        baseURL: test.info().project.use.baseURL,
      });
      const probe = await probeContext.newPage();
      await login(probe, INSTRUCTOR);
      const versions = await gradingQueue(probe);
      expect(versions.length, "gradable queue entries").toBeGreaterThan(0);
      await probeContext.close();

      // Grade leaf B for every gradable version through the real API.
      await gradeLeafEverywhere(instPage, versions, leafBId);

      // Advisory endpoint reports exhaustion for that leaf.
      const exhausted = await instPage.request.get(
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/next-ungraded/?question_id=${leafBId}`,
      );
      expect(exhausted.status()).toBe(200);
      expect(((await exhausted.json()) as { exhausted: boolean }).exhausted).toBe(
        true,
      );

      // In the workspace, "next ungraded" (z) announces exhaustion
      // instead of navigating — the queue snapshot is fresh after load.
      await instPage.goto(gradingUrl(versions[0].version_id, leafBId));
      await expect(instPage.getByRole("checkbox").first()).toBeVisible({
        timeout: 30_000,
      });
      await instPage.keyboard.press("z");
      await expect(
        instPage.getByText("All submissions are graded for this question."),
      ).toBeVisible({ timeout: 10_000 });
    } finally {
      await instPage.context().close();
    }
  });

  test("missing and excluded submissions remain distinct in the matrix", async ({
    browser,
  }) => {
    test.setTimeout(120_000);
    const instPage = await secondSession(browser, INSTRUCTOR);
    const matrixUrl = `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/matrix/`;
    let excludedSubmissionId: number | null = null;
    try {
      // Pick a gradable submitted row and confirm a missing row exists.
      const before = await instPage.request.get(`${matrixUrl}?page_size=200`);
      expect(before.status()).toBe(200);
      const matrix = (await before.json()) as {
        results: {
          submission_id: number;
          state: string;
          gradable: boolean;
        }[];
      };
      const missingRow = matrix.results.find((r) => r.state === "missing");
      const submittedRow = matrix.results.find(
        (r) => r.state === "submitted" && r.gradable,
      );
      expect(missingRow, "a missing roster row").toBeTruthy();
      expect(submittedRow, "a gradable submitted row").toBeTruthy();

      // Instructor excludes the submitted row with a recorded reason.
      const exclude = await apiPost(
        instPage,
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/submissions/${submittedRow!.submission_id}/exclusion/`,
        { reason: "Phase 8 gate check" },
      );
      expect(exclude.status()).toBe(200);
      excludedSubmissionId = submittedRow!.submission_id;

      // The matrix keeps the two states distinct: excluded rows are
      // non-gradable with preserved history; missing rows never had an
      // attempt.
      const after = await instPage.request.get(`${matrixUrl}?page_size=200`);
      const rows = ((await after.json()) as typeof matrix).results;
      const excl = rows.find((r) => r.submission_id === excludedSubmissionId);
      const miss = rows.find((r) => r.submission_id === missingRow!.submission_id);
      expect(excl?.state).toBe("excluded");
      expect(excl?.gradable).toBe(false);
      expect(miss?.state).toBe("missing");
      expect(miss?.gradable).toBe(false);

      // UI evidence: both badges render on the matrix page.
      await instPage.goto(
        `/courses/${courseId}/assignments/${assignmentId}/grading-matrix`,
      );
      await expect(instPage.getByText("Excluded").first()).toBeVisible({
        timeout: 30_000,
      });
      await expect(instPage.getByText("Missing").first()).toBeVisible();
    } finally {
      if (excludedSubmissionId !== null) {
        const reinstate = await instPage.request.delete(
          `/api/v1/courses/${courseId}/assignments/${assignmentId}/submissions/${excludedSubmissionId}/exclusion/`,
          { headers: { "X-CSRFToken": await csrf(instPage) } },
        );
        expect(
          reinstate.status(),
          "reinstate excluded submission during cleanup",
        ).toBe(200);
      }
      await instPage.context().close();
    }
  });
});
