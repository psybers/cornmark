import { expect, test, type Page } from "@playwright/test";

/**
 * Canvas-import golden path against a live seeded demo backend, using the
 * offline fake provider as the Canvas stand-in (P02 pipeline, P10-06
 * release evidence). Requires GRADELY_DEMO_MODE=1 demo data and a running
 * Celery worker on the sync queue — the jobs below are real persisted
 * jobs consumed by the worker, not eager calls.
 *
 * Covers the import half of the instructor workflow that the other live
 * specs take as given: connection metadata sync, per-course assignment
 * metadata sync, roster sync, and submission import — then verifies the
 * imported roster, submissions, and cached private PDFs through the API
 * and the roster/matrix UI.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 GRADELY_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && GRADELY_E2E_LIVE=1 pnpm exec playwright test e2e/lms-import-workflow.spec.ts
 */

const LIVE = Boolean(process.env.GRADELY_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.gradely.test",
  password: "gradely-demo",
};

type Job = {
  id: number;
  kind: string;
  status: string;
  total_items: number;
  completed_items: number;
  error: string | null;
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
) {
  return page.request.post(url, {
    data,
    headers: { "X-CSRFToken": await csrf(page) },
  });
}

async function demoCourseAndAssignment(page: Page) {
  const coursesRes = await page.request.get("/api/v1/courses/");
  expect(coursesRes.status()).toBe(200);
  const courses = (await coursesRes.json()).results as {
    id: number;
    name: string;
  }[];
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

async function waitForJob(
  page: Page,
  jobUrl: string,
  jobId: number,
  label: string,
): Promise<Job> {
  const deadline = Date.now() + 90_000;
  let last: Job | null = null;
  while (Date.now() < deadline) {
    const res = await page.request.get(jobUrl);
    expect(res.status()).toBe(200);
    const body = (await res.json()) as { results?: Job[] } | Job[];
    const jobs = Array.isArray(body) ? body : (body.results ?? []);
    last = jobs.find((j) => j.id === jobId) ?? null;
    if (last && ["succeeded", "failed", "cancelled"].includes(last.status)) {
      expect(last.status, `${label} job ${jobId}: ${last.error ?? ""}`).toBe(
        "succeeded",
      );
      return last;
    }
    await page.waitForTimeout(500);
  }
  throw new Error(`Timed out waiting for ${label} job ${jobId}: ${JSON.stringify(last)}`);
}

/** Start a course-scoped job and wait for the worker to finish it. */
async function runCourseJob(
  page: Page,
  courseId: number,
  kind: string,
): Promise<Job> {
  const res = await apiPost(page, `/api/v1/courses/${courseId}/jobs/`, { kind });
  expect([200, 201], `start ${kind}`).toContain(res.status());
  const job = (await res.json()) as Job;
  return waitForJob(
    page,
    `/api/v1/courses/${courseId}/jobs/`,
    job.id,
    kind,
  );
}

test.describe("LMS import golden path", () => {
  test.skip(!LIVE, "requires GRADELY_E2E_LIVE=1 and a seeded demo backend");

  test("instructor syncs connection, roster, and submission PDFs end to end", async ({
    page,
  }) => {
    test.setTimeout(180_000);
    await login(page, INSTRUCTOR);
    const { courseId, assignmentId } = await demoCourseAndAssignment(page);

    // --- Connect: the seeded fake connection stands in for Canvas. ---
    const connectionsRes = await page.request.get("/api/v1/lms/connections/");
    expect(connectionsRes.status()).toBe(200);
    const connections = (await connectionsRes.json()).results as {
      id: number;
      provider: string;
      status: string;
    }[];
    const connection = connections.find((c) => c.provider === "fake");
    expect(connection, "seeded fake LMS connection").toBeTruthy();
    expect(connection!.status).toBe("active");

    // --- Connection metadata sync: provider course discovery. ---
    const connSync = await page.request.post(
      `/api/v1/lms/connections/${connection!.id}/sync/`,
      { headers: { "X-CSRFToken": await csrf(page) } },
    );
    expect([200, 201]).toContain(connSync.status());
    const connJob = (await connSync.json()) as Job;
    await waitForJob(
      page,
      `/api/v1/lms/connections/${connection!.id}/jobs/`,
      connJob.id,
      "lms.connection_metadata",
    );

    // --- Course-scoped syncs, each a real worker job. ---
    const metadataJob = await runCourseJob(page, courseId, "lms.course_metadata");
    expect(metadataJob.status).toBe("succeeded");

    const rosterJob = await runCourseJob(page, courseId, "lms.roster_sync");
    expect(rosterJob.status).toBe("succeeded");

    const importJob = await runCourseJob(
      page,
      courseId,
      "lms.submission_import",
    );
    expect(importJob.status).toBe("succeeded");

    // The demo seed already caches fixture PDFs as IMPORTED, so a
    // re-import finds no PENDING files and chains no lms.file_import job —
    // the pending→download path is covered by backend job tests instead.
    // Servability of the cached private PDFs is asserted below.

    // --- Roster: provider identities landed as Student/Enrollment rows. ---
    const rosterRes = await page.request.get(`/api/v1/courses/${courseId}/roster/`);
    expect(rosterRes.status()).toBe(200);
    const roster = (await rosterRes.json()).results as {
      student_name: string;
    }[];
    expect(roster.length).toBeGreaterThanOrEqual(6);
    expect(roster.map((r) => r.student_name)).toContain("Blake Student");

    // --- Matrix: imported submissions are visible, none failed import. ---
    const matrixRes = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/matrix/`,
    );
    expect(matrixRes.status()).toBe(200);
    const matrix = (await matrixRes.json()) as {
      count: number;
      summary: { import_failed: number };
      results: { student_name: string; version_id: number | null }[];
    };
    expect(matrix.count).toBeGreaterThanOrEqual(6);
    expect(matrix.summary.import_failed).toBe(0);
    // Four fixture learners submitted Exam 1 (one with a replacement
    // attempt); the rest are legitimately missing/pending with no version.
    const versioned = matrix.results.filter((r) => r.version_id !== null);
    expect(versioned.length).toBeGreaterThanOrEqual(4);
    expect(
      versioned.some((r) => r.student_name === "Blake Student"),
    ).toBe(true);

    // --- Private PDFs: every file on a gradable version is imported and
    // downloads through the authorized private-file endpoint. ---
    const gradable = matrix.results.find((r) => r.version_id !== null)!;
    const workspaceRes = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${gradable.version_id}/workspace/`,
    );
    expect(workspaceRes.status()).toBe(200);
    const workspace = (await workspaceRes.json()) as {
      files: { id: number; status: string }[];
    };
    expect(workspace.files.length).toBeGreaterThan(0);
    for (const file of workspace.files) {
      expect(file.status).toBe("imported");
      const fileRes = await page.request.get(
        `/api/v1/courses/${courseId}/submission-files/${file.id}/`,
      );
      expect(fileRes.status(), `download file ${file.id}`).toBe(200);
      expect(fileRes.headers()["content-type"]).toContain("application/pdf");
    }

    // --- UI spot-checks: roster and matrix render the imported data. ---
    await page.goto(`/courses/${courseId}/roster`);
    await expect(page.getByText("Blake Student")).toBeVisible();
    await page.goto(
      `/courses/${courseId}/assignments/${assignmentId}/grading-matrix`,
    );
    await expect(page.getByText("Blake Student").first()).toBeVisible();
  });
});
