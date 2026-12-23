import { expect, test, type Page } from "@playwright/test";

/**
 * WCAG reflow regression checks for the two workflows where the
 * accessibility probe measured document-level horizontal overflow.
 * Requires a live seeded demo backend (see narrow-viewport.spec.ts);
 * the test itself is read-only. API route mocks below only make the
 * rendered state dense enough to exercise every wrapping branch — they
 * do not write demo data.
 *
 * Run:
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/reflow-zoom.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);
const VIEWPORT = { width: 320, height: 800 };
const QUESTION_ID = 901;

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

/** Assert that the document itself does not scroll horizontally. */
async function expectNoDocumentOverflow(page: Page, label: string) {
  const overflow = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(
    overflow.scrollWidth,
    `${label}: document scrollWidth ${overflow.scrollWidth} exceeds viewport ${overflow.clientWidth}`,
  ).toBeLessThanOrEqual(overflow.clientWidth + 1);
}

async function expectWithinViewport(
  page: Page,
  locator: ReturnType<Page["getByRole"]>,
  label: string,
) {
  const box = await locator.boundingBox();
  expect(box, `${label} has a layout box`).toBeTruthy();
  expect(box!.x, `${label} left edge`).toBeGreaterThanOrEqual(-1);
  expect(
    box!.x + box!.width,
    `${label} right edge (${box!.x + box!.width})`,
  ).toBeLessThanOrEqual(VIEWPORT.width + 1);
}

async function applyTextSpacingOverride(page: Page) {
  await page.addStyleTag({
    content: `
      *, *::before, *::after {
        line-height: 1.5 !important;
        letter-spacing: 0.12em !important;
        word-spacing: 0.16em !important;
      }
      p { margin-block-end: 2em !important; }
    `,
  });
}

function outlineDocument() {
  return {
    questions: [
      {
        id: QUESTION_ID,
        parent_id: null,
        title:
          "Question 1: an intentionally long title for narrow viewport reflow verification",
        points: "10.00",
        position: 0,
        depth: 0,
        total_points: "10.00",
        descendant_count: 0,
        rubric_ready: true,
      },
    ],
    summary: {
      leaf_total: "10.00",
      leaf_count: 1,
      question_count: 1,
      points_possible: "10.00",
      points_match: true,
      publish_blockers: [],
    },
    published_at: "2026-01-01T00:00:00Z",
    published_by_email: "instructor@demo.cornmark.com",
    revision: 1,
    grading_started: true,
    supports_answer_groups: true,
  };
}

/**
 * Make the workspace use the densest toolbar/header state: scan ink
 * toggle, page selections, answer-group link, progress metadata, file
 * picker, and a long student/question name. The PDF file itself still
 * comes from the seeded backend, so no fixture upload or mutation is
 * needed.
 */
