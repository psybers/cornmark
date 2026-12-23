import { expect, test, type Page } from "@playwright/test";

/**
 * WCAG reflow verification for the wider staff and learner surfaces
 * (A11Y-18 residual): every major workflow must render at a 320 CSS px
 * viewport — the worst-case width of a 1280px window at 400% browser
 * zoom — without document-level horizontal scrolling, including under
 * the WCAG 1.4.12 text-spacing override. Genuinely two-dimensional
 * content (wide tables, matrices, source code) may scroll inside its
 * own keyboard-accessible region instead (A11Y-20).
 *
 * Requires a live seeded demo backend (see narrow-viewport.spec.ts);
 * the test is strictly read-only. Routes are discovered from whatever
 * the seed provides, so denser seeds automatically exercise denser
 * states.
 *
 * Run:
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/reflow-zoom-pages.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);
const VIEWPORT = { width: 320, height: 800 };

async function login(page: Page, email: string) {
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

/**
 * Visit a route at 320px and assert the document does not scroll
 * horizontally, first in the plain layout and then under the WCAG
 * 1.4.12 text-spacing override (the override inflates glyph advance,
 * which is how content-sized controls and unwrapped rows otherwise
 * force the document sideways).
 */
async function expectReflowed(page: Page, route: string) {
  await page.goto(route);
  await page.waitForLoadState("networkidle").catch(() => {});
  const main = page.getByRole("main");
  await expect(main, `${route} missing <main>`).toBeVisible();
  await expectNoDocumentOverflow(page, route);
  await applyTextSpacingOverride(page);
  await expectNoDocumentOverflow(page, `${route} with text-spacing override`);
}

