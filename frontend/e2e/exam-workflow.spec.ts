import { expect, test, type Page } from "@playwright/test";

/**
 * Phase 3 uploaded-exam walkthrough against a live seeded demo backend
 * (P03-GATE browser evidence). Requires the demo dataset seeded with
 * CORNMARK_DEMO_MODE=1 — it contains an uploaded-exam assignment
 * ("Exam 1 - Written" in Biology 101) with a template revision, two
 * READY scan batches, and four candidate packets carrying deterministic
 * OCR-suggestion fixtures (engine labeled "demo-seed").
 *
 * Covers the PLAN.md Phase 3 gate UI flow: review crops and OCR
 * suggestions, override an incorrect match, manually resolve unmatched
 * packets (confirm + unconfirm), collision rejection, and verification
 * completion.
 *
 * The second test uploads a scan batch whose split runs through the real
 * job pipeline, so a Celery worker consuming the sync queue must be
 * running against the same dev database/broker:
 *   cd backend && DJANGO_DEBUG=1 uv run celery -A config worker --pool=solo -Q sync,celery
 *
 * A third test continues the verified uploaded-exam state through
 * outline/rubric publication, grading of the packet-sourced version,
 * instructor review approval, and controlled export — the uploaded-exam
 * half of the Phase 10 golden path. It depends on the second test's
 * verified state, so run the whole file.
 *
 * Run:
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 *   cd frontend && CORNMARK_E2E_LIVE=1 pnpm exec playwright test e2e/exam-workflow.spec.ts
 */

const LIVE = Boolean(process.env.CORNMARK_E2E_LIVE);

const INSTRUCTOR = {
  email: "instructor@demo.cornmark.com",
  password: "cornmark-demo",
};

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

