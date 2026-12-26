import { expect, test, type Locator, type Page } from "@playwright/test";

import {
  applyTextSpacingOverride,
  demoCourseAndExamVersion,
  expectNoDocumentOverflow,
  expectWithinViewport,
  mockDenseGradingWorkspace,
  REFLOW_VIEWPORT,
  reflowLogin,
} from "./reflow-helpers";

/**
 * WCAG reflow verification for OPEN overlays (A11Y-18 residual): dialogs,
 * popovers, lightboxes, and floating panels must stay inside the viewport,
 * keep their primary actions visible/operable, and remain dismissible at a
 * 320 CSS px viewport — the worst-case width of a 1280px window at 400%
 * browser zoom (640px likewise represents 200%). The spec is strictly
 * read-only: every dialog is opened and then cancelled/dismissed without
 * confirming any mutation, and API route mocks only densify rendered
 * state.
 *
 * Run:
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/reflow-zoom-dialogs.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);
const VIEWPORT = REFLOW_VIEWPORT;

async function expectOpenOverlayContract(
  page: Page,
  dialog: Locator,
  label: string,
  { checkDocumentOverflow = true }: { checkDocumentOverflow?: boolean } = {},
) {
  await expect(dialog, `${label} opens`).toBeVisible();
  await expectWithinViewport(page, dialog, label);
  if (checkDocumentOverflow) {
    await expectNoDocumentOverflow(page, `${label} open`);
  }
  // Operable: at least one enabled control inside the overlay is visible.
  const controls = dialog.locator("button, select, input, textarea, a[href]");
  const firstVisible = controls.first();
  await expect(firstVisible, `${label} has operable controls`).toBeVisible();
  await expect(firstVisible, `${label} controls stay enabled`).toBeEnabled();
}

test.describe("320px reflow of open dialogs and overlays", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

  test("staff creation, roster, confirm, and grading overlays fit the viewport", async ({ page }) => {
    test.setTimeout(300_000);
    await page.setViewportSize(VIEWPORT);
    await reflowLogin(page);

    const coursesRes = await page.request.get("/api/v1/courses/");
    const courses = ((await coursesRes.json()) as {
      results: { id: number; name: string }[];
    }).results;
    const course = courses.find((c) => c.name.includes("Biology 101")) ?? courses[0];
    expect(course, "seeded course").toBeTruthy();
    const cid = course.id;

    // --- Creation dialog: New assignment (direct-upload) ----------------
    await page.goto(`/courses/${cid}/assignments`);
    await page.getByRole("button", { name: "New assignment" }).click();
    const assignmentDialog = page.getByRole("dialog", { name: "New assignment" });
    await expectOpenOverlayContract(page, assignmentDialog, "new-assignment dialog");
    await expect(
      assignmentDialog.getByRole("button", { name: "Create assignment" }),
      "primary creation action visible at 320px",
    ).toBeVisible();
    await applyTextSpacingOverride(page);
    await expectNoDocumentOverflow(page, "new-assignment dialog with text-spacing override");
    await expectWithinViewport(
      page,
      assignmentDialog,
      "new-assignment dialog with text-spacing override",
    );
    await page.keyboard.press("Escape");
    await expect(assignmentDialog).toBeHidden();

    // --- Creation dialog: New quiz ---------------------------------------
    await page.goto(`/courses/${cid}/quizzes?new=1`);
    const quizDialog = page.getByRole("dialog", { name: "New quiz" });
    await expectOpenOverlayContract(page, quizDialog, "new-quiz dialog");
    await expect(
      quizDialog.getByRole("button", { name: "Create quiz" }),
      "primary creation action visible at 320px",
    ).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(quizDialog).toBeHidden();

    // --- Roster management dialog (ModalDialog consumer) -----------------
    await page.goto(`/courses/${cid}/roster`);
    await page.waitForLoadState("networkidle").catch(() => {});
    const addPerson = page.getByRole("button", { name: "Add person" });
    await expect(addPerson, "roster Add person action").toBeVisible();
    {
      await addPerson.click();
      const addDialog = page.getByRole("dialog");
      await expectOpenOverlayContract(page, addDialog, "manual roster add dialog");
      await page.keyboard.press("Escape");
      await expect(addDialog).toBeHidden();

      // --- Confirm-destructive dialog: roster row removal ---------------
      const deleteButton = page.getByRole("button", { name: "Delete" }).first();
      if (await deleteButton.isVisible().catch(() => false)) {
        await deleteButton.click();
        const confirmDialog = page.getByRole("dialog", { name: /^Remove / });
        await expectOpenOverlayContract(page, confirmDialog, "roster removal confirm dialog");
        await expect(
          confirmDialog.getByRole("button", { name: "Cancel" }),
          "destructive confirm cancel control",
        ).toBeVisible();
        // Cancel rather than confirm: the spec never mutates demo data.
        await confirmDialog.getByRole("button", { name: "Cancel" }).click();
        await expect(confirmDialog).toBeHidden();
      }
    }

    // --- Grading workspace overlays: page selections + shortcut help -----
    const { courseId, assignmentId, versionId } = await demoCourseAndExamVersion(page);
    await mockDenseGradingWorkspace(page, versionId);
    await page.goto(`/courses/${courseId}/assignments/${assignmentId}/grading/${versionId}`);
    await expect(page.getByRole("heading", { name: /Grading —/ })).toBeVisible();

    await page.getByRole("button", { name: "Page selections" }).click();
    const selectionsDialog = page.getByRole("dialog", { name: "Question page selections" });
    await expectOpenOverlayContract(page, selectionsDialog, "page-selections dialog");
    await applyTextSpacingOverride(page);
    await expectWithinViewport(
      page,
      selectionsDialog,
      "page-selections dialog with text-spacing override",
    );
    await page.keyboard.press("Escape");
    await expect(selectionsDialog).toBeHidden();

    // The keyboard-shortcut help dialog opens with "?" from the workspace.
    await page.keyboard.press("?");
    const shortcutDialog = page.getByRole("dialog", { name: "Keyboard shortcuts" });
    await expectOpenOverlayContract(page, shortcutDialog, "grading shortcut help dialog");
    await expectNoDocumentOverflow(page, "shortcut help dialog open");
    await page.keyboard.press("Escape");
    await expect(shortcutDialog).toBeHidden();

    // --- PDF viewer dialog over a seeded scan batch (when available) -----
    // The scan workflow lives on whichever written exam the seed populated,
    // so discover it across courses rather than assuming a fixed one.
    let scanExam: { courseId: number; assignmentId: number } | null = null;
    for (const c of courses) {
      const asgRes = await page.request.get(`/api/v1/courses/${c.id}/assignments/`);
      if (asgRes.status() !== 200) continue;
      const asgList = ((await asgRes.json()) as {
        results: { id: number; name: string }[];
      }).results;
      for (const a of asgList.filter((x) => x.name.includes("Written"))) {
        const batchesRes = await page.request.get(
          `/api/v1/courses/${c.id}/assignments/${a.id}/exam-batches/`,
        );
        if (batchesRes.status() !== 200) continue;
        const batchesBody = (await batchesRes.json()) as { results?: { id: number }[] };
        if ((batchesBody.results ?? []).length > 0) {
          scanExam = { courseId: c.id, assignmentId: Number(a.id) };
          break;
        }
      }
      if (scanExam) break;
    }
    expect(scanExam, "seed provides a written exam with scan batches").toBeTruthy();
    if (scanExam) {
      {
        await page.goto(`/courses/${scanExam.courseId}/exams/${scanExam.assignmentId}/scan-batches`);
        await page.waitForLoadState("networkidle").catch(() => {});
        // Expand the first batch, then the first packet, then open a page
        // in the full-screen PDF viewer dialog.
        const batchButton = page.getByRole("button", { name: /Batch \d+|\.pdf/i }).first();
        await expect(batchButton, "seeded scan batch is listed").toBeVisible();
        {
          await batchButton.click();
          const packetButton = page.getByRole("button", { name: /Packet \d+/ }).first();
          await expect(packetButton, "seeded batch contains split packets").toBeVisible();
          {
            await packetButton.click();
            const thumb = page.getByRole("button", { name: /page 1 \(source page/ }).first();
            await expect(thumb, "packet page thumbnail").toBeVisible();
            {
              await thumb.click();
              const viewer = page.getByRole("dialog", { name: /PDF viewer/ });
              await expect(viewer, "PDF viewer dialog opens").toBeVisible();
              // Full-screen fixed layout: it must not introduce document
              // overflow and its controls must stay reachable at 320px.
              await expectNoDocumentOverflow(page, "PDF viewer dialog open");
              await expect(
                viewer.getByRole("button", { name: "Close PDF viewer" }),
                "PDF viewer close control",
              ).toBeVisible();
              await expect(
                viewer.getByRole("button", { name: "Zoom in" }),
                "PDF viewer zoom control",
              ).toBeVisible();
              await page.keyboard.press("Escape");
              await expect(viewer).toBeHidden();
            }
          }
        }
      }
    }

    // --- Screenshot lightbox in help articles ----------------------------
    await page.goto("/help/exam-grading-workflow");
    await page.waitForLoadState("networkidle").catch(() => {});
    const enlarge = page.getByRole("button", { name: /^Enlarge image/ }).first();
    await enlarge.scrollIntoViewIfNeeded();
    await expect(enlarge, "help article embeds a zoomable screenshot").toBeVisible();
    {
      await enlarge.click();
      // The lightbox is a full-screen overlay; assert no document overflow
      // and that it remains dismissible at 320px.
      await expectNoDocumentOverflow(page, "screenshot lightbox open");
      const lightboxClose = page.getByRole("button", { name: /Close/ }).last();
      await expect(lightboxClose, "lightbox close control visible").toBeVisible();
      await page.keyboard.press("Escape");
      await expect(lightboxClose, "lightbox closes on Escape").toBeHidden();
      await expectNoDocumentOverflow(page, "after lightbox closes");
    }
  });

  test("core workflow controls stay present and operable at zoom-equivalent widths", async ({
    page,
  }) => {
    test.setTimeout(300_000);
    // 320 CSS px is the exact layout width of a 1280px window at 400%
    // browser zoom; 640px likewise represents 200%. Browser zoom rescales
    // CSS pixels themselves, so these widths ARE the zoom layout — this
    // test pins control presence/operability, the no-loss-of-functionality
    // half of the WCAG 1.4.4/1.4.10 evidence.
    for (const width of [320, 640]) {
      await page.setViewportSize({ width, height: VIEWPORT.height });
      await reflowLogin(page);
      const { courseId, assignmentId, versionId } = await demoCourseAndExamVersion(page);
      await mockDenseGradingWorkspace(page, versionId);

      // Grading workspace: every primary control reachable and enabled.
      await page.goto(`/courses/${courseId}/assignments/${assignmentId}/grading/${versionId}`);
      await expect(page.getByRole("heading", { name: /Grading —/ })).toBeVisible();
      await expect(
        page.getByRole("toolbar", { name: "PDF controls" }),
        `PDF controls at ${width}px`,
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "Save view" }),
        `save-view operable at ${width}px`,
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "Page selections" }),
        `page-selections operable at ${width}px`,
      ).toBeVisible();
      const scoreInput = page.getByLabel(/^Score/, { exact: false }).first();
      if (await scoreInput.isVisible().catch(() => false)) {
        await expect(scoreInput, `score input operable at ${width}px`).toBeEnabled();
      }
      await expectNoDocumentOverflow(page, `grading workspace at ${width}px`);

      // Template editor: zoom/page controls remain present and operable.
      await page.goto(`/courses/${courseId}/exams/${assignmentId}/exam-template`);
      await page.waitForLoadState("networkidle").catch(() => {});
      await expect(
        page.getByRole("heading", { name: "Exam template" }),
        `template editor loads at ${width}px`,
      ).toBeVisible();
      const zoomIn = page.getByRole("button", { name: "Zoom in" }).first();
      if (await zoomIn.isVisible().catch(() => false)) {
        await expect(zoomIn, `template zoom-in operable at ${width}px`).toBeEnabled();
        await expect(
          page.getByRole("button", { name: "Zoom out" }).first(),
          `template zoom-out operable at ${width}px`,
        ).toBeEnabled();
      }
      await expectNoDocumentOverflow(page, `template editor at ${width}px`);

      // Verify-matches: the workflow's actions/navigation remain present.
      await page.goto(`/courses/${courseId}/exams/${assignmentId}/verify-matches`);
      await page.waitForLoadState("networkidle").catch(() => {});
      await expect(page.getByRole("main")).toBeVisible();
      await expectNoDocumentOverflow(page, `verify-matches at ${width}px`);

      // Quiz editing surface: outline editing controls remain present.
      const quizzesRes = await page.request.get(`/api/v1/courses/${courseId}/quizzes/`);
      if (quizzesRes.status() === 200) {
        const quizBody = (await quizzesRes.json()) as
          | { id: number }[]
          | { results: { id: number }[] };
        const quizzes = Array.isArray(quizBody) ? quizBody : quizBody.results;
        if (quizzes && quizzes.length > 0) {
          await page.goto(`/courses/${courseId}/quizzes/${quizzes[0].id}/outline`);
          await page.waitForLoadState("networkidle").catch(() => {});
          await expect(page.getByRole("main")).toBeVisible();
          await expectNoDocumentOverflow(page, `quiz outline editing at ${width}px`);
        }
      }
      await page.unrouteAll({ behavior: "ignoreErrors" }).catch(() => {});
    }
  });

  test("learner workflow controls stay present and operable at zoom-equivalent widths", async ({
    page,
  }) => {
    test.setTimeout(180_000);
    await page.setViewportSize({ width: VIEWPORT.width, height: VIEWPORT.height });
    await reflowLogin(page, "blake.student@demo.cornmark.com");

    // Discover a learner quiz/exam link from the home page and verify the
    // workflow's controls render and stay operable at the 400%-equivalent
    // width. Opening the page is read-only; no attempt is started.
    await page.goto("/");
    await page.waitForLoadState("networkidle").catch(() => {});
    const hrefs = await page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLAnchorElement>("main a[href]"))
        .map((a) => a.getAttribute("href")!)
        .filter((h) => /^\/learner\/courses\//.test(h)),
    );
    const unique = [...new Set(hrefs)];
    expect(unique.length, "seeded learner coursework links").toBeGreaterThan(0);
    for (const href of unique.slice(0, 4)) {
      await page.goto(href);
      await page.waitForLoadState("networkidle").catch(() => {});
      await expect(page.getByRole("main")).toBeVisible();
      await expectNoDocumentOverflow(page, `learner ${href} at 320px`);
      // No loss of functionality: the page still offers at least one
      // operable control or link inside <main> at this width.
      const controls = page.getByRole("main").locator("button, a[href], input, select, textarea");
      await expect(
        controls.first(),
        `learner ${href} keeps operable controls at 320px`,
      ).toBeVisible();
    }
  });
});
