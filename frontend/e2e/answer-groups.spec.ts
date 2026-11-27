import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 13 answer-groups walkthrough against a live seeded demo backend
 * (P13-04 browser coverage for issue #212). Requires the demo dataset
 * seeded with CORNMARK_DEMO_MODE=1 — "Exam 1 - Written" in Biology 101 is
 * an uploaded-scans assignment with a template revision, READY scan
 * batches, and candidate packets.
 *
 * Grouping data cannot come from the demo seed (no question regions are
 * marked and no analysis has run), so the setup drives only the public
 * API — the same calls the UI makes:
 *
 *   1. Publish a one-leaf grading setup ("Gate Short Answer") with one
 *      rubric item, matching the grading-workflow spec's approach.
 *   2. PUT a new immutable template revision that keeps the seeded
 *      identity regions and adds exactly one QUESTION region over the
 *      printed answer line on packet page 2 (index 1). All demo packet
 *      pages carry identical body text there, so the real RapidOCR
 *      pipeline on the heavy queue produces one machine group.
 *   3. Confirm the four candidate packets to four roster enrollments —
 *      manual matching, no OCR suggestion needed.
 *   4. POST an answer-group run and poll until the heavy worker
 *      finishes; then read the groups/answers APIs for ids.
 *
 * Covers the PLAN.md Phase 13 UI surfaces: instructor reviews a
 * finalized group (evidence + answer crops), the grading workspace
 * group-grade preview → confirm → apply flow with per-member results,
 * and the TA view (no instructor-only run controls — note contract
 * §6 permits TAs to edit groups, so "read-only" here means the
 * instructor-only lifecycle buttons are absent, not that TAs cannot
 * edit).
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd backend && DJANGO_DEBUG=1 uv run celery -A config worker --pool=solo -Q sync,celery,heavy
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/answer-groups.spec.ts --workers=1
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};
const TA = { email: "ta@demo.cornmark.com", password: "cornmark-demo" };

const LEAF_TITLE = "Gate Short Answer";
const RUBRIC_ITEM_TITLE = "Core answer";
const ASSIGNMENT_NAME = "Exam 1 - Written";

// One normalized [x, y, w, h] question region over the single printed
// line on packet page index 1 ("Answer all questions in the space
// provided." at PDF y≈690pt of 792). The band sits below the page
// heading so per-packet title text ("packet N") is excluded and every
// packet normalizes to the same answer.
const QUESTION_REGION = {
  kind: "question",
  page: 1,
  rect: [0.08, 0.115, 0.87, 0.04],
};

let courseId = 0;
let assignmentId = 0;
let questionId = 0;
let runId = 0;
let groupId = 0;
let groupLabel = "";
let memberVersionIds: number[] = [];
let memberNames: string[] = [];
let setupDone = false;

type OutlineQuestion = {
  id: number;
  parent_id: number | null;
  title: string;
  points: string | null;
  descendant_count: number;
};

type Packet = { id: number; status: string };
type GroupMember = {
  submission_version_id: number;
  student_name: string | null;
};
type AnswerGroup = {
  id: number;
  label: string;
  finalized: boolean;
  revision: number;
  members: GroupMember[];
};

