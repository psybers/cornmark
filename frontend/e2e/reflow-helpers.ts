import { expect, type Page } from "@playwright/test";

/**
 * Shared helpers for the WCAG reflow/zoom live specs (A11Y-18). All
 * helpers are read-only against the seeded demo backend; API route mocks
 * only make rendered state denser and never write demo data.
 */

export const REFLOW_VIEWPORT = { width: 320, height: 800 };

export async function reflowLogin(page: Page, email = "instructor@demo.cornmark.com") {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.goto("/login");
    await page.getByLabel("Email address").fill(email);
    await page.getByLabel("Password").fill("cornmark-demo");
    await page.getByRole("button", { name: "Log in" }).click();
    try {
      await page.waitForURL((url) => !url.pathname.startsWith("/login"), { timeout: 5_000 });
      return;
    } catch {
      if (attempt === 1) throw new Error("login failed (throttled?)");
      await page.waitForTimeout(65_000);
    }
  }
}

/** Assert that the document itself does not scroll horizontally. */
export async function expectNoDocumentOverflow(page: Page, label: string) {
  const overflow = await page.evaluate(() => {
    const clientWidth = document.documentElement.clientWidth;
    const offenders: string[] = [];
    for (const el of Array.from(document.body.querySelectorAll("*"))) {
      if (!(el instanceof HTMLElement)) continue;
      const style = getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden") continue;
      const rect = el.getBoundingClientRect();
      const overflowXVisible = !["auto", "clip", "hidden", "scroll"].includes(style.overflowX);
      const scrollExcess = overflowXVisible ? el.scrollWidth - el.clientWidth : 0;
      if (rect.right <= clientWidth + 1 && scrollExcess <= 1) continue;
      const text = (el.innerText || el.getAttribute("aria-label") || "")
        .replace(/\s+/g, " ")
        .slice(0, 80);
      offenders.push(
        `${el.tagName.toLowerCase()}.${String(el.className).replace(/\s+/g, ".")} ` +
          `right=${rect.right.toFixed(1)} scroll-excess=${scrollExcess} text="${text}"`,
      );
    }
    return {
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth,
      offenders: offenders.slice(0, 12),
    };
  });
  const detail = overflow.offenders.length
    ? `; possible overflow sources: ${overflow.offenders.join(" | ")}`
    : "";
  expect(
    overflow.scrollWidth,
    `${label}: document scrollWidth ${overflow.scrollWidth} exceeds viewport ${overflow.clientWidth}${detail}`,
  ).toBeLessThanOrEqual(overflow.clientWidth + 1);
}

/** Assert that an overlay's layout box sits inside the viewport horizontally. */
export async function expectWithinViewport(
  page: Page,
  locator: ReturnType<Page["getByRole"]>,
  label: string,
  viewportWidth = REFLOW_VIEWPORT.width,
) {
  const box = await locator.boundingBox();
  expect(box, `${label} has a layout box`).toBeTruthy();
  expect(box!.x, `${label} left edge`).toBeGreaterThanOrEqual(-1);
  expect(
    box!.x + box!.width,
    `${label} right edge (${box!.x + box!.width})`,
  ).toBeLessThanOrEqual(viewportWidth + 1);
}

export async function applyTextSpacingOverride(page: Page) {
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

export const REFLOW_QUESTION_ID = 901;

function outlineDocument() {
  return {
    questions: [
      {
        id: REFLOW_QUESTION_ID,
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
export async function mockDenseGradingWorkspace(page: Page, versionId: number) {
  const QUESTION_ID = REFLOW_QUESTION_ID;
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

export async function demoCourseAndExamVersion(page: Page) {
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

export async function demoProjectAttempt(page: Page, courseId: number) {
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
