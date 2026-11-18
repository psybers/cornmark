import { expect, test } from "@playwright/test";

/**
 * Phase 3 uploaded-exam walkthrough against a live seeded demo backend
 * (P03-GATE browser evidence). Requires the demo dataset seeded with
 * GRADELY_DEMO_MODE=1 — it contains an uploaded-exam assignment
 * ("Exam 1 - Written" in Biology 101) with a template revision, two
 * READY scan batches, and four candidate packets carrying deterministic
 * OCR-suggestion fixtures (engine labeled "demo-seed").
 *
 * Covers the PLAN.md Phase 3 gate UI flow: review crops and OCR
 * suggestions, override an incorrect match, manually resolve unmatched
 * packets (confirm + exclude), collision rejection, and verification
 * completion.
 *
 * The second test uploads a scan batch whose split runs through the real
 * job pipeline, so a Celery worker consuming the sync queue must be
 * running against the same dev database/broker:
 *   cd backend && DJANGO_DEBUG=1 uv run celery -A config worker --pool=solo -Q sync,celery
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 GRADELY_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && GRADELY_E2E_LIVE=1 pnpm exec playwright test e2e/exam-workflow.spec.ts
 */

const LIVE = Boolean(process.env.GRADELY_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.gradely.test",
  password: "gradely-demo",
};