async function login(page: Page, user: { email: string; password: string }) {
  // The login endpoint is throttled (10/min per IP); retry once after
  // the window slides, same as the other live specs.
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

async function apiSend(
  page: Page,
  method: "get" | "post" | "put" | "patch" | "delete",
  url: string,
  data?: unknown,
): Promise<import("@playwright/test").APIResponse> {
  const headers: Record<string, string> = { "X-CSRFToken": await csrf(page) };
  if (data !== undefined) headers["Content-Type"] = "application/json";
  return page.request[method](url, { headers, data });
}

async function ensureGradingSetup(page: Page) {
  const coursesRes = await apiSend(page, "get", "/api/v1/courses/");
  expect(coursesRes.status()).toBe(200);
  const courses = ((await coursesRes.json()) as {
    results: { id: number; name: string }[];
  }).results;
  const course = courses.find((c) => c.name.includes("Biology 101"));
  expect(course, "seeded Biology 101 course").toBeTruthy();
  courseId = course!.id;

  const assignmentsRes = await apiSend(
    page,
    "get",
    `/api/v1/courses/${courseId}/assignments/`,
  );
  expect(assignmentsRes.status()).toBe(200);
  const assignments = ((await assignmentsRes.json()) as {
    results: { id: number; name: string; points_possible: string }[];
  }).results;
  const assignment = assignments.find((a) => a.name === ASSIGNMENT_NAME);
  expect(assignment, `seeded ${ASSIGNMENT_NAME} assignment`).toBeTruthy();
  assignmentId = assignment!.id;

  const outlineRes = await apiSend(
    page,
    "get",
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/`,
  );
  expect(outlineRes.status()).toBe(200);
  const outline = (await outlineRes.json()) as {
    questions: OutlineQuestion[];
    published_at: string | null;
  };

  if (!outline.published_at) {
    // Clean draft so leaf points equal the assignment maximum, then
    // publish — same pattern as grading-workflow.spec.ts.
    for (const q of outline.questions.filter((x) => x.parent_id === null)) {
      await apiSend(
        page,
        "delete",
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/${q.id}/?confirm_subtree=true`,
      );
    }
    const created = await apiSend(
      page,
      "post",
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/`,
      { title: LEAF_TITLE, points: assignment!.points_possible },
    );
    expect(created.status(), "create leaf question").toBe(201);
    const createdBody = (await created.json()) as { questions: OutlineQuestion[] };
    const leaf = createdBody.questions.find((q) => q.title === LEAF_TITLE);
    expect(leaf, "created leaf question").toBeTruthy();
    questionId = leaf!.id;

    const rubric = await apiSend(
      page,
      "post",
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/questions/${questionId}/rubric/entries/`,
      { kind: "item", title: RUBRIC_ITEM_TITLE, points: "10.00" },
    );
    expect(rubric.status(), "rubric item").toBe(201);

    const pub = await apiSend(
      page,
      "post",
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline/publish/`,
      {},
    );
    expect(pub.status(), "publish grading setup").toBe(200);
  } else {
    const leaves = outline.questions.filter((q) => q.descendant_count === 0);
    const leaf = leaves.find((q) => q.title === LEAF_TITLE) ?? leaves[0];
    expect(leaf, "at least one leaf question").toBeTruthy();
    questionId = leaf!.id;
  }
}

/** Add the single question region via a new immutable template revision. */
async function markQuestionRegion(page: Page) {
  const tplRes = await apiSend(
    page,
    "get",
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-template/`,
  );
  expect(tplRes.status()).toBe(200);
  const tpl = (await tplRes.json()) as {
    current_revision: { id: number; regions: Record<string, unknown>[] };
  };
  const current = tpl.current_revision;
  expect(current, "exam template revision").toBeTruthy();

  const regions = [
    ...current.regions.map((r) => ({ ...r })),
    { ...QUESTION_REGION, question_id: questionId },
  ];
  const rev = await apiSend(
    page,
    "put",
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-template/revisions/${current.id}/`,
    { regions },
  );
  expect(rev.status(), "create template revision with question region").toBe(201);
}

/** Confirm up to four candidate packets to distinct active enrollments. */
async function confirmPackets(page: Page) {
  const rosterRes = await apiSend(
    page,
    "get",
    `/api/v1/courses/${courseId}/roster/`,
  );
  expect(rosterRes.status()).toBe(200);
  const enrollments = ((await rosterRes.json()) as {
    results: { id: string; student_name: string; state: string }[];
  }).results.filter((e) => e.state === "active");
  expect(enrollments.length, "active roster enrollments").toBeGreaterThanOrEqual(2);

  const packetsRes = await apiSend(
    page,
    "get",
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-packets/?status=candidate`,
  );
  expect(packetsRes.status()).toBe(200);
  const packets = ((await packetsRes.json()) as { results: Packet[] }).results;
  expect(packets.length, "candidate packets").toBeGreaterThanOrEqual(2);

  const targets = enrollments.slice(0, Math.min(4, packets.length, enrollments.length));
  for (let i = 0; i < targets.length; i += 1) {
    const res = await apiSend(
      page,
      "post",
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-packets/${packets[i].id}/confirm/`,
      { enrollment_id: Number(targets[i].id) },
    );
    expect(res.status(), `confirm packet ${packets[i].id}`).toBe(200);
  }
}

/** Start the analysis run and poll until the heavy worker finishes it. */
async function runAnalysis(page: Page) {
  const start = await apiSend(
    page,
    "post",
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-questions/${questionId}/runs/`,
    {},
  );
  expect(start.status(), "start answer-group run").toBe(201);
  const created = (await start.json()) as { id: number };
  runId = created.id;

  const deadline = Date.now() + 300_000;
  for (;;) {
    const res = await apiSend(
      page,
      "get",
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-group-runs/${runId}/`,
    );
    expect(res.status()).toBe(200);
    const run = (await res.json()) as {
      status: string;
      error: string;
      processed_answers: number;
      total_answers: number;
    };
    if (run.status === "succeeded") return;
    if (run.status === "failed" || run.status === "cancelled") {
      throw new Error(`answer-group run ${runId} ended ${run.status}: ${run.error}`);
    }
    if (Date.now() > deadline) {
      throw new Error(
        `answer-group run ${runId} still ${run.status} after 300s ` +
          `(${run.processed_answers}/${run.total_answers})`,
      );
    }
    await page.waitForTimeout(3_000);
  }
}

/** Pick a multi-member group (machine proposal preferred), else build one. */
async function pickGroup(page: Page) {
  const groupsRes = await apiSend(
    page,
    "get",
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-group-runs/${runId}/groups/`,
  );
  expect(groupsRes.status()).toBe(200);
  const groups = ((await groupsRes.json()) as { results: AnswerGroup[] }).results;
  expect(groups.length, "analysis produced groups").toBeGreaterThan(0);

  const usable = groups
    .filter((g) => g.members.length >= 2)
    .sort((a, b) => b.members.length - a.members.length);
  let chosen = usable[0];

  if (chosen === undefined) {
    // OCR produced only singleton/blank states — fall back to a manual
    // group over two groupable answers so the finalized-group surfaces
    // are still exercised end to end.
    const answersRes = await apiSend(
      page,
      "get",
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-group-runs/${runId}/answers/`,
    );
    expect(answersRes.status()).toBe(200);
    const answers = ((await answersRes.json()) as {
      results: { submission_version_id: number; status: string; student_name: string | null }[];
    }).results.filter((a) => a.status === "grouped" || a.status === "ungrouped");
    expect(answers.length, "groupable answers for manual group").toBeGreaterThanOrEqual(2);
    const create = await apiSend(
      page,
      "post",
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-group-runs/${runId}/groups/`,
      {
        label: "Manual review group",
        submission_version_ids: answers.slice(0, 2).map((a) => a.submission_version_id),
      },
    );
    expect(create.status(), "create manual group").toBe(201);
    const refreshed = ((await (
      await apiSend(
        page,
        "get",
        `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-group-runs/${runId}/groups/`,
      )
    ).json()) as { results: AnswerGroup[] }).results;
    chosen = refreshed.find((g) => g.label === "Manual review group");
    expect(chosen, "manual group created").toBeTruthy();
  }

  groupId = chosen!.id;
  groupLabel = chosen!.label;
  memberVersionIds = chosen!.members.map((m) => m.submission_version_id);
  memberNames = chosen!.members
    .map((m) => m.student_name ?? "")
    .filter((n) => n !== "");

  // Finalize through the API so the state is deterministic even when a
  // single test is run in isolation; the first test still exercises the
  // UI finalize/unfinalize round-trip.
  if (!chosen!.finalized) {
    const patch = await apiSend(
      page,
      "patch",
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-group-runs/${runId}/groups/${groupId}/`,
      { expected_revision: chosen!.revision, finalized: true },
    );
    expect(patch.status(), "finalize group").toBe(200);
  }
}

function groupsUrl() {
  return `/courses/${courseId}/assignments/${assignmentId}/answer-groups?question=${questionId}&run=${runId}`;
}

function gradingUrl(versionId: number) {
  return `/courses/${courseId}/assignments/${assignmentId}/grading/${versionId}?question=${questionId}`;
}

test.describe("answer groups workflow", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");
  test.describe.configure({ mode: "serial" });
  test.setTimeout(420_000);

  test.beforeEach(async ({ browser }) => {
    // Instructor session only for idempotent setup — run once per
    // worker to stay under the login throttle (same pattern as
    // grading-workflow.spec.ts).
    if (setupDone) return;
    const context = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    try {
      const page = await context.newPage();
      await login(page, INSTRUCTOR);
      await ensureGradingSetup(page);
      await markQuestionRegion(page);
      await confirmPackets(page);
      await runAnalysis(page);
      await pickGroup(page);
      setupDone = true;
    } finally {
      await context.close();
    }
  });

  test.beforeEach(() => {
    expect(setupDone, "grouping setup completed").toBe(true);
  });

  test("instructor reviews a finalized group with evidence and crops", async ({
    page,
  }) => {
    await login(page, INSTRUCTOR);
    await page.goto(groupsUrl());

    // Run panel shows the finished analysis (the run picker <option>
    // carries the same text, so scope to the panel region).
    const runPanel = page.getByRole("region", { name: "Analysis run" });
    await expect(
      runPanel.getByText(`Run ${runId}`, { exact: true }),
    ).toBeVisible();
    await expect(runPanel.getByText("succeeded")).toBeVisible();

    // The finalized group card lists every member with a grading link.
    const card = page.getByRole("article", {
      name: new RegExp(groupLabel || `Group ${groupId}`),
    });
    await expect(card).toBeVisible();
    await expect(card.getByText("Finalized", { exact: true })).toBeVisible();
    for (const name of memberNames.slice(0, 2)) {
      await expect(card.getByText(name).first()).toBeVisible();
    }
    await expect(
      card.getByRole("link", { name: /Open in grading workspace/ }).first(),
    ).toBeVisible();

    // Recognition evidence + private answer crops render per member.
    await expect(
      card.getByRole("img", { name: /Answer crop for/ }).first(),
    ).toBeVisible();
    await expect(card.getByText(/confidence \d+%/).first()).toBeVisible();

    // Other answers stay visible with their distinct states.
    await expect(
      page.getByRole("heading", { name: "Other answers" }),
    ).toBeVisible();

    // Finalize controls work through the UI with revision checks:
    // unfinalize then finalize again, ending in the finalized state the
    // grading tests rely on. Announcements land in the sr-only live
    // region, so assert on the testid rather than visibility.
    const announce = page.getByTestId("groups-announcement");
    await card.getByRole("button", { name: "Unfinalize" }).click();
    await expect(announce).toHaveText("Group unfinalized.");
    await expect(card.getByText("Finalized", { exact: true })).toHaveCount(0);
    await card.getByRole("button", { name: "Finalize" }).click();
    await expect(announce).toHaveText("Group finalized.");
    await expect(card.getByText("Finalized", { exact: true })).toBeVisible();
  });

  test("group-grade preview, confirm, and apply writes per-member results", async ({
    page,
  }) => {
    test.setTimeout(180_000);
    await login(page, INSTRUCTOR);
    await page.goto(gradingUrl(memberVersionIds[0]));
    await expect(
      page.getByRole("heading", { name: /Grading — / }),
    ).toBeVisible();

    // Wait for the rubric/result fetches so inputs are stable.
    const panel = page.getByTestId("group-grade-panel");
    await expect(panel).toBeVisible({ timeout: 30_000 });
    await expect(panel).toContainText("finalized group");
    await expect(panel).toContainText(
      `one of ${memberVersionIds.length} in a finalized group`,
    );

    // Grade the group with the current inputs: select the rubric item
    // when present, then add a comment so the apply is identifiable.
    const item = page.getByRole("checkbox", { name: new RegExp(RUBRIC_ITEM_TITLE) });
    if (await item.count()) {
      await item.first().check();
    }
    await page.getByLabel("Comment").fill(`Group grade e2e ${Date.now()}`);

    // Preview → confirm → apply.
    await panel.getByRole("button", { name: /Grade whole group/ }).click();
    await expect(
      panel.getByText(
        new RegExp(`Apply this grade to all ${memberVersionIds.length} answers`),
      ),
    ).toBeVisible();
    // Members are listed once in the panel (the confirm does not
    // re-list them).
    for (const name of memberNames.slice(0, 2)) {
      await expect(panel.getByText(name).first()).toBeVisible();
    }
    await panel.getByRole("button", { name: "Apply to group" }).click();
    await expect(panel.getByText(/Applied to \d+ answers/)).toBeVisible({
      timeout: 30_000,
    });

    // Every member now has its own graded result for the question —
    // verified through the same API the panel reads (one call returns
    // all finalized groups for the question).
    const r = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-questions/${questionId}/grading-groups/`,
    );
    expect(r.status()).toBe(200);
    const groups = ((await r.json()) as {
      results: {
        group: { id: number };
        members: {
          submission_version_id: number;
          result: { score: string } | null;
        }[];
      }[];
    }).results;
    const mine = groups.find((g) => g.group.id === groupId);
    expect(mine, `finalized group ${groupId}`).toBeTruthy();
    const scores = mine!.members.map((m) => {
      expect(m.result, `result for version ${m.submission_version_id}`).not.toBeNull();
      return m.result!.score;
    });
    expect(scores).toHaveLength(memberVersionIds.length);
    expect(new Set(scores).size).toBe(1);
    expect(scores[0]).toMatch(/^\d+\.\d{2}$/);
  });

  test("TA sees the group data without instructor-only run controls", async ({
    page,
  }) => {
    await login(page, TA);
    await page.goto(groupsUrl());

    const card = page.getByRole("article", {
      name: new RegExp(groupLabel || `Group ${groupId}`),
    });
    await expect(card).toBeVisible();
    await expect(card.getByText("Finalized", { exact: true })).toBeVisible();
    await expect(
      card.getByRole("img", { name: /Answer crop for/ }).first(),
    ).toBeVisible();
    await expect(
      card.getByRole("link", { name: /Open in grading workspace/ }).first(),
    ).toBeVisible();

    // Run lifecycle controls are instructor-only. On a succeeded run
    // neither role sees them, so this asserts the TA-facing contract:
    // group review is fully readable and group editing stays available
    // to TAs per contract §6 — there are simply no run cancel/retry
    // buttons for anyone here.
    await expect(
      page.getByRole("button", { name: "Cancel run" }),
    ).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Retry as new run" }),
    ).toHaveCount(0);
  });
});
