import type { Page } from "@playwright/test";

/**
 * Shared API-mocked harness for the exam-template editor surface
 * (exam template at /courses/c1/exams/7/exam-template). Extracted from
 * template-numeric-editing.spec.ts so the keyboard-contract and axe-scan
 * specs exercise the same realistic component tree without a backend.
 *
 * Fully API-mocked: nothing reaches a live server. The catch-all is
 * registered FIRST because Playwright matches routes in reverse
 * registration order — any endpoint a spec does not explicitly mock
 * must never hit a real backend (an authenticated-endpoint 401 would
 * bounce the SPA to the login page mid-test).
 */

export const TEMPLATE_COURSE = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: false,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

export const TEMPLATE_REVISION = {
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

export const TEMPLATE = {
  id: 3,
  assignment_id: 7,
  current_revision: TEMPLATE_REVISION,
  versions: [
    {
      id: 11,
      label: "A",
      position: 0,
      revision: 1,
      applicable_questions: [901],
      marker_texts: [],
      has_marker: false,
      current_revision: TEMPLATE_REVISION,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    },
  ],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

export const TEMPLATE_OUTLINE = {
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
export const PNG_1PX = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

/** Register the catch-all plus auth/session endpoints every
 * authenticated staff surface needs. Returns nothing; individual specs
 * layer feature endpoints on top (later registrations win). */
export async function mockBaseStaffApis(
  page: Page,
  opts: { keyboardShortcutsEnabled?: boolean } = {},
) {
  await page.route(/\/api\/v1\//, (route) =>
    route.fulfill({
      status: 404,
      json: { detail: "not mocked", code: "not_found", request_id: "t" },
    }),
  );
  await page.route(/\/api\/v1\/auth\/csrf\/$/, (route) =>
    route.fulfill({ json: { csrf_token: "test-csrf" } }),
  );
  await page.route(/\/api\/v1\/auth\/me\/$/, (route) => {
    if (route.request().method() === "PATCH") {
      // Echo the posted preference so settings round-trips reflect what
      // the user actually saved rather than the spec's initial state.
      const body = route.request().postDataJSON() as {
        keyboard_shortcuts_enabled?: boolean;
      } | null;
      return route.fulfill({
        json: {
          id: "u1",
          email: "instructor@example.com",
          first_name: "Ira",
          last_name: "Instructor",
          is_superuser: false,
          is_learner: false,
          keyboard_shortcuts_enabled:
            body?.keyboard_shortcuts_enabled !== false,
        },
      });
    }
    return route.fulfill({
      json: {
        id: "u1",
        email: "instructor@example.com",
        first_name: "Ira",
        last_name: "Instructor",
        is_superuser: false,
        is_learner: false,
        ...(opts.keyboardShortcutsEnabled === false
          ? { keyboard_shortcuts_enabled: false }
          : {}),
      },
    });
  });
  await page.route(/\/api\/v1\/courses\/$/, (route) =>
    route.fulfill({ json: { results: [TEMPLATE_COURSE] } }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/$/, (route) =>
    route.fulfill({ json: TEMPLATE_COURSE }),
  );
  // Settings-page surface: empty LMS connections plus the public config
  // registry so /settings renders its real sections.
  await page.route(/\/api\/v1\/lms\/connections\/$/, (route) =>
    route.fulfill({ json: { results: [] } }),
  );
  await page.route(/\/api\/v1\/config\/$/, (route) =>
    route.fulfill({
      json: {
        version: "test",
        demo_mode: false,
        lms_providers: [],
        ocr_providers: [],
      },
    }),
  );
}

/** Mock the exam-template editor surface end to end. */
export async function mockTemplateApis(page: Page) {
  await mockBaseStaffApis(page);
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
    route.fulfill({ json: TEMPLATE_OUTLINE }),
  );
  await page.route(
    /\/api\/v1\/courses\/c1\/assignments\/7\/exam-template\/revisions\/\d+\/pages\/\d+\/render\/$/,
    (route) => route.fulfill({ contentType: "image/png", body: PNG_1PX }),
  );
  await page.route(
    /\/api\/v1\/courses\/c1\/assignments\/7\/exam-template\/revisions\/30\/$/,
    async (route) => {
      if (route.request().method() === "PUT") {
        await route.fulfill({ json: { ...TEMPLATE_REVISION, revision: 2 } });
        return;
      }
      await route.fulfill({ json: TEMPLATE_REVISION });
    },
  );
}
