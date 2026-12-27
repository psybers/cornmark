import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 21–24 gate browser evidence for PDF assignments (P21-GATE,
 * P22-GATE, P24-01): the staff create → configure → outline/publish →
 * view-submissions path; the learner discover → group → upload →
 * resubmit → page-selection path; the staff review with a page-
 * selection override; and the Phase 24 lifecycle — invite-approval join,
 * grading every attempt, review approval, a past-due override, and
 * post-deadline grading + re-approval + export. Requires the demo
 * dataset seeded with CORNMARK_DEMO_MODE=1 — it contains "Problem Set 1
 * - PDF", an unclaimed LMS assignment in Biology 101 (full roster,
 * so learners have classmates to group with), and the demo-seeded
 * "Problem Set 2 - PDF" with pre-existing group/individual work.
 *
 * Tests run in order against one seeded database: the staff test creates
 * and publishes the assignment, the learner test uploads through it, and
 * later tests grade, close the deadline, and export the results. The
 * export test needs a running Celery worker + RabbitMQ (the demo stack
 * provides both), not just runserver.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/pdf-assignment-workflow.spec.ts
 * Note: live specs share the 10/min login throttle — keep --workers=1.
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};
const LEARNER = {
  email: "blake.student@demo.cornmark.com",
  password: "cornmark-demo",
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

test.describe("PDF assignment workflow", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");
  // Tests 2-3 depend on state created by test 1 (published assignment) and
  // test 2 (group + uploads); serial mode skips dependents on failure
  // instead of cascading.
  test.describe.configure({ mode: "serial" });

  test("staff creates, configures, publishes the outline, and reviews submissions", async ({
    page,
  }) => {
    // First test absorbs cold Vite compiles + first page loads in CI.
    test.slow();
    await login(page, INSTRUCTOR);
    const courseId = await bio101CourseId(page);

    await page.goto(`/courses/${courseId}/assignments`);
    await expect(
      page.getByRole("link", { name: "Assignments", exact: true }).first(),
    ).toHaveAttribute("aria-current", "page");
    // P24-01: the demo seed populates "Problem Set 2 - PDF" (outline,
    // group + individual uploads, selections, grades); "Problem Set 1
    // - PDF" stays unclaimed for this create flow.
    await expect(
      page.getByRole("link", { name: "Problem Set 2 - PDF" }),
    ).toBeVisible();

    // Create: pick the spare LMS assignment; already-used ones are
    // disabled with reasons (exam/project/PDF exclusivity).
    await page.getByRole("button", { name: "New assignment" }).click();
    const select = page.locator("#pdf-assignment");
    const psOption = select.locator("option", { hasText: "Problem Set 1 - PDF" });
    const psValue = await psOption.getAttribute("value");
    expect(psValue, "Problem Set 1 - PDF option").toBeTruthy();
    await expect(
      select.locator("option", { hasText: "Exam 1 - Written" }),
    ).toBeDisabled();
    await select.selectOption(psValue!);

    // Configure: group submissions + description.
    await page.getByRole("checkbox", { name: "Group submissions" }).check();
    await page.getByLabel("Max group size").fill("3");
    await page
      .getByLabel("Description (Markdown, shown to students)")
      .fill("Upload your **problem set** as a single PDF.");
    await page.getByRole("button", { name: "Create assignment" }).click();

    // Lands on the assignment detail page — the entity name renders in
    // the course-nav context line (the page h1 is "Settings").
    await expect(page).toHaveURL(/\/assignments\/\d+/);
    await expect(
      page.getByText(/Biology 101.*· Problem Set 1 - PDF/),
    ).toBeVisible();

    // Settings save is keyboard-operable: focus + Enter submits the form.
    const saveButton = page.getByRole("button", { name: "Save settings" });
    await saveButton.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Settings saved.")).toBeVisible();

    // Outline/rubric: one leaf question whose points match the 25.00 LMS
    // maximum, then publish. Section nav stays visible on every page of
    // the assignment.
    const pdfSections = page.getByRole("navigation", {
      name: "Assignment sections",
    });
    await pdfSections.getByRole("link", { name: /^Outline/ }).click();
    await page.getByRole("button", { name: "+ Add question" }).click();
    await page
      .locator("li", { hasText: "New question" })
      .getByRole("button", { name: "Edit" })
      .click();
    await page.getByLabel("Title for New question").fill("Problem 1");
    await page.getByLabel("Points for New question").fill("25");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("Problem 1")).toBeVisible();

    // Publishing requires each leaf to carry rubric items or manual
    // scoring; seed one rubric item per leaf via the API (rubric editing
    // itself is covered by rubric-workflow).
    const pdfsRes = await page.request.get(
      `/api/v1/courses/${courseId}/pdf-assignments/`,
    );
    expect(pdfsRes.status()).toBe(200);
    const pdfDoc = (
      (await pdfsRes.json()) as {
        id: number;
        assignment_name: string;
        assignment_id: number;
      }[]
    ).find((p) => p.assignment_name === "Problem Set 1 - PDF");
    expect(pdfDoc, "created PDF assignment").toBeTruthy();
    const outlineRes = await page.request.get(
      `/api/v1/courses/${courseId}/assignments/${pdfDoc!.assignment_id}/outline/`,
    );
    expect(outlineRes.status()).toBe(200);
    const outline = (await outlineRes.json()) as {
      questions: { id: number; parent_id: number | null }[];
    };
    const parentIds = new Set(
      outline.questions.map((q) => q.parent_id).filter((id) => id !== null),
    );
    for (const leaf of outline.questions.filter((q) => !parentIds.has(q.id))) {
      const res = await apiPost(
        page,
        `/api/v1/courses/${courseId}/assignments/${pdfDoc!.assignment_id}/outline/questions/${leaf.id}/rubric/entries/`,
        { kind: "item", title: "Core answer", points: "25.00" },
      );
      expect(res.status(), `rubric item for question ${leaf.id}`).toBe(201);
    }

    await page
      .getByRole("button", { name: "Publish grading setup" })
      .click();
    await expect(page.getByText(/Grading setup published/)).toBeVisible();

    // Back to the assignment settings page: publish the assignment
    // itself (ADR 0098 — learners only see published profiles), then
    // the submissions overview (empty until learners upload) — both
    // are section-nav tabs now.
    await pdfSections.getByRole("link", { name: "Settings" }).click();
    await page.getByRole("button", { name: "Publish assignment" }).click();
    await page.getByRole("button", { name: "Confirm publish" }).click();
    await expect(
      page.getByRole("button", { name: "Unpublish" }),
    ).toBeVisible();
    await pdfSections.getByRole("link", { name: /^Submissions/ }).click();
    await expect(page.getByText("No submissions yet")).toBeVisible();
  });

  test("learner discovers the assignment, forms a group, uploads, and resubmits", async ({
    page,
  }) => {
    await login(page, LEARNER);

    // Discovery: the learner home page shows each approved course as a
    // tab; selecting Biology 101 lists its open coursework inline.
    await page.getByRole("tab", { name: /Biology 101/ }).click();
    await expect(page).toHaveURL(/\?course=\d+$/);
    const openSection = page.locator("section", {
      has: page.getByRole("heading", { name: "Currently open" }),
    });
    const card = openSection.locator("li", { hasText: "Problem Set 1 - PDF" }).first();
    await expect(card.getByText(/25\.00 pts/)).toBeVisible();
    await card.getByRole("link", { name: "Submit assignment" }).click();

    await expect(
      page.getByRole("heading", { name: "Problem Set 1 - PDF" }),
    ).toBeVisible();
    await expect(
      page.getByText(/Upload your/).first(),
    ).toBeVisible();

    // Group: add a roster classmate — keyboard-operable via focus+Enter.
    const groupSection = page.locator("section", {
      has: page.getByRole("heading", { name: "Your group" }),
    });
    const candidateSelect = groupSection.getByLabel("Add a classmate");
    const caseyValue = await candidateSelect
      .locator("option", { hasText: /Casey/ })
      .getAttribute("value");
    expect(caseyValue, "Casey Learner candidate option").toBeTruthy();
    await candidateSelect.selectOption(caseyValue!);
    const startGroup = groupSection.getByRole("button", { name: "Start group" });
    await startGroup.focus();
    await page.keyboard.press("Enter");
    // Starting a group is consequential and immediate once confirmed, so
    // the first activation only opens the confirmation prompt: focus moves
    // to the confirm control and the consequences are explained inline.
    const confirmAdd = groupSection.getByRole("button", { name: "Confirm add" });
    await expect(confirmAdd).toBeFocused();
    await expect(
      groupSection.getByText(/shared submissions and attempts/),
    ).toBeVisible();
    // No membership change happens before the explicit confirmation.
    expect(await groupSection.locator("li", { hasText: /Casey/ }).count()).toBe(0);
    await page.keyboard.press("Enter");
    // Scope to the member list item: the group-change status announcement
    // also names the added member, and both live inside the section.
    await expect(
      groupSection.locator("li", { hasText: /Casey/ }),
    ).toBeVisible();
    await expect(groupSection.getByText("(you)")).toBeVisible();

    // Upload attempt 1 (multipart PDF), then resubmit attempt 2.
    const fileInput = page.locator('input[type="file"]');
    await fileInput.setInputFiles("e2e/fixtures/exam-blank-1page.pdf");
    const uploadButton = page.getByRole("button", { name: "Upload PDF" });
    await uploadButton.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Attempt 1")).toBeVisible();
    await expect(page.getByText("Selected for grade")).toBeVisible();
    await expect(
      page.getByRole("link", { name: "exam-blank-1page.pdf" }),
    ).toBeVisible();

    await fileInput.setInputFiles("e2e/fixtures/exam-scan-2page.pdf");
    await page.getByRole("button", { name: "Upload PDF" }).click();
    await expect(page.getByText("Attempt 2")).toBeVisible();
    await expect(page.getByText("Selected for grade")).toHaveCount(1);

    // P22-GATE: page selections on the active attempt (attempt 2 is a
    // 2-page PDF). Pick page 2 for the leaf question and save.
    const selections = page.locator("section", {
      has: page.getByRole("heading", { name: "Page selections" }),
    });
    await expect(
      selections.getByRole("button", { name: /Q1 Problem 1/ }),
    ).toBeVisible();
    // Leave "Whole document" and mark only page 2 for the question.
    // Wait for the picking state before clicking the thumb so the
    // toggle can't race the checkbox's state update.
    await selections
      .getByRole("checkbox", { name: "Whole document" })
      .click();
    await expect(
      selections.getByText("Select the pages that answer this question."),
    ).toBeVisible();
    const page2 = selections.getByRole("button", { name: /^Page 2 —/ });
    await page2.click();
    await expect(page2).toHaveAttribute("aria-pressed", "true");
    await selections
      .getByRole("button", { name: "Save selections" })
      .click();
    await expect(selections.getByText("Saved.")).toBeVisible();
    await expect(
      selections.getByRole("button", { name: /^Page 2 —/ }),
    ).toHaveAttribute("aria-pressed", "true");
    await expect(
      selections.getByRole("button", { name: /^Page 1 —/ }),
    ).toHaveAttribute("aria-pressed", "false");
  });

  test("staff reviews the group submission with both attempts", async ({
    page,
  }) => {
    await login(page, INSTRUCTOR);
    const courseId = await bio101CourseId(page);

    // Find the PDF assignment id through the staff list API.
    const listRes = await page.request.get(
      `/api/v1/courses/${courseId}/pdf-assignments/`,
    );
    expect(listRes.status()).toBe(200);
    const pdfs = (await listRes.json()) as { id: number; assignment_name: string }[];
    const pdf = pdfs.find((p) => p.assignment_name === "Problem Set 1 - PDF");
    expect(pdf, "created PDF assignment").toBeTruthy();

    await page.goto(`/courses/${courseId}/assignments/${pdf!.assignment_id}/submissions`);
    // One group subject ("Group <id>"), two attempts.
    const row = page.getByRole("link", { name: /Group/ }).first();
    await expect(row).toBeVisible();
    await row.click();
    await expect(page.getByText("Attempt 2")).toBeVisible();
    await expect(page.getByText("Attempt 1")).toBeVisible();
    await expect(page.getByText("Selected for grade")).toHaveCount(1);
    await expect(
      page.getByRole("button", { name: "exam-scan-2page.pdf" }),
    ).toBeVisible();

    // P22-GATE: staff sees the learner's page selection on the active
    // attempt and overrides it (attempt 2: p2 → p1 only).
    const attempt2 = page
      .locator("li")
      .filter({ has: page.getByRole("heading", { name: /Attempt 2/ }) });
    const staffPage2 = attempt2.getByRole("button", { name: /^Page 2 —/ });
    const staffPage1 = attempt2.getByRole("button", { name: /^Page 1 —/ });
    await expect(staffPage2).toHaveAttribute("aria-pressed", "true");
    await expect(staffPage1).toHaveAttribute("aria-pressed", "false");
    // Add page 1, then remove page 2 → selection is p1 only.
    await staffPage1.click();
    await staffPage2.click();
    await attempt2
      .getByRole("button", { name: "Save selections" })
      .click();
    await expect(attempt2.getByText("Saved.")).toBeVisible();
    await expect(staffPage1).toHaveAttribute("aria-pressed", "true");
    await expect(staffPage2).toHaveAttribute("aria-pressed", "false");
  });

  test("new registrant joins via invite approval and uploads individually", async ({
    page,
    browser,
  }) => {
    await login(page, INSTRUCTOR);
    const courseId = await bio101CourseId(page);

    // Staff invite token (create one if the course has none).
    let inviteRes = await page.request.get(
      `/api/v1/courses/${courseId}/invite/`,
    );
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
            email: "new.student@demo.cornmark.com",
            name: "New Student",
            password: "cornmark-demo",
            student_id: "S000001",
          },
          headers: { "X-CSRFToken": csrf_token },
        },
      );
      expect(joinRes.status(), "anonymous join request").toBe(201);
      expect(
        ((await joinRes.json()) as { status: string }).status,
      ).toBe("pending");
    } finally {
      await anon.close();
    }

    // Staff approves the pending request into a roster enrollment
    // (Frank Files — provider-side only, no login yet).
    const regsRes = await page.request.get(
      `/api/v1/courses/${courseId}/registrations/`,
    );
    expect(regsRes.status()).toBe(200);
    const regs = (await regsRes.json()) as {
      results: { id: string; email: string; status: string }[];
    };
    const pending = regs.results.find(
      (r) =>
        r.email === "new.student@demo.cornmark.com" && r.status === "pending",
    );
    expect(pending, "pending join request for new.student").toBeTruthy();

    const rosterRes = await page.request.get(
      `/api/v1/courses/${courseId}/roster/`,
    );
    expect(rosterRes.status()).toBe(200);
    const rosterBody = (await rosterRes.json()) as {
      results?: { id: string; student_name: string }[];
    };
    const frank = (rosterBody.results ?? []).find(
      (r) => r.student_name === "Frank Files",
    );
    expect(frank, "Frank Files roster enrollment").toBeTruthy();
    const approveRes = await apiPost(
      page,
      `/api/v1/courses/${courseId}/registrations/${pending!.id}/approve/`,
      { enrollment_id: Number(frank!.id) },
    );
    expect(approveRes.status(), "approve join request").toBe(200);

    // The approved learner logs in, finds the assignment, and uploads
    // individually (no group).
    const pdfsRes = await page.request.get(
      `/api/v1/courses/${courseId}/pdf-assignments/`,
    );
    const pdfs = (await pdfsRes.json()) as {
      id: number;
      assignment_name: string;
    }[];
    const ps1 = pdfs.find((p) => p.assignment_name === "Problem Set 1 - PDF");
    expect(ps1, "created PDF assignment").toBeTruthy();

    const learner = await browser.newContext({
      baseURL: test.info().project.use.baseURL,
    });
    try {
      const learnerPage = await learner.newPage();
      await login(learnerPage, {
        email: "new.student@demo.cornmark.com",
        password: "cornmark-demo",
      });
      await learnerPage.goto(
        `/learner/courses/${courseId}/assignments/${ps1!.id}`,
      );
      await expect(
        learnerPage.getByRole("heading", { name: "Problem Set 1 - PDF" }),
      ).toBeVisible();
      await learnerPage
        .locator('input[type="file"]')
        .setInputFiles("e2e/fixtures/exam-blank-1page.pdf");
      await learnerPage
        .getByRole("button", { name: "Upload PDF" })
        .click();
      await expect(learnerPage.getByText("Attempt 1")).toBeVisible();
      await expect(
        learnerPage.getByText("Selected for grade"),
      ).toHaveCount(1);
    } finally {
      await learner.close();
    }
  });

  test("staff grades every attempt, approves review, and closes the deadline", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await login(page, INSTRUCTOR);
    const courseId = await bio101CourseId(page);

    const pdfsRes = await page.request.get(
      `/api/v1/courses/${courseId}/pdf-assignments/`,
    );
    const pdfs = (await pdfsRes.json()) as {
      id: number;
      assignment_id: number;
      assignment_name: string;
    }[];
    const pdf = pdfs.find((p) => p.assignment_name === "Problem Set 1 - PDF");
    expect(pdf, "created PDF assignment").toBeTruthy();
    const assignmentId = pdf!.assignment_id;
    const b = (p: string) =>
      `/api/v1/courses/${courseId}/assignments/${assignmentId}${p}`;

    // Grade every gradable version on the single leaf (group attempt
    // and new-registrant attempt).
    const outlineRes = await page.request.get(`${b("/outline/")}`);
    const outline = (await outlineRes.json()) as {
      questions: { id: number; descendant_count: number }[];
    };
    const leafIds = outline.questions
      .filter((q) => q.descendant_count === 0)
      .map((q) => q.id);
    expect(leafIds).toHaveLength(1);
    const rubricRes = await page.request.get(
      `${b(`/outline/questions/${leafIds[0]}/rubric/`)}`,
    );
    const rubric = (await rubricRes.json()) as {
      entries: { id: number; kind: string; points: string | null }[];
    };
    const item = rubric.entries.find((e) => e.kind === "item");
    expect(item, "rubric item").toBeTruthy();

    const queueRes = await page.request.get(`${b("/grading/queue/")}`);
    expect(queueRes.status()).toBe(200);
    const versions = (
      (await queueRes.json()) as {
        versions: { version_id: number; student_name: string }[];
      }
    ).versions;
    // Group subject + new registrant = 2 gradable versions.
    expect(versions.length, "gradable versions").toBe(2);
    for (const v of versions) {
      const res = await apiPost(page, `${b("/grading/results/")}`, {
        expected_revision: 0,
        submission_version_id: v.version_id,
        question_id: leafIds[0],
        selected_item_ids: [item!.id],
      });
      expect(res.status(), `grade ${v.student_name}`).toBe(201);
    }

    // Review: totals reflect both subjects; approve the snapshot.
    await page.goto(
      `/courses/${courseId}/assignments/${assignmentId}/review`,
    );
    await expect(
      page.getByRole("heading", { name: "Review & export" }),
    ).toBeVisible();
    const approveButton = page.getByRole("button", {
      name: "Approve current review",
    });
    if (await approveButton.isVisible()) {
      await approveButton.click();
    }
    await expect(page.getByText(/Approved at revision \d+/)).toBeVisible();

    // Deadline edge: staff moves the due override into the past.
    const past = new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString();
    const patchRes = await page.request.patch(
      `/api/v1/courses/${courseId}/pdf-assignments/${pdf!.id}/`,
      {
        headers: { "X-CSRFToken": await csrf(page) },
        data: { due_at: past },
      },
    );
    expect(patchRes.status(), "set past due override").toBe(200);
  });

  test("learner sees the closed deadline and cannot resubmit", async ({
    page,
  }) => {
    await login(page, LEARNER);
    // Learners have no staff course list; resolve the course through
    // their registration's course links.
    const regRes = await page.request.get("/api/v1/learner/registration/");
    expect(regRes.status()).toBe(200);
    const reg = (await regRes.json()) as {
      course_links: { course_id: string; course_name: string }[];
    };
    const link = reg.course_links.find((l) =>
      l.course_name.includes("Biology 101"),
    );
    expect(link, "approved Biology 101 link").toBeTruthy();
    const courseId = link!.course_id;
    const pdfsRes = await page.request.get(
      `/api/v1/learner/courses/${courseId}/assignments/`,
    );
    const pdfs = (await pdfsRes.json()) as {
      id: number;
      name: string;
    }[];
    const ps1 = pdfs.find((p) => p.name === "Problem Set 1 - PDF");
    expect(ps1, "created PDF assignment").toBeTruthy();

    await page.goto(
      `/learner/courses/${courseId}/assignments/${ps1!.id}`,
    );
    await expect(
      page.getByRole("heading", { name: "Problem Set 1 - PDF" }),
    ).toBeVisible();
    await expect(page.getByText(/deadline passed/)).toBeVisible();

    // The upload control is withdrawn once the deadline passes
    // (``can_upload`` false); server-side rejection is covered by
    // ``test_upload_window_enforced``.
    await expect(page.locator('input[type="file"]')).toHaveCount(0);
    await expect(
      page.getByRole("button", { name: "Upload PDF" }),
    ).toHaveCount(0);
  });

  test("grading still saves after the deadline and export completes", async ({
    page,
  }) => {
    test.setTimeout(120_000);
    await login(page, INSTRUCTOR);
    const courseId = await bio101CourseId(page);

    const pdfsRes = await page.request.get(
      `/api/v1/courses/${courseId}/pdf-assignments/`,
    );
    const pdfs = (await pdfsRes.json()) as {
      id: number;
      assignment_id: number;
      assignment_name: string;
    }[];
    const pdf = pdfs.find((p) => p.assignment_name === "Problem Set 1 - PDF");
    const assignmentId = pdf!.assignment_id;
    const b = (p: string) =>
      `/api/v1/courses/${courseId}/assignments/${assignmentId}${p}`;

    // Post-due grading is allowed (staff grading is never window-gated):
    // update one existing result with a comment.
    const outlineRes = await page.request.get(`${b("/outline/")}`);
    const outline = (await outlineRes.json()) as {
      questions: { id: number; descendant_count: number }[];
    };
    const leafId = outline.questions.find(
      (q) => q.descendant_count === 0,
    )!.id;
    const queueRes = await page.request.get(`${b("/grading/queue/")}`);
    const versions = (
      (await queueRes.json()) as {
        versions: { version_id: number }[];
      }
    ).versions;
    let patched = false;
    for (const v of versions) {
      const lookup = await page.request.get(
        `${b(`/grading/versions/${v.version_id}/results/`)}?question_id=${leafId}`,
      );
      if (lookup.status() !== 200) continue;
      const doc = (await lookup.json()) as { id: number; revision: number };
      const updRes = await page.request.patch(
        `${b(`/grading/results/${doc.id}/`)}`,
        {
          headers: { "X-CSRFToken": await csrf(page) },
          data: {
            expected_revision: doc.revision,
            comment: "post-deadline review note",
          },
        },
      );
      expect(updRes.status(), "post-deadline grade update").toBe(200);
      patched = true;
      break;
    }
    expect(patched, "found a graded result to update").toBe(true);

    // The post-deadline edit bumped grading_revision, so the earlier
    // approval is stale — re-approve the current review before export.
    await page.goto(
      `/courses/${courseId}/assignments/${assignmentId}/review`,
    );
    await expect(
      page.getByRole("heading", { name: "Review & export" }),
    ).toBeVisible();
    const reapprove = page.getByRole("button", {
      name: "Approve current review",
    });
    if (await reapprove.isVisible()) {
      await reapprove.click();
    }
    await expect(page.getByText(/Approved at revision \d+/)).toBeVisible();

    // Export the approved totals through the UI — not blocked by the
    // deadline; one item per group member plus the individual.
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
    await expect(newestBatch.getByText("3 accepted")).toBeVisible();
  });
});