test.describe("uploaded-exam verify-matches workflow", () => {
  test.skip(!LIVE, "requires CORNMARK_E2E_LIVE=1 and a seeded demo backend");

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

    // Walk the UI: course exams page → exam template → scan batches →
    // Verify Matches.
    await page.goto(`/courses/${course!.id}/exams`);
    await page
      .getByRole("row", { name: /Exam 1 - Written/ })
      .getByRole("link", { name: "Template" })
      .click();
    await expect(page).toHaveURL(
      `/courses/${course!.id}/assignments/${assignment!.id}/exam-template`,
    );

    await page.getByRole("link", { name: "Scan batches →" }).click();
    await expect(page).toHaveURL(
      `/courses/${course!.id}/assignments/${assignment!.id}/scan-batches`,
    );

    // The scan batches page lists both READY batches with packets.
    await expect(page.getByText("batch-a.pdf")).toBeVisible();
    await expect(page.getByText("batch-b.pdf")).toBeVisible();
    await expect(page.getByText(/2 packets,.*ready/).first()).toBeVisible();

    await page.getByRole("link", { name: "Verify matches →" }).click();
    await expect(page).toHaveURL(
      `/courses/${course!.id}/assignments/${assignment!.id}/verify-matches`,
    );

    // All four packets are candidates awaiting review. Packet indexes
    // restart per batch, so target cards by list position.
    await expect(
      page.getByText(
        /Verification incomplete — no packets confirmed yet \(4 of 4 packets unconfirmed\)/,
      ),
    ).toBeVisible();
    const cards = page
      .locator("section")
      .filter({ has: page.getByRole("heading", { name: /Packet \d/ }) });
    await expect(cards).toHaveCount(4);

    // --- Packet 1 (batch A): OCR suggestion review + incorrect match ---
    const packet1 = cards.nth(0);

    // The seeded suggestion points at the wrong student (Casey). The
    // suggestion block is collapsed by default; expand it first.
    await packet1
      .getByRole("button", { name: /OCR suggestion:.*— show/ })
      .click();
    await expect(
      packet1.locator("p", { hasText: "OCR suggestion:" }),
    ).toContainText("suggested");
    await expect(
      packet1.locator("p", { hasText: "OCR suggestion:" }),
    ).toContainText("Casey Learner");

    // Identity crops render from the template regions (auto-loaded).
    await expect(packet1.getByRole("img", { name: /name crop/ })).toBeVisible();
    await expect(packet1.getByRole("img", { name: /id crop/ })).toBeVisible();

    // OCR read detail is inspectable per region. Read labels no longer
    // carry the packet page index, so match the kind + raw text.
    await packet1.getByRole("button", { name: /Show OCR text/ }).click();
    await expect(
      packet1.locator("li", { hasText: "name: Casey Learner" }),
    ).toBeVisible();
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
    // The per-packet match-history disclosure was removed (#182); the
    // audited correction above is still reflected in "Matched to:".
    await expect(packet1.getByText(/Match history/)).toHaveCount(0);

    // --- Packet 2 (batch A): ambiguous suggestion — left unconfirmed,
    // which now simply ignores it for grading ---
    const packet2 = cards.nth(1);
    await packet2
      .getByRole("button", { name: /OCR suggestion:.*— show/ })
      .click();
    await expect(
      packet2.locator("p", { hasText: "OCR suggestion:" }),
    ).toContainText("ambiguous");

    // --- Packet 3 (batch B): unresolved → manual roster confirm ---
    const packet3 = cards.nth(2);
    await packet3
      .getByRole("button", { name: /OCR suggestion:.*— show/ })
      .click();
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

    // --- Packet 4 (batch B): pending OCR, collision, then unconfirmed ---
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
    // Left unconfirmed, packet 4 is ignored for grading.

    // Verification completes with two confirmed; the two unconfirmed
    // packets are ignored rather than excluded.
    await expect(
      page.getByText(
        /Verification complete — 2 confirmed, 2 unconfirmed packets ignored/,
      ),
    ).toBeVisible();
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

    await page.goto(`/courses/${course!.id}/exams`);
    await page.getByRole("button", { name: "New exam" }).click();
    await page
      .getByLabel("Canvas assignment")
      .selectOption(String(assignment.id));
    await page.getByRole("button", { name: "Continue to template" }).click();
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
    // Version cards are collapsed by default; expand the first one.
    await page.getByRole("button", { name: /^Version / }).click();
    await expect(page.getByText(/Revision 1 · 1 pages/)).toBeVisible();

    // Mark name and ID regions by dragging on the rendered page.
    const pageImg = page.getByRole("img", { name: "Template page 1" });
    // The render endpoint can be slow on CI; dragging before the image
    // finishes loading lands coordinates on the wrong box.
    await pageImg.evaluate((img: HTMLImageElement) =>
      img.complete && img.naturalWidth > 0
        ? true
        : new Promise((resolve) => {
            img.addEventListener("load", () => resolve(true), {
              once: true,
            });
          }),
    );
    // The page is taller than the viewport and the image's lower half can
    // sit below the fold: a mouse.up landing off-viewport never completes
    // the draw gesture. Pin the kind select to the top of the viewport so
    // it stays visible for both selectOption calls while the upper part
    // of the image remains on-screen for the drags.
    await page
      .getByLabel(/New region kind/)
      .evaluate((el) =>
        el.scrollIntoView({ block: "start", behavior: "instant" }),
      );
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
    // Draw below the name region but still in the upper part of the
    // page image, clear of its edge/corner resize handles.
    await drag(0.05, 0.22, 0.60, 0.32);
    await expect(page.getByText("NAME · page 1")).toBeVisible();
    await expect(page.getByText("ID · page 1")).toBeVisible();

    // Saving creates revision 2 carrying the regions.
    await page
      .getByRole("button", { name: "Save as new revision" })
      .click();
    await expect(page.getByText(/Revision 2 · 1 pages/)).toBeVisible();

    // Scan batches live on their own page.
    await page.getByRole("link", { name: "Scan batches →" }).click();
    await expect(page).toHaveURL(/\/scan-batches$/);

    // Upload a two-page scan batch; the sync-queue worker splits it into
    // two one-page packets. Poll the API until the split job finishes.
    await page
      .getByLabel("Scanned exam batch PDF")
      .setInputFiles("e2e/fixtures/exam-scan-2page.pdf");
    await page.getByRole("button", { name: "Upload batch" }).click();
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
    await expect(page.getByText(/2 packets,.*ready/)).toBeVisible();

    // Verify Matches: two candidates from the UI-uploaded batch.
    await page.getByRole("link", { name: "Verify matches →" }).click();
    await expect(page).toHaveURL(/\/verify-matches$/);
    await expect(
      page.getByText(
        /Verification incomplete — no packets confirmed yet \(2 of 2 packets unconfirmed\)/,
      ),
    ).toBeVisible();
    const cards = page
      .locator("section")
      .filter({ has: page.getByRole("heading", { name: /Packet \d/ }) });
    await expect(cards).toHaveCount(2);

    // Confirm packet 1 to the only course-2 enrollee; packet 2 stays unconfirmed.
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

    // Packet 2 is left unconfirmed — ignored for grading.
    await expect(
      page.getByText(
        /Verification complete — 1 confirmed, 1 unconfirmed packet ignored/,
      ),
    ).toBeVisible();
  });

  // Requires the template/batch test above (or equivalent verified
  // state): Biology 202 / "Midterm - Written" must have completed match
  // verification with at least one confirmed packet.
  test("confirmed packets flow through grading, review, and export", async ({
    page,
  }) => {
    test.setTimeout(300_000);
    await page.goto("/login");
    await page.getByLabel("Email address").fill(INSTRUCTOR.email);
    await page.getByLabel("Password").fill(INSTRUCTOR.password);
    await page.getByRole("button", { name: "Log in" }).click();
    await expect(page).toHaveURL("/");

    const coursesRes = await page.request.get("/api/v1/courses/");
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

    // Match verification must be complete with a confirmed packet —
    // the state the template/batch test leaves behind.
    const verificationRes = await page.request.get(`${b("/exam-verification/")}`);
    expect(verificationRes.status()).toBe(200);
    const verification = (await verificationRes.json()) as {
      complete: boolean;
      confirmed: number;
    };
    expect(
      verification.complete && verification.confirmed >= 1,
      "uploaded-exam verification complete with a confirmed packet",
    ).toBe(true);

    // --- Outline + rubric + publish: two 60-point leaves (LMS maximum
    // 120.00), one 45.00 additive item each → approved total 90.00. ---
    const outlineRes = await page.request.get(`${b("/outline/")}`);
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
      for (const title of ["Packet Leaf A", "Packet Leaf B"]) {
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

    // --- The gradable work must be the confirmed packet's version, not
    // the earlier LMS attempt. ---
    const queueRes = await page.request.get(`${b("/grading/queue/")}`);
    expect(queueRes.status()).toBe(200);
    const versions = (
      (await queueRes.json()) as {
        versions: { version_id: number; student_name: string }[];
      }
    ).versions;
    expect(versions.length, "gradable versions").toBeGreaterThan(0);
    for (const v of versions) {
      const wsRes = await page.request.get(
        `${b(`/grading/versions/${v.version_id}/workspace/`)}`,
      );
      const ws = (await wsRes.json()) as {
        version: { source_type: string };
      };
      expect(
        ws.version.source_type,
        `version ${v.version_id} (${v.student_name}) is packet-sourced`,
      ).toBe("uploaded_exam");
    }

    // --- Grade every gradable version on every leaf. ---
    for (const v of versions) {
      for (const [i, qid] of leafIds.entries()) {
        const lookup = await page.request.get(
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
            doc.selected_item_ids.includes(itemIds[i]);
          const res = await page.request.patch(
            `${b(`/grading/results/${doc.id}/`)}`,
            {
              headers: { "X-CSRFToken": await csrf(page) },
              data: {
                expected_revision: doc.revision,
                ...(already ? {} : { selected_item_ids: [itemIds[i]] }),
              },
            },
          );
          expect(res.status(), `grade ${v.student_name}/${qid}`).toBe(200);
        } else {
          expect(lookup.status()).toBe(404);
          const res = await apiPost(page, `${b("/grading/results/")}`, {
            expected_revision: 0,
            submission_version_id: v.version_id,
            question_id: qid,
            selected_item_ids: [itemIds[i]],
            });
          expect(res.status(), `create grade ${v.student_name}/${qid}`).toBe(201);
        }
      }
    }

    // --- Instructor review approval + controlled export through the UI. ---
    await page.goto(
      `/courses/${courseId}/assignments/${assignmentId}/review`,
    );
    await expect(
      page.getByRole("heading", { name: "Review totals" }),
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
      .filter({ has: page.getByRole("heading", { name: "Grade export" }) })
      .last();
    const priorBatchCount = await exportSection.locator("li").count();
    await page
      .getByRole("button", { name: "Export approved totals" })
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
