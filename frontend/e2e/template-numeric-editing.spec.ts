import { expect, test, type Page } from "@playwright/test";

/**
 * Keyboard-evidence spec for the numeric template region editor
 * (A11Y-01 residual item 4 — TESTING.md flags template region editing
 * as high-risk, requiring keyboard-operable evidence).
 *
 * Fully API-mocked: no live backend, no demo data, nothing written to
 * shared state — the revision PUT is intercepted and asserted, never
 * persisted. Runs in the standard browser matrix locally and in CI.
 *
 * The workflow under test: every region exposes labelled numeric inputs
 * (page/x/y/width/height, normalized 0-1) that commit on Enter or blur,
 * reject out-of-page input without losing the draft, revert on Escape,
 * and feed the same immutable-revision save as drag gestures.
 */

const COURSE = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: false,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

const REVISION = {
  id: 30,
  version: 11,
  revision: 1,
  page_count: 2,
  page_dimensions: [
    { width_pt: 612, height_pt: 792 },
    { width_pt: 612, height_pt: 792 },
  ],
  regions: [
    { kind: "name", page: 0, rect: [0.1, 0.1, 0.5, 0.1] },
    { kind: "question", page: 1, rect: [0.2, 0.3, 0.4, 0.2], question_id: 901 },
  ],
  settings: { rotation_degrees: 0 },
  processing_version: "test",
  created_at: "2026-01-01T00:00:00Z",
};

