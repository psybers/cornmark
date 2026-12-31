import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 9 gate walkthrough against a live seeded demo backend
 * (P09-GATE browser evidence). Requires the demo dataset seeded with
 * CORNMARK_DEMO_MODE=1 — "Midterm - Written" in Biology 202 is an
 * LMS-imported assignment with one gradable fixture submission and no
 * exam-packet blockers, so review approval and controlled export can
 * run end to end. The export job is executed by a real Celery worker
 * on the sync queue against the fake LMS adapter, which records
 * payloads without contacting any live LMS.
 *
 * Covers the PLAN.md Phase 9 gate UI flow: fully graded eligible work
 * produces review statistics; the instructor approves the current
 * revision; the explicit export writes the approved totals; and the
 * persisted per-student outcome shows Accepted with the approved total.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd backend && DJANGO_DEBUG=1 uv run celery -A config worker -Q sync,celery,extract --pool=threads --concurrency=1
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/review-export.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};

// One additive rubric item worth 45.00 per leaf; selecting it on
// every leaf yields the deterministic approved total 90.00.
const ITEM_POINTS = "45.00";
const EXPECTED_TOTAL = "90.00";

let courseId = 0;
let assignmentId = 0;
let leafIds: number[] = [];
// Rubric item id per leaf, captured for result saves.
let itemIds: number[] = [];

type QueueVersion = {
  version_id: number;
  student_name: string;
  graded_question_ids: number[];
};

