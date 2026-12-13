import { expect, test, type Page } from "@playwright/test";

/**
 * Canvas-import golden path against a live seeded demo backend, using the
 * offline fake provider as the Canvas stand-in (P02 pipeline, P10-06
 * release evidence). Requires CORNMARK_DEMO_MODE=1 demo data and a running
 * Celery worker on the sync queue — the jobs below are real persisted
 * jobs consumed by the worker, not eager calls.
 *
 * Covers the import half of the instructor workflow that the other live
 * specs take as given: connection metadata sync, per-course assignment
 * metadata sync, roster sync, and submission import — then verifies the
 * imported roster, submissions, and cached private PDFs through the API
 * and the roster/matrix UI. A second test continues an imported
 * assignment through outline/rubric publication, TA grading, instructor
 * review approval, and controlled export — the complete offline
 * Canvas-import golden path from TESTING.md.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/lms-import-workflow.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};
const TA = { email: "ta@demo.cornmark.com", password: "cornmark-demo" };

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

async function apiPatch(
  page: Page,
  url: string,
  data: Record<string, unknown>,
) {
  return page.request.patch(url, {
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
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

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
    await expect(page.getByText("Blake Student").first()).toBeVisible();
    await page.goto(
      `/courses/${courseId}/assignments/${assignmentId}/grading-matrix`,
    );
    await expect(page.getByText("Blake Student").first()).toBeVisible();
  });

  test("imported submissions flow through outline, TA grading, review, and export", async ({
    page,
    browser,
  }) => {
    // Login throttle retries, four worker jobs, API grading, the export
    // job poll, and the review UI all share this budget.
    test.setTimeout(300_000);
    await login(page, INSTRUCTOR);

    // Biology 202 / "Midterm - Written" is the second LMS-imported
    // assignment with one gradable fixture submission. Its provider
    // roster lists staff only — enrollments come from referenced
    // submissions — so roster sync is deliberately not re-run here (it
    // would reconcile that enrollment inactive); the import job is the
    // step this path needs, and roster sync is already evidenced on
    // Biology 101 above.
    const coursesRes = await page.request.get("/api/v1/courses/");
    expect(coursesRes.status()).toBe(200);
    const courses = (await coursesRes.json()).results as {
      id: number;
      name: string;
    }[];
    const course = courses.find((c) => c.name.includes("Biology 202"));
    expect(course, "seeded Biology 202 course").toBeTruthy();
    const courseId = course!.id;

    const assignmentsRes = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/`,
    );
    const assignments = (await assignmentsRes.json()).results as {
      id: number;
      name: string;
    }[];
    const assignment = assignments.find((a) => a.name === "Midterm - Written");
    expect(assignment, "seeded Midterm - Written assignment").toBeTruthy();
    const assignmentId = assignment!.id;
    const b = (p: string) =>
      `/api/v1/courses/${courseId}/assignments/${assignmentId}${p}`;

    const importJob = await runCourseJob(
      page,
      courseId,
      "lms.submission_import",
    );
    expect(importJob.status).toBe("succeeded");

    // --- Outline + rubric + publish (API setup; rubric editing itself is
    // covered by rubric-workflow). Two 60-point leaves reach the LMS
    // maximum of 120.00; one 45.00 additive item per leaf yields the
    // deterministic approved total 90.00. ---
    const outlineRes = await page.request.get(`${b("/outline/")}`);
    expect(outlineRes.status()).toBe(200);
    const outline = (await outlineRes.json()) as {
      questions: {
        id: number;
        parent_id: number | null;
        descendant_count: number;
      }[];
      published_at: string | null;
    };
    if (!outline.published_at) {
      for (const q of outline.questions.filter((x) => x.parent_id === null)) {
        await page.request.delete(
          `${b(`/outline/questions/${q.id}/`)}?confirm_subtree=true`,
          { headers: { "X-CSRFToken": await csrf(page) } },
        );
      }
      for (const title of ["Gate Leaf A", "Gate Leaf B"]) {
        const res = await apiPost(page, `${b("/outline/questions/")}`, {
          title,
          points: "60.00",
        });
        expect(res.status(), `create ${title}`).toBe(201);
      }
      const preLeaves = (await (
        await page.request.get(`${b("/outline/")}`)
      ).json()) as { questions: { id: number; descendant_count: number }[] };
      for (const q of preLeaves.questions.filter(
        (x) => x.descendant_count === 0,
      )) {
        const res = await apiPost(
          page,
          `${b(`/outline/questions/${q.id}/rubric/entries/`)}`,
          { kind: "item", title: "Core answer", points: "45.00" },
        );
        expect(res.status(), `rubric item for leaf ${q.id}`).toBe(201);
      }
      const pub = await apiPost(page, `${b("/outline/publish/")}`, {});
      expect(pub.status(), "publish grading setup").toBe(200);
    }

    const fresh = (await (
      await page.request.get(`${b("/outline/")}`)
    ).json()) as {
      questions: { id: number; descendant_count: number }[];
    };
    const leafIds = fresh.questions
      .filter((q) => q.descendant_count === 0)
      .map((q) => q.id);
    expect(leafIds.length).toBeGreaterThan(0);

    const itemIds: number[] = [];
    for (const qid of leafIds) {
      const rubricRes = await page.request.get(
        `${b(`/outline/questions/${qid}/rubric/`)}`,
      );
      const rubric = (await rubricRes.json()) as {
        entries: { id: number; kind: string; points: string | null }[];
      };
      const item = rubric.entries.find(
        (e) => e.kind === "item" && e.points === "45.00",
      );
      expect(item, `45.00 rubric item for leaf ${qid}`).toBeTruthy();
      itemIds.push(item!.id);
    }

    // --- TA grading: a second session grades every gradable version on
    // every leaf through the real results API. ---
    const queueRes = await page.request.get(`${b("/grading/queue/")}`);
    expect(queueRes.status()).toBe(200);
    const versions = (
      (await queueRes.json()) as {
        versions: { version_id: number; student_name: string }[];
      }
    ).versions;
    expect(versions.length, "gradable imported submissions").toBeGreaterThan(0);

    const taContext = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    const taPage = await taContext.newPage();
    try {
      await login(taPage, TA);
      for (const v of versions) {
        for (const [i, qid] of leafIds.entries()) {
          const itemId = itemIds[i];
          const lookup = await taPage.request.get(
            `${b(`/grading/versions/${v.version_id}/results/`)}?question_id=${qid}`,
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
              taPage,
              `${b(`/grading/results/${doc.id}/`)}`,
              {
                expected_revision: doc.revision,
                ...(already ? {} : { selected_item_ids: [itemId] }),
              },
            );
            expect(res.status(), `TA grade ${v.student_name}/${qid}`).toBe(200);
          } else {
            expect(lookup.status()).toBe(404);
            const res = await apiPost(taPage, `${b("/grading/results/")}`, {
              expected_revision: 0,
              submission_version_id: v.version_id,
              question_id: qid,
              selected_item_ids: [itemId],
            });
            expect(res.status(), `TA create grade ${v.student_name}/${qid}`).toBe(
              201,
            );
          }
        }
      }
    } finally {
      await taContext.close();
    }

    // --- Instructor review + controlled export through the UI. ---
    await page.goto(
      `/courses/${courseId}/assignments/${assignmentId}/review`,
    );
    await expect(
      page.getByRole("heading", { name: "Review & export" }),
    ).toBeVisible();
    await expect(
      page.getByRole("cell", { name: "90.00" }).first(),
    ).toBeVisible();

    const approveButton = page.getByRole("button", {
      name: "Approve current review",
    });
    if (await approveButton.isVisible()) {
      await approveButton.click();
    }
    await expect(page.getByText(/Approved at revision \d+/)).toBeVisible();

    const exportSection = page
      .locator("div")
      .filter({ has: page.getByRole("heading", { name: "LMS export" }) })
      .last();
    const priorBatchCount = await exportSection.locator("li").count();
    await page
      .getByRole("button", { name: "Export grades to LMS" })
      .click();
    await page
      .getByRole("button", { name: "Yes, export grades" })
      .click();
    await expect(exportSection.locator("li")).toHaveCount(priorBatchCount + 1);
    const newestBatch = exportSection.locator("li").first();
    await expect(newestBatch.getByText("Succeeded")).toBeVisible({
      timeout: 90_000,
    });
    await expect(newestBatch.getByText("1 accepted")).toBeVisible();
    await newestBatch
      .getByRole("button", { name: "Show outcomes" })
      .click();
    const outcomes = newestBatch.getByRole("table");
    await expect(outcomes.getByRole("cell", { name: "Accepted" })).toBeVisible();
    await expect(outcomes.getByRole("cell", { name: "90.00" })).toBeVisible();
  });
});
