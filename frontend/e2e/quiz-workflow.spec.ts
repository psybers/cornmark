import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 29 quiz lifecycle walkthrough against a live seeded demo backend.
 * Requires the demo dataset seeded with CORNMARK_DEMO_MODE=1 —
 * "Quiz 1 - Cells" in Biology 101 is a published quiz (short-answer,
 * numeric, and multiple-choice auto-graded leaves plus one manual essay
 * leaf, 10 points total) with no attempts, so the full learner → staff →
 * release → LMS-export path runs end to end. The export job is
 * executed by a real Celery worker on the sync queue against the fake
 * LMS adapter, which records payloads without contacting any live LMS.
 *
 * Covers the Phase 29 flow: a new registrant joins via invite approval,
 * takes the quiz (autosave + submit), auto-grading scores the objective
 * leaves, staff grades the essay manually, grades release to the
 * learner, and the instructor exports the approved totals to the LMS.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd backend && DJANGO_DEBUG=1 uv run celery -A config worker -Q sync,celery,extract --pool=threads --concurrency=1
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/quiz-workflow.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};
const QUIZ_STUDENT = {
  email: "quiz.student@demo.cornmark.com",
  password: "cornmark-demo",
};

const QUIZ_TITLE = "Quiz 1 - Cells";

let courseId = 0;
let quizId = 0;

async function login(page: Page, user: { email: string; password: string }) {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.goto("/login");
    await page.getByLabel("Email address").fill(user.email);
    await page.getByLabel("Password").fill(user.password);
    await page.getByRole("button", { name: "Log in" }).click();
    try {
      await expect(page).toHaveURL("/", { timeout: 10_000 });
      return;
    } catch {
      if (attempt === 1) throw new Error("login did not reach the home page");
    }
  }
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