const TEMPLATE = {
  id: 3,
  assignment_id: 7,
  current_revision: REVISION,
  versions: [
    {
      id: 11,
      label: "A",
      position: 0,
      revision: 1,
      applicable_questions: [901],
      marker_texts: [],
      has_marker: false,
      current_revision: REVISION,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const OUTLINE = {
  questions: [
    {
      id: 901,
      parent_id: null,
      title: "Question 1",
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
  published_at: null,
  published_by_email: null,
  revision: 1,
  grading_started: false,
  supports_answer_groups: false,
};

// 1x1 transparent PNG — the region list under test renders independent
// of the page image, which only needs to not error.
const PNG_1PX = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

async function mockTemplateApis(page: Page) {
  // Catch-all FIRST (Playwright matches routes in reverse registration
  // order): anything the spec does not explicitly mock must never reach
  // a real backend — an authenticated-endpoint 401 would bounce the SPA
  // to the login page mid-test.
  await page.route(/\/api\/v1\//, (route) =>
    route.fulfill({
      status: 404,
      json: { detail: "not mocked", code: "not_found", request_id: "t" },
    }),
  );
  await page.route(/\/api\/v1\/auth\/csrf\/$/, (route) =>
    route.fulfill({ json: { csrf_token: "test-csrf" } }),
  );
  await page.route(/\/api\/v1\/auth\/me\/$/, (route) =>
    route.fulfill({
      json: {
        id: "u1",
        email: "instructor@example.com",
        first_name: "Ira",
        last_name: "Instructor",
        is_superuser: false,
        is_learner: false,
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/$/, (route) =>
    route.fulfill({ json: { results: [COURSE] } }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/$/, (route) =>
    route.fulfill({ json: COURSE }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/$/, (route) =>
    route.fulfill({
      json: {
        id: "7",
        name: "Exam 1",
        points_possible: "10.00",
        ingestion_mode: "uploaded_scans",
      },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/exam-template\/$/, (route) =>
    route.fulfill({ json: TEMPLATE }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/outline\/$/, (route) =>
    route.fulfill({ json: OUTLINE }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/assignments\/7\/exam-template\/revisions\/\d+\/pages\/\d+\/render\/$/, (route) =>
    route.fulfill({ contentType: "image/png", body: PNG_1PX }),
  );
}

test.describe("template numeric region editing (keyboard)", () => {
  test("numeric geometry inputs are labelled, keyboard-editable, validated, and saved", async ({
    page,
  }) => {
    await mockTemplateApis(page);
    await page.route(
      /\/api\/v1\/courses\/c1\/assignments\/7\/exam-template\/revisions\/30\/$/,
      async (route) => {
        if (route.request().method() === "PUT") {
          await route.fulfill({ json: { ...REVISION, revision: 2 } });
          return;
        }
        await route.fulfill({ json: REVISION });
      },
    );

    await page.goto("/courses/c1/exams/7/exam-template");

    // Every region exposes labelled numeric geometry inputs — the
    // structural, non-spatial equivalent of the drag canvas.
    const nameRegion = page.getByRole("listitem").filter({ hasText: "NAME region" });
    const xInput = nameRegion.getByLabel("X (0–1 of page width)");
    const yInput = nameRegion.getByLabel("Y (0–1 of page height)");
    const wInput = nameRegion.getByLabel("Width (0–1)");
    const hInput = nameRegion.getByLabel("Height (0–1)");
    const pageInput = nameRegion.getByLabel("Page (1–2)");
    await expect(xInput).toBeVisible();
    await expect(yInput).toBeVisible();
    await expect(wInput).toBeVisible();
    await expect(hInput).toBeVisible();
    await expect(pageInput).toBeVisible();
    // Revision page geometry is exposed as text.
    await expect(page.getByText(/612/).first()).toBeVisible();

    // Keyboard edit: type a new x and commit with Enter — no pointer
    // drag anywhere in the workflow.
    await xInput.click();
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.type("0.25");
    await page.keyboard.press("Enter");
    await expect(xInput).toHaveValue("0.25");
    await expect(
      page.getByRole("listitem").filter({ hasText: "NAME region" }),
    ).not.toHaveText(/would leave the page/);

    // Validation: an out-of-page x is rejected with programmatic error
    // text and the draft is preserved rather than silently lost.
    await xInput.click();
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.type("0.95");
    await page.keyboard.press("Enter");
    const errorText = nameRegion.getByText(/would leave the page/);
    await expect(errorText).toBeVisible();
    await expect(xInput).toHaveValue("0.95");
    await expect(xInput).toHaveAttribute("aria-invalid", "true");

    // Escape reverts the invalid draft to the committed value.
    await page.keyboard.press("Escape");
    await expect(xInput).toHaveValue("0.25");
    await expect(errorText).not.toBeVisible();

    // A second valid edit plus page move, committed by blur (Tab) rather
    // than Enter — both commit paths are keyboard-operable.
    await yInput.click();
    await page.keyboard.press("ControlOrMeta+a");
    await page.keyboard.type("0.4");
    await page.keyboard.press("Tab");
    await expect(yInput).toHaveValue("0.4");

    // Save rides the immutable-revision PUT with the edited geometry.
    const putRequest = page.waitForRequest((req) =>
      req.method() === "PUT" && req.url().includes("/revisions/30/"),
    );
    await page.getByRole("button", { name: "Save as new revision" }).click();
    const put = await putRequest;
    // multipart/form-data: the regions field is a JSON part whose
    // content follows the blank line after its Content-Disposition
    // header; line endings differ per browser, so match loosely.
    const body = put.postData() ?? "";
    const match = /name="regions"[\s\S]*?\r?\n\r?\n(\[[^\r\n]*\])/.exec(body);
    expect(match, `regions part in PUT body: ${body.slice(0, 300)}`).not.toBeNull();
    const regions = JSON.parse(match![1]) as { kind: string; rect: number[]; page: number }[];
    const nameEntry = regions.find((r) => r.kind === "name");
    expect(nameEntry).toBeTruthy();
    expect(nameEntry!.rect[0]).toBeCloseTo(0.25, 5);
    expect(nameEntry!.rect[1]).toBeCloseTo(0.4, 5);
    // The untouched question region saves unchanged.
    const qEntry = regions.find((r) => r.kind === "question");
    expect(qEntry!.rect[0]).toBeCloseTo(0.2, 5);
  });
});