async function mockDenseGradingWorkspace(page: Page, versionId: number) {
  await page.route(
    /\/api\/v1\/courses\/[^/]+\/assignments\/\d+\/outline\/$/,
    async (route) => {
      await route.fulfill({ json: outlineDocument() });
    },
  );
  await page.route(
    /\/api\/v1\/courses\/[^/]+\/assignments\/\d+\/grading\/progress\/$/,
    async (route) => {
      await route.fulfill({
        json: {
          refreshed_at: new Date().toISOString(),
          leaf_question_count: 1,
          eligible_version_count: 8,
          total_cells: 8,
          draft_count: 1,
          graded_count: 3,
          ungraded_count: 4,
          percent_graded: "37.50",
          per_question: [
            {
              question_id: QUESTION_ID,
              title:
                "Question 1: an intentionally long title for narrow viewport reflow verification",
              draft: 1,
              graded: 3,
              first_grader_emails: ["instructor@demo.cornmark.com"],
              last_grader_emails: ["instructor@demo.cornmark.com"],
            },
          ],
          submissions: {
            eligible: 8,
            missing: 0,
            excluded: 0,
            import_failed: 0,
            pending_replacement: 0,
          },
        },
      });
    },
  );
  await page.route(
    new RegExp(
      `/api/v1/courses/[^/]+/assignments/\\d+/grading/versions/${versionId}/workspace/$`,
    ),
    async (route) => {
      const response = await route.fetch();
      const workspace = (await response.json()) as {
        version: { student_name: string };
        files: {
          id: number;
          filename: string;
          position: number;
          page_count: number | null;
          status: string;
        }[];
        question_regions: Record<string, unknown>;
        results: { question_id: number; status: string | null }[];
        packet_id: number | null;
        packet_page_count: number | null;
        applicable_question_ids: number[] | null;
        page_selections: unknown[];
      };
      workspace.version.student_name =
        "Alexandria Longsurname Doe-Johnson";
      if (workspace.files[0]) {
        workspace.files[0].page_count = 2;
        workspace.files[0].filename =
          "a-very-long-student-submission-file-name-for-reflow.pdf";
        workspace.files.push({
          ...workspace.files[0],
          id: workspace.files[0].id + 100000,
          position: 1,
          filename:
            "a-second-very-long-student-submission-file-name-for-reflow.pdf",
          status: "imported",
        });
      }
      workspace.question_regions = {
        [String(QUESTION_ID)]: [{ page: 0, rect: [0.1, 0.1, 0.8, 0.3] }],
      };
      workspace.results = [{ question_id: QUESTION_ID, status: null }];
      workspace.packet_id = 1;
      workspace.packet_page_count = 2;
      workspace.applicable_question_ids = null;
      workspace.page_selections = [
        {
          question_id: QUESTION_ID,
          title:
            "Question 1: an intentionally long title for narrow viewport reflow verification",
          points: "10.00",
          pages: [1, 2],
        },
      ];
      await route.fulfill({ response, json: workspace });
    },
  );
  await page.route(
    new RegExp(
      `/api/v1/courses/[^/]+/assignments/\\d+/grading/versions/${versionId}/view/\\?question_id=${QUESTION_ID}$`,
    ),
    async (route) => {
      await route.fulfill({ status: 404, json: { detail: "No saved view" } });
    },
  );
  await page.route(
    new RegExp(
      `/api/v1/courses/[^/]+/assignments/\\d+/outline/questions/${QUESTION_ID}/rubric/$`,
    ),
    async (route) => {
      await route.fulfill({
        json: {
          scoring_mode: "manual",
          manual_base: "10.00",
          allow_negative: false,
          allow_over_max: false,
          ready: true,
          entries: [],
        },
      });
    },
  );
  await page.route(
    new RegExp(
      `/api/v1/courses/[^/]+/assignments/\\d+/grading/versions/${versionId}/results/\\?question_id=${QUESTION_ID}$`,
    ),
    async (route) => {
      await route.fulfill({ status: 404, json: { detail: "No result" } });
    },
  );
  await page.route(
    new RegExp(
      `/api/v1/courses/[^/]+/assignments/\\d+/grading/questions/${QUESTION_ID}/comments/$`,
    ),
    async (route) => {
      await route.fulfill({ json: [] });
    },
  );
  await page.route(
    new RegExp(
      `/api/v1/courses/[^/]+/assignments/\\d+/answer-questions/${QUESTION_ID}/grading-groups/\\?`,
    ),
    async (route) => {
      await route.fulfill({ json: { results: [] } });
    },
  );
}

async function demoCourseAndExamVersion(page: Page) {
  const coursesRes = await page.request.get("/api/v1/courses/");
  expect(coursesRes.status()).toBe(200);
  const courses = (await coursesRes.json()).results as { id: number; name: string }[];
  const course = courses.find((c) => c.name.includes("Biology 202"));
  expect(course, "seeded Biology 202 course").toBeTruthy();

  const assignmentsRes = await page.request.get(`/api/v1/courses/${course!.id}/assignments/`);
  expect(assignmentsRes.status()).toBe(200);
  const assignments = (await assignmentsRes.json()).results as { id: string; name: string }[];
  const assignment = assignments.find((a) => a.name === "Midterm - Written");
  expect(assignment, "seeded Midterm - Written assignment").toBeTruthy();

  const queueRes = await page.request.get(
    `/api/v1/courses/${course!.id}/assignments/${assignment!.id}/grading/queue/`,
  );
  expect(queueRes.status()).toBe(200);
  const versions = ((await queueRes.json()) as {
    versions: { version_id: number }[];
  }).versions;
  expect(versions.length, "seeded grading queue").toBeGreaterThan(0);
  return {
    courseId: course!.id,
    assignmentId: Number(assignment!.id),
    versionId: versions[0].version_id,
  };
}

async function demoProjectAttempt(page: Page, courseId: number) {
  const projectsRes = await page.request.get(`/api/v1/courses/${courseId}/code-projects/`);
  expect(projectsRes.status()).toBe(200);
  const projects = (await projectsRes.json()) as {
    id: number;
    assignment_name: string;
  }[];
  const project = projects.find((p) => p.assignment_name === "Project 1 - Python") ?? projects[0];
  expect(project, "seeded code project").toBeTruthy();

  const attemptsRes = await page.request.get(
    `/api/v1/courses/${courseId}/code-projects/${project.id}/attempts/`,
  );
  expect(attemptsRes.status()).toBe(200);
  const attempts = (await attemptsRes.json()) as { id: number }[];
  expect(attempts.length, "seeded project attempt").toBeGreaterThan(0);
  return { projectId: project.id, attemptId: attempts[0].id };
}