test.describe("uploaded-exam verify-matches workflow", () => {
  test.skip(!LIVE, "requires GRADELY_E2E_LIVE=1 and a seeded demo backend");

  test("instructor reviews, overrides, resolves, and completes verification", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email address").fill(INSTRUCTOR.email);
    await page.getByLabel("Password").fill(INSTRUCTOR.password);
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page).toHaveURL("/");

    // Discover the seeded course/assignment ids through the real API.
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
    expect(assignment, "seeded uploaded-exam assignment").toBeTruthy();

    // Walk the UI: course page → exam template (batches) → Verify Matches.
    await page.goto(`/courses/${course!.id}`);
    await page
      .getByRole("row", { name: /Exam 1 - Written/ })
      .getByRole("link", { name: "Template" })
      .click();
    await expect(page).toHaveURL(
      `/courses/${course!.id}/assignments/${assignment!.id}/exam-template`,
    );

    // The template page lists both READY scan batches with packets.
    await expect(page.getByText("batch-a.pdf")).toBeVisible();
    await expect(page.getByText("batch-b.pdf")).toBeVisible();
    await expect(page.getByText(/2 packets, ready/).first()).toBeVisible();

    await page.getByRole("link", { name: "Verify matches →" }).click();
    await expect(page).toHaveURL(
      `/courses/${course!.id}/assignments/${assignment!.id}/verify-matches`,
    );

    // All four packets are candidates awaiting review. Packet indexes
    // restart per batch, so target cards by list position.
    await expect(
      page.getByText(/Verification incomplete — 4 of 4 packets still need review/),
    ).toBeVisible();
    const cards = page
      .locator("section")
      .filter({ has: page.getByRole("heading", { name: /Packet \d/ }) });
    await expect(cards).toHaveCount(4);

    // --- Packet 1 (batch A): OCR suggestion review + incorrect match ---
    const packet1 = cards.nth(0);

    // The seeded suggestion points at the wrong student (Casey).
    await expect(
      packet1.locator("p", { hasText: "OCR suggestion:" }),
    ).toContainText("suggested");
    await expect(
      packet1.locator("p", { hasText: "OCR suggestion:" }),
    ).toContainText("Casey Learner");

    // Identity crops render from the template regions.
    await packet1.getByRole("button", { name: "Show identity crops" }).click();
    await expect(packet1.getByRole("img", { name: /name crop/ })).toBeVisible();
    await expect(packet1.getByRole("img", { name: /id crop/ })).toBeVisible();

    // OCR read detail is inspectable per region.
    await packet1.getByRole("button", { name: /Show OCR text/ }).click();
    await expect(packet1.getByText(/name p1/)).toBeVisible();
    await expect(packet1.getByText(/Casey Learner/).first()).toBeVisible();

    // Instructor overrides the incorrect suggestion → Blake Student.
    await packet1.getByLabel("Search roster").fill("Blake");
    await packet1.getByRole("button", { name: "Search", exact: true }).click();
    await packet1
      .getByRole("listitem")
      .filter({ hasText: "Blake Student" })
      .getByRole("button", { name: "Confirm" })
      .click();
    await expect(
      packet1.locator("p", { hasText: "Matched to:" }),
    ).toContainText("Blake Student");

    // Audited correction: override the confirmed match to Emery Zero.
    await packet1.getByLabel("Search roster").fill("Emery");
    await packet1.getByRole("button", { name: "Search", exact: true }).click();
    await packet1
      .getByRole("listitem")
      .filter({ hasText: "Emery Zero" })
      .getByRole("button", { name: "Override" })
      .click();
    await expect(
      packet1.locator("p", { hasText: "Matched to:" }),
    ).toContainText("Emery Zero");
    await expect(packet1.getByText(/Match history \(2\)/)).toBeVisible();

    // --- Packet 2 (batch A): ambiguous suggestion → exclude with reason ---
    const packet2 = cards.nth(1);
    await expect(
      packet2.locator("p", { hasText: "OCR suggestion:" }),
    ).toContainText("ambiguous");
    await packet2.getByLabel("Exclusion reason").fill("Duplicate scan");
    await packet2.getByRole("button", { name: "Exclude", exact: true }).click();
    await expect(
      packet2.locator("p", { hasText: "Excluded:" }),
    ).toContainText("Duplicate scan");

    // --- Packet 3 (batch B): unresolved → manual roster confirm ---
    const packet3 = cards.nth(2);
    await expect(
      packet3.locator("p", { hasText: "OCR suggestion:" }),
    ).toContainText("unresolved");
    await packet3.getByLabel("Search roster").fill("Drew");
    await packet3.getByRole("button", { name: "Search", exact: true }).click();
    await packet3
      .getByRole("listitem")
      .filter({ hasText: "Drew Missing" })
      .getByRole("button", { name: "Confirm" })
      .click();
    await expect(
      packet3.locator("p", { hasText: "Matched to:" }),
    ).toContainText("Drew Missing");

    // --- Packet 4 (batch B): pending OCR, collision, then exclude ---
    const packet4 = cards.nth(3);
    // Confirming the same student twice is rejected (unique confirmed
    // packet per enrollment).
    await packet4.getByLabel("Search roster").fill("Drew");
    await packet4.getByRole("button", { name: "Search", exact: true }).click();
    await packet4
      .getByRole("listitem")
      .filter({ hasText: "Drew Missing" })
      .getByRole("button", { name: "Confirm" })
      .click();
    await expect(packet4.getByRole("alert")).toContainText(
      "already has a confirmed packet",
    );
    // Manual fallback: exclude with a recorded reason instead.
    await packet4.getByLabel("Exclusion reason").fill("Illegible scan");
    await packet4.getByRole("button", { name: "Exclude", exact: true }).click();
    await expect(
      packet4.locator("p", { hasText: "Excluded:" }),
    ).toContainText("Illegible scan");

    // Verification completes: every candidate resolved, ≥1 confirmed.
    await expect(
      page.getByText(/Verification complete — 2 confirmed, 2 excluded/),
    ).toBeVisible();
    await expect(page.getByText(/no candidates remaining/)).toBeVisible();
  });

  test("instructor creates template, marks regions, uploads batch, verifies matches", async ({
    page,
  }) => {
    await page.goto("/login");
    await page.getByLabel("Email address").fill(INSTRUCTOR.email);
    await page.getByLabel("Password").fill(INSTRUCTOR.password);
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page).toHaveURL("/");

    // Course 2 / "Midterm - Written" has no seeded exam template, so the
    // whole ingest flow is driven through the UI.
    const coursesRes = await page.request.get("/api/v1/courses/");
    const courses = (await coursesRes.json()).results as {
      id: number;
      name: string;
    }[];
    const course = courses.find((c) => c.name.includes("Biology 202"));
    expect(course, "seeded Biology 202 course").toBeTruthy();
    const assignmentsRes = await page.request.get(
      `/api/v1/courses/${course!.id}/assignments/`,
    );
    const assignments = (await assignmentsRes.json()).results as {
      id: number;
      name: string;
    }[];
    const assignment = assignments.find((a) => a.name === "Midterm - Written");
    expect(assignment, "seeded midterm assignment").toBeTruthy();

    await page.goto(`/courses/${course!.id}`);
    await page
      .getByRole("row", { name: /Midterm - Written/ })
      .getByRole("link", { name: "Template" })
      .click();
    await expect(page).toHaveURL(
      `/courses/${course!.id}/assignments/${assignment!.id}/exam-template`,
    );

    // Upload the blank template PDF through the UI.
    const uploadSection = page.locator("section", {
      has: page.getByRole("heading", { name: "Upload blank template" }),
    });
    await uploadSection.locator('input[type="file"]').setInputFiles(
      "e2e/fixtures/exam-blank-1page.pdf",
    );
    await uploadSection
      .getByRole("button", { name: "Upload template" })
      .click();
    await expect(page.getByText(/Revision 1 · 1 pages/)).toBeVisible();

    // Mark name and ID regions by dragging on the rendered page.
    const pageImg = page.getByRole("img", { name: "Template page 1" });
    const box = (await pageImg.boundingBox())!;
    const drag = async (fx0: number, fy0: number, fx1: number, fy1: number) => {
      await page.mouse.move(box.x + fx0 * box.width, box.y + fy0 * box.height);
      await page.mouse.down();
      await page.mouse.move(box.x + fx1 * box.width, box.y + fy1 * box.height, {
        steps: 8,
      });
      await page.mouse.up();
    };

    await page.getByLabel(/New region kind/).selectOption("name");
    await drag(0.05, 0.07, 0.65, 0.16);
    await page.getByLabel(/New region kind/).selectOption("id");
    await drag(0.05, 0.14, 0.65, 0.24);
    await expect(page.getByText("NAME · page 1")).toBeVisible();
    await expect(page.getByText("ID · page 1")).toBeVisible();

    // Saving creates revision 2 carrying the regions.
    await page
      .getByRole("button", { name: "Save as new revision" })
      .click();
    await expect(page.getByText(/Revision 2 · 1 pages/)).toBeVisible();

    // Upload a two-page scan batch; the sync-queue worker splits it into
    // two one-page packets. Poll the API until the split job finishes.
    const batchesSection = page.locator("section", {
      has: page.getByRole("heading", { name: "Scan batches" }),
    });
    await batchesSection.locator('input[type="file"]').setInputFiles(
      "e2e/fixtures/exam-scan-2page.pdf",
    );
    await batchesSection
      .getByRole("button", { name: "Upload batch" })
      .click();
    await expect(
      page.getByRole("heading", { name: /exam-scan-2page\.pdf/ }),
    ).toBeVisible();

    const batchesUrl = `/api/v1/courses/${course!.id}/assignments/${assignment!.id}/exam-batches/`;
    await expect
      .poll(
        async () => {
          const res = await page.request.get(batchesUrl);
          const body = await res.json();
          const statuses = (body.results as { status: string }[]).map(
            (b) => b.status,
          );
          return statuses.length > 0 && statuses.every((s) => s === "ready");
        },
        { timeout: 120_000, intervals: [1000, 2000, 5000] },
      )
      .toBe(true);
    await page.reload();
    await expect(page.getByText(/2 packets, ready/)).toBeVisible();

    // Verify Matches: two candidates from the UI-uploaded batch.
    await page.getByRole("link", { name: "Verify matches →" }).click();
    await expect(
      page.getByText(/Verification incomplete — 2 of 2 packets still need review/),
    ).toBeVisible();
    const cards = page
      .locator("section")
      .filter({ has: page.getByRole("heading", { name: /Packet \d/ }) });
    await expect(cards).toHaveCount(2);

    // Confirm packet 1 to the only course-2 enrollee, exclude packet 2.
    const packet1 = cards.nth(0);
    await packet1.getByLabel("Search roster").fill("Blake");
    await packet1.getByRole("button", { name: "Search", exact: true }).click();
    await packet1
      .getByRole("listitem")
      .filter({ hasText: "Blake Student" })
      .getByRole("button", { name: "Confirm" })
      .click();
    await expect(
      packet1.locator("p", { hasText: "Matched to:" }),
    ).toContainText("Blake Student");

    const packet2 = cards.nth(1);
    await packet2.getByLabel("Exclusion reason").fill("Blank/duplicate page");
    await packet2.getByRole("button", { name: "Exclude", exact: true }).click();
    await expect(
      packet2.locator("p", { hasText: "Excluded:" }),
    ).toContainText("Blank/duplicate page");

    await expect(
      page.getByText(/Verification complete — 1 confirmed, 1 excluded/),
    ).toBeVisible();
  });
});