test.describe("320px reflow across major surfaces", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("staff workflows stay reflowed at 320px under text-spacing overrides", async ({ page }) => {
    test.setTimeout(600_000);
    await page.setViewportSize(VIEWPORT);
    await login(page, "instructor@demo.cornmark.com");

    const coursesRes = await page.request.get("/api/v1/courses/");
    expect(coursesRes.status()).toBe(200);
    const courses = ((await coursesRes.json()) as {
      results: { id: number; name: string }[];
    }).results;
    expect(courses.length, "seeded courses").toBeGreaterThan(0);

    for (const course of courses) {
      const cid = course.id;
      const label = `[${course.name}]`;

      for (const route of [
        `/courses/${cid}`,
        `/courses/${cid}/exams`,
        `/courses/${cid}/assignments`,
        `/courses/${cid}/quizzes`,
        `/courses/${cid}/roster`,
        `/courses/${cid}/settings`,
        `/courses/${cid}/code-projects`,
        `/courses/${cid}/extensions`,
      ]) {
        await expectReflowed(page, `${route} ${label}`);
      }

      // Exam surfaces for every written-exam assignment in the course.
      const assignmentsRes = await page.request.get(`/api/v1/courses/${cid}/assignments/`);
      expect(assignmentsRes.status()).toBe(200);
      const assignments = ((await assignmentsRes.json()) as {
        results: { id: number; name: string }[];
      }).results;
      const exam = assignments.find((a) => a.name.includes("Written"));
      if (exam) {
        for (const route of [
          `/courses/${cid}/exams/${exam.id}/exam-template`,
          `/courses/${cid}/exams/${exam.id}/outline`,
          `/courses/${cid}/exams/${exam.id}/scan-batches`,
          `/courses/${cid}/exams/${exam.id}/verify-matches`,
          `/courses/${cid}/exams/${exam.id}/answer-groups`,
          `/courses/${cid}/exams/${exam.id}/settings`,
          `/courses/${cid}/assignments/${exam.id}/grading-matrix`,
          `/courses/${cid}/assignments/${exam.id}/review`,
        ]) {
          await expectReflowed(page, `${route} ${label}`);
        }
      }

      // PDF-assignment surfaces (template editor + submission review).
      const pdfAssignment = assignments.find((a) => a.name.includes("PDF"));
      if (pdfAssignment) {
        for (const route of [
          `/courses/${cid}/assignments/${pdfAssignment.id}/template`,
          `/courses/${cid}/assignments/${pdfAssignment.id}/outline`,
          `/courses/${cid}/assignments/${pdfAssignment.id}/submissions`,
        ]) {
          await expectReflowed(page, `${route} ${label}`);
        }
      }

      // Quiz surfaces.
      const quizzesRes = await page.request.get(`/api/v1/courses/${cid}/quizzes/`);
      if (quizzesRes.status() === 200) {
        const quizBody = (await quizzesRes.json()) as
          | { id: number }[]
          | { results: { id: number }[] };
        const quizzes = Array.isArray(quizBody) ? quizBody : quizBody.results;
        if (quizzes && quizzes.length > 0) {
          const quizId = quizzes[0].id;
          for (const route of [
            `/courses/${cid}/quizzes/${quizId}`,
            `/courses/${cid}/quizzes/${quizId}/outline`,
            `/courses/${cid}/quizzes/${quizId}/submissions`,
            `/courses/${cid}/quizzes/${quizId}/grading`,
            `/courses/${cid}/quizzes/${quizId}/review`,
            `/courses/${cid}/quizzes/${quizId}/preview`,
          ]) {
            await expectReflowed(page, `${route} ${label}`);
          }
        }
      }

      // Code-project surfaces.
      const projectsRes = await page.request.get(`/api/v1/courses/${cid}/code-projects/`);
      if (projectsRes.status() === 200) {
        const projects = (await projectsRes.json()) as { id: number }[];
        if (projects.length > 0) {
          const projectId = projects[0].id;
          for (const route of [
            `/courses/${cid}/code-projects/${projectId}`,
            `/courses/${cid}/code-projects/${projectId}/tests`,
            `/courses/${cid}/code-projects/${projectId}/grading`,
            `/courses/${cid}/code-projects/${projectId}/review`,
            `/courses/${cid}/code-projects/${projectId}/submissions`,
          ]) {
            await expectReflowed(page, `${route} ${label}`);
          }
          const attemptsRes = await page.request.get(
            `/api/v1/courses/${cid}/code-projects/${projectId}/attempts/`,
          );
          if (attemptsRes.status() === 200) {
            const attempts = (await attemptsRes.json()) as { id: number }[];
            if (attempts.length > 0) {
              await expectReflowed(
                page,
                `/courses/${cid}/code-projects/${projectId}/submissions/${attempts[0].id} ${label}`,
              );
            }
          }
        }
      }
    }

    // Shared staff surfaces outside any single course.
    for (const route of ["/", "/settings", "/help"]) {
      await expectReflowed(page, route);
    }
    const helpRes = await page.goto("/help");
    expect(helpRes?.status()).toBe(200);
    const articleHref = await page.evaluate(() => {
      const link = document.querySelector<HTMLAnchorElement>('main a[href^="/help/"]');
      return link?.getAttribute("href") ?? null;
    });
    if (articleHref) await expectReflowed(page, articleHref);

    // 640 CSS px is the effective layout width of a 1280px-wide window at
    // 200% browser zoom. Spot-check the densest staff surfaces there.
    await page.setViewportSize({ width: 640, height: VIEWPORT.height });
    const first = courses[0];
    const assignmentsRes = await page.request.get(`/api/v1/courses/${first.id}/assignments/`);
    const assignments = ((await assignmentsRes.json()) as {
      results: { id: number; name: string }[];
    }).results;
    const exam = assignments.find((a) => a.name.includes("Written"));
    const spotRoutes = [
      `/courses/${first.id}/roster`,
      `/courses/${first.id}/settings`,
      ...(exam
        ? [
            `/courses/${first.id}/assignments/${exam.id}/grading-matrix`,
            `/courses/${first.id}/assignments/${exam.id}/review`,
          ]
        : []),
    ];
    for (const route of spotRoutes) {
      await page.goto(route);
      await page.waitForLoadState("networkidle").catch(() => {});
      await expectNoDocumentOverflow(page, `${route} at 640px effective width`);
      await applyTextSpacingOverride(page);
      await expectNoDocumentOverflow(page, `${route} at 640px with text-spacing override`);
    }
  });

  test("learner workflows stay reflowed at 320px under text-spacing overrides", async ({ page }) => {
    test.setTimeout(300_000);
    await page.setViewportSize(VIEWPORT);
    await login(page, "blake.student@demo.cornmark.com");

    await expectReflowed(page, "/");
    await expectReflowed(page, "/learner/settings");
    await expectReflowed(page, "/join");
    await expectReflowed(page, "/help");

    // Every seeded piece of coursework linked from the learner home page
    // (exams, PDF assignments, quizzes, code projects).
    await page.goto("/");
    await page.waitForLoadState("networkidle").catch(() => {});
    const hrefs = await page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLAnchorElement>("main a[href]"))
        .map((a) => a.getAttribute("href")!)
        .filter((h) => /^\/learner\/courses\//.test(h)),
    );
    const unique = [...new Set(hrefs)];
    expect(unique.length, "seeded learner coursework links").toBeGreaterThan(0);
    for (const href of unique) {
      await expectReflowed(page, href);
    }
  });

  test("signed-out entry pages stay reflowed at 320px", async ({ page }) => {
    test.setTimeout(120_000);
    await page.setViewportSize(VIEWPORT);
    for (const route of ["/login", "/forgot-password", "/join", "/help"]) {
      await expectReflowed(page, route);
    }
  });
});