type OutlineQuestion = {
  id: number;
  parent_id: number | null;
  title: string;
  points: string | null;
  descendant_count: number;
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

function base(course: number, assignment: number): string {
  return `/api/v1/courses/${course}/assignments/${assignment}`;
}

/** Ensure Biology 202 / Midterm has a published two-leaf grading setup. */
async function ensureGradingSetup(page: Page) {
  const coursesRes = await page.request.get("/api/v1/courses/");
  expect(coursesRes.status()).toBe(200);
  const courses = (await coursesRes.json()).results as {
    id: number;
    name: string;
  }[];
  const course = courses.find((c) => c.name.includes("Biology 202"));
  expect(course, "seeded Biology 202 course").toBeTruthy();
  courseId = course!.id;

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
  assignmentId = assignment!.id;

  const outlineRes = await page.request.get(`${base(courseId, assignmentId)}/outline/`);
  expect(outlineRes.status()).toBe(200);
  const outline = (await outlineRes.json()) as {
    questions: OutlineQuestion[];
    published_at: string | null;
  };

  if (!outline.published_at) {
    for (const q of outline.questions.filter((x) => x.parent_id === null)) {
      await page.request.delete(
        `${base(courseId, assignmentId)}/outline/questions/${q.id}/?confirm_subtree=true`,
        { headers: { "X-CSRFToken": await csrf(page) } },
      );
    }
    const points = ["60.00", "60.00"] as const;
    for (const [i, pts] of points.entries()) {
      const res = await apiPost(page, `${base(courseId, assignmentId)}/outline/questions/`, {
        title: `Gate Leaf ${String.fromCharCode(65 + i)}`,
        points: pts,
      });
      expect(res.status(), `create leaf ${i}`).toBe(201);
    }
    // Publishing requires every leaf to have a ready rubric.
    const preLeaves = (await (
      await page.request.get(`${base(courseId, assignmentId)}/outline/`)
    ).json()) as { questions: OutlineQuestion[] };
    for (const q of preLeaves.questions.filter((x) => x.descendant_count === 0)) {
      const res = await apiPost(
        page,
        `${base(courseId, assignmentId)}/outline/questions/${q.id}/rubric/entries/`,
        { kind: "item", title: "Core answer", points: ITEM_POINTS },
      );
      expect(res.status(), `rubric item for leaf ${q.id}`).toBe(201);
    }
    const pub = await apiPost(page, `${base(courseId, assignmentId)}/outline/publish/`, {});
    expect(pub.status(), "publish grading setup").toBe(200);
  }

  const fresh = (await (
    await page.request.get(`${base(courseId, assignmentId)}/outline/`)
  ).json()) as { questions: OutlineQuestion[] };
  leafIds = fresh.questions
    .filter((q) => q.descendant_count === 0)
    .map((q) => q.id);
  expect(leafIds.length, "at least one leaf question").toBeGreaterThan(0);

  // Capture each leaf's additive rubric item so grading can select it
  // deterministically (45.00 per leaf -> 90.00 total).
  itemIds = [];
  for (const qid of leafIds) {
    const rubricRes = await page.request.get(
      `${base(courseId, assignmentId)}/outline/questions/${qid}/rubric/`,
    );
    expect(rubricRes.status(), `rubric for leaf ${qid}`).toBe(200);
    const rubric = (await rubricRes.json()) as {
      entries: { id: number; kind: string; points: string | null }[];
    };
    const item = rubric.entries.find(
      (e) => e.kind === "item" && e.points === ITEM_POINTS,
    );
    expect(item, `45.00 rubric item for leaf ${qid}`).toBeTruthy();
    itemIds.push(item!.id);
  }
}

/** Grade every gradable queue version on every leaf. */
async function gradeAllVersions(page: Page) {
  const queueRes = await page.request.get(
    `${base(courseId, assignmentId)}/grading/queue/`,
  );
  expect(queueRes.status()).toBe(200);
  const versions = ((await queueRes.json()) as { versions: QueueVersion[] })
    .versions;
  expect(versions.length, "gradable fixture submissions").toBeGreaterThan(0);

  for (const v of versions) {
    for (const [i, qid] of leafIds.entries()) {
      const itemId = itemIds[i];
      const lookup = await page.request.get(
        `${base(courseId, assignmentId)}/grading/versions/${v.version_id}/results/?question_id=${qid}`,
      );
      if (lookup.status() === 200) {
        const doc = (await lookup.json()) as {
          id: number;
          revision: number;
          selected_item_ids?: number[];
        };
        const already =
          Array.isArray(doc.selected_item_ids) &&
          doc.selected_item_ids.includes(itemId);
        const res = await apiPatch(
          page,
          `${base(courseId, assignmentId)}/grading/results/${doc.id}/`,
          {
            expected_revision: doc.revision,
            ...(already ? {} : { selected_item_ids: [itemId] }),
            },
        );
        expect(res.status(), `grade ${v.student_name}/${qid}`).toBe(200);
      } else {
        expect(lookup.status()).toBe(404);
        const res = await apiPost(page, `${base(courseId, assignmentId)}/grading/results/`, {
          expected_revision: 0,
          submission_version_id: v.version_id,
          question_id: qid,
          selected_item_ids: [itemId],
        });
        expect(res.status(), `create grade ${v.student_name}/${qid}`).toBe(201);
      }
    }
  }
}

test.describe("review and export", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("instructor approves the review and exports accepted totals", async ({
    page,
  }) => {
    // The config-wide 30s timeout cannot cover the login throttle retry
    // (up to ~70s), API setup/grading, and the export job poll (90s).
    test.setTimeout(240_000);
    await login(page, INSTRUCTOR);
    await ensureGradingSetup(page);
    await gradeAllVersions(page);

    await page.goto(
      `/courses/${courseId}/exams/${assignmentId}/review`,
    );

    // Review statistics render for the fully graded eligible work.
    await expect(
      page.getByRole("heading", { name: "Review & export" }),
    ).toBeVisible();
    await expect(page.getByText("Fully graded:")).toBeVisible();
    await expect(page.getByText("missing and incomplete work is never counted as zero")).toBeVisible();
    await expect(
      page.getByRole("cell", { name: EXPECTED_TOTAL }).first(),
    ).toBeVisible();

    // Approve the current revision (button hidden if already approved).
    const approveButton = page.getByRole("button", {
      name: "Approve current review",
    });
    if (await approveButton.isVisible()) {
      await approveButton.click();
    }
    await expect(page.getByText(/Approved at revision \d+/)).toBeVisible();

    // Batches list newest-first; scope every assertion to the batch this
    // run just created so repeat runs (which accumulate batches) stay
    // deterministic.
    const exportSection = page
      .locator("div")
      .filter({ has: page.getByRole("heading", { name: "LMS export" }) })
      .last();
    const priorBatchCount = await exportSection.locator("li").count();

    // Explicit instructor export to the bound LMS destination.
    await page
      .getByRole("button", { name: "Export grades to LMS" })
      .click();
    await page
      .getByRole("button", { name: "Yes, export grades" })
      .click();

    // Wait for the history refresh to show the new batch, then for the
    // real worker to drive it to a terminal state.
    await expect(exportSection.locator("li")).toHaveCount(priorBatchCount + 1);
    const newestBatch = exportSection.locator("li").first();
    await expect(newestBatch.getByText("Succeeded")).toBeVisible({
      timeout: 90_000,
    });
    await expect(newestBatch.getByText("1 accepted")).toBeVisible();

    // Expand the batch and verify the per-student outcome.
    await newestBatch
      .getByRole("button", { name: "Show outcomes" })
      .click();
    const outcomes = newestBatch.getByRole("table");
    await expect(outcomes.getByRole("cell", { name: "Accepted" })).toBeVisible();
    await expect(outcomes.getByRole("cell", { name: EXPECTED_TOTAL })).toBeVisible();
  });
});