test.describe("Quiz workflow", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");
  // Tests build on shared state (approved learner, submitted attempt,
  // released grades, export batch); serial mode skips dependents on
  // failure instead of cascading.
  test.describe.configure({ mode: "serial" });

  test("staff opens the seeded quiz and sees the export panel", async ({ page }) => {
    // First spec pays the cold Vite compile + page load.
    test.slow();
    await login(page, INSTRUCTOR);
    courseId = await bio101CourseId(page);

    const res = await page.request.get(`/api/v1/courses/${courseId}/quizzes/`);
    expect(res.status()).toBe(200);
    const quizzes = (await res.json()) as {
      id: number;
      assignment_name: string;
      state: string;
    }[];
    const quiz = quizzes.find((q) => q.assignment_name === QUIZ_TITLE);
    expect(quiz, "seeded quiz").toBeTruthy();
    expect(quiz!.state).toBe("published");
    quizId = quiz!.id;

    await page.goto(`/courses/${courseId}/quizzes/${quizId}`);
    // The detail page h1 is "Settings"; the quiz name renders in the
    // course-nav context line.
    await expect(
      page.getByText(/Biology 101.*· Quiz 1 - Cells/),
    ).toBeVisible();

    // The question tree lives on the Outline section page.
    await page.goto(`/courses/${courseId}/quizzes/${quizId}/outline`);
    // Question tree is authored: four leaves across the type mix.
    await expect(page.getByText("Cell structures")).toBeVisible();
    await expect(page.getByText("Explain osmosis")).toBeVisible();

    // Export panel (Review & export section): destination shown, CSV
    // link present, and the export action is visibly disabled with its
    // release prerequisite until grades are released.
    await page.goto(`/courses/${courseId}/quizzes/${quizId}/review`);
    const exportsSection = page.getByRole("region", { name: "LMS export" });
    await expect(exportsSection).toBeVisible();
    await expect(
      exportsSection.getByRole("link", { name: "Download responses CSV" }),
    ).toHaveAttribute("href", `/api/v1/courses/${courseId}/quizzes/${quizId}/responses.csv`);
    await expect(
      exportsSection.getByText(/Release grades to learners before exporting/),
    ).toBeVisible();
    await expect(
      exportsSection.getByRole("button", { name: "Export grades to LMS" }),
    ).toBeDisabled();
  });

  test("new registrant joins via invite approval and takes the quiz", async ({
    page,
    browser,
  }) => {
    // Join + approve + full quiz take/submit is the longest spec step.
    test.setTimeout(120_000);
    await login(page, INSTRUCTOR);

    // Staff invite token (create one if the course has none).
    let inviteRes = await page.request.get(`/api/v1/courses/${courseId}/invite/`);
    if (inviteRes.status() === 404) {
      inviteRes = await apiPost(page, `/api/v1/courses/${courseId}/invite/`, {});
    }
    expect([200, 201]).toContain(inviteRes.status());
    const invite = (await inviteRes.json()) as { token: string };
    expect(invite.token, "course invite token").toBeTruthy();

    // Anonymous join: registration + join request in one call. A fresh
    // browser context keeps the instructor session out of it.
    const anon = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    try {
      const csrfRes = await anon.request.get("/api/v1/auth/csrf/");
      const { csrf_token } = (await csrfRes.json()) as { csrf_token: string };
      const joinRes = await anon.request.post(
        `/api/v1/invites/${invite.token}/join/`,
        {
          data: {
            email: QUIZ_STUDENT.email,
            name: "Quiz Student",
            password: QUIZ_STUDENT.password,
            student_id: "S000002",
          },
          headers: { "X-CSRFToken": csrf_token },
        },
      );
      expect(joinRes.status(), "anonymous join request").toBe(201);
      // Normally "pending"; a retry after a timed-out attempt returns the
      // already-decided request, and an AUTO-mode invite with an
      // unambiguous roster match approves immediately (ADR 0045).
      expect(["pending", "approved"]).toContain(
        ((await joinRes.json()) as { status: string }).status,
      );
    } finally {
      await anon.close();
    }

    // Staff approves the pending request into a roster enrollment
    // (Gray Retry — provider-side only, no login yet). Skipped when the
    // join was already decided (auto-approve or retry).
    const regsRes = await page.request.get(
      `/api/v1/courses/${courseId}/registrations/`,
    );
    expect(regsRes.status()).toBe(200);
    const regs = (await regsRes.json()) as {
      results: { id: string; email: string; status: string }[];
    };
    const pending = regs.results.find(
      (r) => r.email === QUIZ_STUDENT.email && r.status === "pending",
    );
    if (pending) {
      const rosterRes = await page.request.get(
        `/api/v1/courses/${courseId}/roster/`,
      );
      expect(rosterRes.status()).toBe(200);
      const rosterBody = (await rosterRes.json()) as {
        results?: { id: string; student_name: string }[];
      };
      const gray = (rosterBody.results ?? []).find(
        (r) => r.student_name === "Gray Retry",
      );
      expect(gray, "Gray Retry roster enrollment").toBeTruthy();
      const approveRes = await apiPost(
        page,
        `/api/v1/courses/${courseId}/registrations/${pending.id}/approve/`,
        { enrollment_id: Number(gray!.id) },
      );
      expect(approveRes.status(), "approve join request").toBe(200);
    }

    // The approved learner opens the quiz, answers every leaf, and
    // submits. Autosave is debounced; submit flushes pending drafts.
    const learner = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    try {
      const learnerPage = await learner.newPage();
      await login(learnerPage, QUIZ_STUDENT);
      await learnerPage.goto(`/learner/courses/${courseId}/quizzes/${quizId}`);
      await expect(
        learnerPage.getByRole("heading", { name: QUIZ_TITLE }),
      ).toBeVisible();

      // Fresh runs show "Start quiz"; a retry after a partial attempt
      // resumes the in-progress form (or the submitted view) directly.
      // Exact label matching: "Osmosis" would otherwise also match the
      // "Explain osmosis" essay textarea.
      const startButton = learnerPage.getByRole("button", {
        name: "Start quiz",
      });
      const firstField = learnerPage.getByLabel("Cell structures", {
        exact: true,
      });
      const submittedNote = learnerPage.getByText(/^Submitted/);
      await expect(startButton.or(firstField).or(submittedNote)).toBeVisible();
      if (await startButton.isVisible()) {
        await startButton.click();
        await expect(firstField.or(submittedNote)).toBeVisible();
      }

      if (await firstField.isVisible()) {
        await firstField.fill("mitochondria");
        await learnerPage
          .getByLabel("Osmosis", { exact: true })
          .fill("0.7");
        await learnerPage
          .getByRole("radio", { name: "Simple diffusion", exact: true })
          .check();
        await learnerPage
          .getByLabel("Explain osmosis", { exact: true })
          .fill(
            "Water moves toward the side with more solute because it " +
              "lowers the water potential there, so water diffuses down " +
              "its own gradient.",
          );

        await learnerPage
          .getByRole("button", { name: "Submit quiz" })
          .click();
        await learnerPage
          .getByRole("button", { name: "Yes, submit" })
          .click();
      }
      await expect(learnerPage.getByText(/^Submitted/)).toBeVisible();
    } finally {
      await learner.close();
    }
  });

  test("staff grades the essay leaf and releases grades", async ({ page }) => {
    await login(page, INSTRUCTOR);
    await page.goto(`/courses/${courseId}/quizzes/${quizId}/submissions`);

    // Expand the learner's attempt inside the attempts panel. Staff
    // rows show the roster name (Gray Retry), not the login name.
    const attempts = page.getByRole("region", { name: "Quiz attempts" });
    await attempts
      .getByRole("button", { name: /Gray Retry/ })
      .click();

    // Grade the manual essay leaf full marks (2/2). Question rows are
    // the <li> children of the questions <ol>; the attempt row itself is
    // an <li> under a <ul>, so "ol > li" scopes unambiguously.
    const essayLeaf = attempts.locator("ol > li", {
      hasText: "Explain osmosis",
    });
    await expect(essayLeaf).toBeVisible();
    await essayLeaf.getByLabel(/Points for question/).fill("2");
    await essayLeaf.getByRole("button", { name: "Save grade" }).click();
    // "Grade saved." is transient (the row remounts on reload); assert
    // the persisted manual grade summary instead.
    await expect(essayLeaf.getByText(/Manual: 2/)).toBeVisible({
      timeout: 15_000,
    });

    // Release all current grades to learners (Review & export section).
    // Assert the post-release control text specifically — the page also
    // shows "grades are released" hints before release, so a bare
    // /released/i match cannot distinguish success from the pre-state.
    await page.goto(`/courses/${courseId}/quizzes/${quizId}/review`);
    await page
      .getByRole("button", { name: "Release grades to learners" })
      .click();
    await page
      .getByRole("button", { name: "Yes, release grades" })
      .click();
    await expect(page.getByText(/Grades released/)).toBeVisible();
  });

  test("instructor exports released totals to the LMS", async ({ page }) => {
    // The export job runs on the real Celery worker; allow for polling.
    test.setTimeout(90_000);
    await login(page, INSTRUCTOR);
    await page.goto(`/courses/${courseId}/quizzes/${quizId}/review`);

    const exportsSection = page.getByRole("region", { name: "LMS export" });
    const exportButton = exportsSection.getByRole("button", {
      name: "Export grades to LMS",
    });
    await expect(exportButton).toBeVisible({ timeout: 15_000 });
    await exportButton.click();
    await exportsSection
      .getByRole("button", { name: "Yes, export grades" })
      .click();

    // The batch row appears; expand it and wait for the worker to mark
    // the single eligible learner's write accepted.
    const batchRow = exportsSection.getByRole("button", { name: /Batch #\d+/ });
    await expect(batchRow).toBeVisible();
    await batchRow.click();
    await expect(
      exportsSection.getByText("Gray Retry", { exact: true }),
    ).toBeVisible({ timeout: 15_000 });
    await expect(exportsSection.getByText("accepted", { exact: true })).toBeVisible({
      timeout: 60_000,
    });
    // The approved total is the full 10.00 (8 auto + 2 manual).
    await expect(exportsSection.getByText("10.00").first()).toBeVisible();
  });

  test("learner sees the released score", async ({ browser }) => {
    const learner = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    try {
      const learnerPage = await learner.newPage();
      await login(learnerPage, QUIZ_STUDENT);
      await learnerPage.goto(`/learner/courses/${courseId}/quizzes/${quizId}`);
      await expect(
        learnerPage.getByText(/Score 10\.00 \/ 10\.00/),
      ).toBeVisible({ timeout: 15_000 });
      // Per-question released grades are visible too.
      await expect(
        learnerPage.getByText(/Released grade|Score/i).first(),
      ).toBeVisible();
    } finally {
      await learner.close();
    }
  });
});