test.describe("320px reflow regressions", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("grading workspace and code-project attempt detail stay reflowed", async ({ page }) => {
    test.setTimeout(180_000);
    await page.setViewportSize(VIEWPORT);
    await login(page);
    const { courseId, assignmentId, versionId } = await demoCourseAndExamVersion(page);
    await mockDenseGradingWorkspace(page, versionId);

    await page.goto(`/courses/${courseId}/assignments/${assignmentId}/grading/${versionId}`);
    await expect(page.getByRole("heading", { name: /Grading —/ })).toBeVisible();
    await expect(page.getByRole("toolbar", { name: "PDF controls" })).toBeVisible();
    // These controls only appear together in the dense scan/page-selection
    // state, so their presence proves the regression fixture is active.
    await expect(page.getByLabel("Submission file")).toBeVisible();
    await expect(page.getByRole("switch", { name: "Ink: original" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Save view" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Page selections" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Answer groups" })).toBeVisible();
    await expectNoDocumentOverflow(page, "dense exam grading workspace");
    await expectWithinViewport(
      page,
      page.getByRole("toolbar", { name: "PDF controls" }),
      "PDF controls toolbar",
    );
    await applyTextSpacingOverride(page);
    await expectNoDocumentOverflow(page, "exam grading workspace with text-spacing overrides");

    const { projectId, attemptId } = await demoProjectAttempt(page, courseId);
    const attemptBase =
      `/api/v1/courses/${courseId}/code-projects/${projectId}/attempts/${attemptId}`;
    await page.route(`${attemptBase}/files/`, async (route) => {
      const text =
        "def add(left, right):\n" +
        "    return left + right\n\n" +
        "print(add(1, 2))\n";
      await route.fulfill({
        json: { files: [{ path: "src/main.py", size: text.length, text }] },
      });
    });
    await page.route(`${attemptBase}/annotations/`, async (route) => {
      if (route.request().method() === "GET") await route.fulfill({ json: [] });
      else await route.continue();
    });

    await page.goto(`/courses/${courseId}/code-projects/${projectId}/submissions/${attemptId}`);
    await expect(
      page.getByRole("heading", { name: /attempt \d+/ }),
    ).toBeVisible();
    await expect(page.getByRole("heading", { name: "Manual criteria" })).toBeVisible();
    await expectNoDocumentOverflow(page, "code-project attempt detail");

    const manualRegion = page.getByRole("region", { name: "Manual criteria table" });
    const manualTable = manualRegion.locator("table");
    const tableMetrics = await manualTable.evaluate((table) => ({
      scrollWidth: table.scrollWidth,
      width: table.getBoundingClientRect().width,
      wrapperWidth: table.parentElement?.clientWidth ?? 0,
    }));
    expect(
      tableMetrics.scrollWidth,
      "manual criteria table should stack rather than scroll at 320px",
    ).toBeLessThanOrEqual(tableMetrics.wrapperWidth + 1);
    // Because the stacked content fits, the A11Y-20 scroll region remains
    // inert rather than adding a useless keyboard stop.
    expect(
      await manualRegion.getAttribute("tabindex"),
      "manual criteria scroll region should be inert when stacked content fits",
    ).toBeNull();
    const regionMetrics = await manualRegion.evaluate((region) => ({
      scrollWidth: region.scrollWidth,
      clientWidth: region.clientWidth,
    }));
    expect(
      regionMetrics.scrollWidth,
      "manual criteria scroll region should not overflow horizontally in stacked mode",
    ).toBeLessThanOrEqual(regionMetrics.clientWidth + 1);

    await page.getByRole("button", { name: "Debug" }).click();
    const debugDialog = page.getByRole("dialog", { name: /Debug — attempt/ });
    await expect(debugDialog).toBeVisible();
    await expectWithinViewport(page, debugDialog, "debug dialog");
    await page.keyboard.press("Escape");
    await expect(debugDialog).toBeHidden();

    // Select a few characters in the mocked source file and confirm the
    // floating annotation editor stays inside the viewport and remains
    // Escape-dismissible at the narrow width.
    await page.evaluate(() => {
      const pre = document.querySelector("pre.source-viewer");
      if (!pre) throw new Error("source viewer missing");
      const walker = document.createTreeWalker(pre, NodeFilter.SHOW_TEXT);
      const first = walker.nextNode();
      if (!first || !first.textContent) throw new Error("source text missing");
      const range = document.createRange();
      range.setStart(first, 0);
      range.setEnd(first, Math.min(5, first.textContent.length));
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
      pre.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    });
    const editor = page.getByRole("dialog", { name: /^Annotating / });
    await expect(editor).toBeVisible();
    await expectWithinViewport(page, editor, "floating Markdown editor");
    await applyTextSpacingOverride(page);
    await expectNoDocumentOverflow(page, "code-project attempt with text-spacing overrides");
    await expectWithinViewport(
      page,
      editor,
      "floating Markdown editor with text-spacing overrides",
    );
    await page.keyboard.press("Escape");
    await expect(editor).toBeHidden();

    // 640 CSS px is the effective layout width of a 1280px-wide window at
    // 200% browser zoom (320px likewise represents the 400% worst case).
    // This does not replace manual zoom review, but guards the responsive
    // breakpoint behavior under the same narrow-layout constraint.
    await page.setViewportSize({ width: 640, height: VIEWPORT.height });
    await expectNoDocumentOverflow(
      page,
      "code-project attempt detail at 640px effective width",
    );
  });
});
