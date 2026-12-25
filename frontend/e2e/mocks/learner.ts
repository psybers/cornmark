import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import type { Page } from "@playwright/test";

/**
 * Shared API-mocked learner harness. The fixtures mirror the jsdom learner
 * page tests, with the course id spelled c1 for concise route matching.
 * Every helper starts from a 404 catch-all registered first (Playwright
 * matches routes in reverse registration order), so an unmocked endpoint can
 * never reach a backend or silently become an unauthenticated redirect.
 */

const PDF_2PAGE = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), "..", "fixtures", "exam-scan-2page.pdf"),
);

export const LEARNER_REGISTRATION = {
  id: "7",
  email: "learner@example.edu",
  name: "Alex Doe",
  status: "approved",
  course_links: [
    {
      id: "9",
      course_id: "c1",
      course_name: "Biology 101",
      status: "approved",
      auto_approved: false,
      enrollment_id: "3",
      student_name: "Alex Doe",
      enrollment_state: "active",
      decided_at: "2026-01-02T00:00:00Z",
      created_at: "2026-01-01T00:00:00Z",
    },
    {
      id: "10",
      course_id: "c2",
      course_name: "Chemistry 201",
      status: "pending",
      auto_approved: false,
      enrollment_id: null,
      student_name: null,
      enrollment_state: null,
      decided_at: null,
      created_at: "2026-01-03T00:00:00Z",
    },
  ],
  decided_by_email: "instructor@example.edu",
  decided_at: "2026-01-02T00:00:00Z",
  created_at: "2026-01-01T00:00:00Z",
};

function jsonError(status: number, detail = "not mocked") {
  return {
    status,
    json: { detail, code: status === 404 ? "not_found" : "error", request_id: "t" },
  };
}

/** Base authenticated learner session plus shell/config endpoints. */
export async function mockBaseLearnerApis(page: Page) {
  await page.route(/\/api\/v1\//, (route) => route.fulfill(jsonError(404)));
  await page.route(/\/api\/v1\/auth\/csrf\/$/, (route) =>
    route.fulfill({ json: { csrf_token: "test-csrf" } }),
  );
  await page.route(/\/api\/v1\/auth\/me\/$/, (route) => {
    if (route.request().method() === "PATCH") {
      const body = route.request().postDataJSON() as Record<string, unknown> | null;
      return route.fulfill({
        json: {
          id: "u2",
          email: "learner@example.edu",
          first_name: "Alex",
          last_name: "Doe",
          is_superuser: false,
          is_learner: true,
          ...body,
        },
      });
    }
    return route.fulfill({
      json: {
        id: "u2",
        email: "learner@example.edu",
        first_name: "Alex",
        last_name: "Doe",
        is_superuser: false,
        is_learner: true,
        keyboard_shortcuts_enabled: true,
      },
    });
  });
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
  await page.route(/\/api\/v1\/notifications\/preferences\/$/, (route) =>
    route.fulfill({
      json: {
        staff_join_request: true,
        staff_regrade_request: true,
        staff_grade_release: true,
        learner_assignment_open: true,
        learner_grade_release: true,
        learner_regrade_request: true,
        learner_submission_receipt: true,
        // Opt-in deadline features default off in production.
        learner_deadline_reminder: false,
        learner_digest_frequency: "off",
        audiences: { staff: false, learner: true },
      },
    }),
  );
  await page.route(/\/api\/v1\/learner\/registration\/$/, (route) =>
    route.fulfill({ json: LEARNER_REGISTRATION }),
  );
}

export const LEARNER_PROJECT = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Build a parser",
  points_possible: "20.00",
  state: "published",
  language: "python",
  published: true,
  open_at: null,
  due_at: null,
  attempt_limit: 3,
  cooldown: null,
  allow_student_dependencies: true,
  description: "Implement the parser described in class.",
  attempts_used: 1,
  attempts_remaining: 2,
  cooldown_until: null,
  revision: 2,
  active_version: { id: 11, version: 1 },
  grade_released: true,
  released: true,
  group_submissions: false,
  time_zone: "America/Chicago",
};

export const LEARNER_EXAM_SUMMARY = {
  id: 11,
  name: "Midterm",
  points_possible: "20.00",
  due_at: null,
  time_zone: "America/Chicago",
  grade_released: true,
};

export const LEARNER_PDF_SUMMARY = {
  id: 7,
  assignment_id: 5,
  name: "Lab report",
  points_possible: "25.00",
  effective_open_at: null,
  effective_due_at: "2099-03-01T23:59:00Z",
  group_submissions: false,
  time_zone: "America/Chicago",
  submission: {
    id: 41,
    state: "submitted",
    attempt_count: 1,
    last_attempt_at: "2099-01-15T10:00:00Z",
    subject: { kind: "student", enrollment_id: 3 },
  },
  can_upload: true,
  grade_released: false,
  late_acceptance_deadline: null,
};

export const LEARNER_QUIZ_SUMMARY = {
  id: 5,
  title: "Quiz 1",
  points_possible: "10.00",
  opens_at: null,
  due_at: "2099-01-01T00:00:00Z",
  attempt_state: "not_started",
  state: "published",
  grade_released: false,
  late_acceptance_deadline: null,
  time_zone: "America/Chicago",
};

/** Home-page coursework lists with one representative of each kind. */
export async function mockLearnerCourseworkApis(page: Page) {
  await mockBaseLearnerApis(page);
  await page.route(/\/api\/v1\/learner\/courses\/c1\/code-projects\/$/, (route) =>
    route.fulfill({ json: [LEARNER_PROJECT] }),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/exams\/$/, (route) =>
    route.fulfill({ json: [LEARNER_EXAM_SUMMARY] }),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/assignments\/$/, (route) =>
    route.fulfill({ json: [LEARNER_PDF_SUMMARY] }),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/quizzes\/$/, (route) =>
    route.fulfill({ json: { quizzes: [LEARNER_QUIZ_SUMMARY] } }),
  );
}

const PDF_VERSION = {
  id: 61,
  attempt: 1,
  submitted_at: "2099-01-15T10:00:00Z",
  page_count: 2,
  files: [{ id: 71, filename: "report.pdf", size_bytes: 204800, page_count: 2 }],
  selections: [
    { question_id: 21, title: "Problem 1", points: "10.00", pages: [1] },
    { question_id: 22, title: "Problem 2", points: "15.00", pages: [2] },
  ],
};

export const PDF_DETAIL = {
  ...LEARNER_PDF_SUMMARY,
  description: "Upload your **lab report** PDF.",
  submission_format: "freeform",
  template_available: false,
  allow_late_submissions: false,
  max_file_bytes: 50 * 1024 * 1024,
  max_file_pages: 200,
  template_page_count: null,
  submission_detail: {
    id: 41,
    state: "submitted",
    subject: { kind: "student", enrollment_id: 3 },
    attempt_count: 1,
    versions: [PDF_VERSION],
  },
};

export const PDF_SELECTIONS = {
  version_id: 61,
  attempt: 1,
  editable: true,
  selections: [
    { question_id: 21, title: "Problem 1", points: "10.00", pages: [1] },
    { question_id: 22, title: "Problem 2", points: "15.00", pages: [] },
  ],
};

export const PDF_GRADES = {
  pdf_id: 7,
  assignment_id: 5,
  name: "Lab report",
  points_possible: "25.00",
  released_at: "2099-02-01T00:00:00Z",
  regrade_requests_enabled: true,
  regrade_request_deadline: "2099-03-01T05:59:59Z",
  time_zone: "America/Chicago",
  version: { id: 61, attempt: 1 },
  total: "18.00",
  adjusted_total: null,
  late_penalty: null,
  all_graded: true,
  questions: [
    {
      id: 21,
      title: "Problem 1",
      points: "10.00",
      scoring_mode: "rubric",
      answer_crop_available: false,
      regrade_requests: [],
      result: {
        status: "graded",
        score: "8.00",
        adjustment: "0.00",
        comment: "Good work.",
        items: [
          {
            id: 91,
            title: "Core method",
            description: "Used the right approach",
            points: "8.00",
            group: null,
          },
        ],
      },
    },
    {
      id: 22,
      title: "Problem 2",
      points: "15.00",
      scoring_mode: "rubric",
      answer_crop_available: false,
      regrade_requests: [
        {
          id: 31,
          reason: "Please check the second part.",
          status: "pending",
          resolution_note: "",
          created_at: "2099-02-02T00:00:00Z",
          resolved_at: null,
          score_before: null,
          score_after: null,
        },
      ],
      result: {
        status: "graded",
        score: "10.00",
        adjustment: "0.00",
        comment: "",
        items: [],
      },
    },
  ],
};

/** Learner PDF assignment. `emptyUpload` removes the attempt/grades so the
 * initial upload form is the surface under test. */
export async function mockLearnerPdfApis(
  page: Page,
  opts: { emptyUpload?: boolean; gradeReleased?: boolean } = {},
) {
  await mockBaseLearnerApis(page);
  const gradeReleased = opts.gradeReleased ?? !opts.emptyUpload;
  const detail = {
    ...PDF_DETAIL,
    grade_released: gradeReleased,
    can_upload: true,
    submission_detail: opts.emptyUpload ? null : PDF_DETAIL.submission_detail,
    submission: opts.emptyUpload ? null : PDF_DETAIL.submission,
  };
  const selections = structuredClone(PDF_SELECTIONS);
  await page.route(/\/api\/v1\/learner\/courses\/c1\/assignments\/7\/$/, (route) =>
    route.fulfill({ json: detail }),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/assignments\/7\/group\/$/, (route) =>
    route.fulfill(jsonError(404, "groups disabled")),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/assignments\/7\/selections\/$/, (route) => {
    if (route.request().method() === "PUT") {
      const body = route.request().postDataJSON() as { question_id?: number; pages?: number[] } | null;
      const item = selections.selections.find((s) => s.question_id === body?.question_id);
      if (item) item.pages = body?.pages ?? [];
      // Saving the final selection is the end of the learner-editable phase
      // in this fixture; a later reload represents the staff release moment.
      detail.grade_released = true;
    }
    return route.fulfill({ json: selections });
  });
  await page.route(/\/api\/v1\/learner\/courses\/c1\/assignments\/7\/submission\/$/, (route) => {
    if (route.request().method() === "POST") {
      const submission = {
        id: 41,
        state: "submitted",
        subject: { kind: "student", enrollment_id: 3 },
        attempt_count: 1,
        versions: [{ ...PDF_VERSION, id: 62, attempt: 1 }],
      };
      // The page refetches assignment detail after upload; keep the
      // otherwise-static detail fixture in step with the accepted attempt.
      detail.submission_detail = submission;
      detail.submission = { id: 41, state: "submitted" };
      return route.fulfill({ status: 201, json: submission });
    }
    return route.fulfill(jsonError(405, "method"));
  });
  await page.route(/\/api\/v1\/learner\/courses\/c1\/assignments\/7\/grades\/$/, (route) =>
    route.fulfill({ json: PDF_GRADES }),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/assignments\/7\/regrade-requests\/$/, (route) => {
    if (route.request().method() !== "POST") return route.fulfill(jsonError(405, "method"));
    const body = route.request().postDataJSON() as { reason?: string } | null;
    return route.fulfill({
      status: 201,
      json: {
        id: 91,
        reason: body?.reason ?? "",
        status: "pending",
        resolution_note: "",
        created_at: "2099-02-03T00:00:00Z",
        resolved_at: null,
          score_before: null,
          score_after: null,
      },
    });
  });
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/assignments\/7\/submission\/files\/71\/page-text\/$/,
    (route) =>
      route.fulfill({
        json: {
          status: "complete",
          pages: [
            { page: 1, text: "Problem 1 answer text", source: "embedded" },
            { page: 2, text: "Problem 2 answer text", source: "embedded" },
          ],
        },
      }),
  );
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/assignments\/7\/submission\/files\/71\/(\?.*)?$/,
    (route) => route.fulfill({ contentType: "application/pdf", body: PDF_2PAGE }),
  );
}

const SHORT_ANSWER = {
  id: 11,
  parent_id: null,
  position: 0,
  title: "Define osmosis",
  body: "",
  kind: "leaf",
  depth: 0,
  question_type: "short_answer",
  selection_mode: null,
  options: [],
  match_lefts: [],
  match_rights: [],
};

const ESSAY = {
  ...SHORT_ANSWER,
  id: 12,
  position: 1,
  title: "Explain diffusion",
  question_type: "essay",
};

const GROUP_A = {
  ...SHORT_ANSWER,
  id: 20,
  position: 1,
  title: "Section A",
  kind: "group",
  question_type: null,
};

const Q_IN_A = {
  ...SHORT_ANSWER,
  id: 21,
  parent_id: 20,
  position: 0,
  title: "Question in A",
  depth: 1,
};

const GROUP_B = {
  ...GROUP_A,
  id: 24,
  position: 3,
  title: "Section B",
  depth: 0,
};

const Q_IN_B = {
  ...SHORT_ANSWER,
  id: 25,
  parent_id: 24,
  position: 0,
  title: "Question in B",
  depth: 1,
};

export const QUIZ_DETAIL = {
  id: 5,
  title: "Quiz 1",
  description: "Answer both questions.",
  state: "published",
  points_possible: "10.00",
  opens_at: null,
  due_at: "2099-01-01T00:00:00Z",
  time_limit_minutes: null,
  extra_time_minutes: 0,
  time_zone: "America/Chicago",
  paginate_by_group: false,
  questions: [SHORT_ANSWER, ESSAY],
};

export const PAGINATED_QUIZ_DETAIL = {
  ...QUIZ_DETAIL,
  paginate_by_group: true,
  questions: [SHORT_ANSWER, GROUP_A, Q_IN_A, GROUP_B, Q_IN_B],
};

export function quizAttempt(overrides: Record<string, unknown> = {}) {
  return {
    id: 1,
    state: "in_progress",
    submitted_at: null,
    created_at: "2026-01-01T00:00:00Z",
    writable: true,
    student_writable: true,
    opens_at: null,
    due_at: "2099-01-01T00:00:00Z",
    started_at: "2026-01-01T00:00:00Z",
    auto_submit_at: null,
    extra_time_minutes: 0,
    regrade_requests_enabled: true,
    regrade_request_deadline: "2099-06-01T05:59:59Z",
    time_zone: "America/Chicago",
    responses: {},
    grades: {},
    correct_answers: {},
    answer_feedback: {},
    regrade_requests: {},
    released: false,
    ...overrides,
  };
}

export const RELEASED_QUIZ_ATTEMPT = quizAttempt({
  state: "submitted",
  submitted_at: "2026-01-02T00:00:00Z",
  writable: false,
  student_writable: false,
  released: true,
  responses: {
    "11": {
      question_id: 11,
      revision: 1,
      payload: { text: "Water moves across a membrane." },
      has_file: false,
      file_filename: null,
    },
    "12": {
      question_id: 12,
      revision: 1,
      payload: { text: "Diffusion is movement down a gradient." },
      has_file: false,
      file_filename: null,
    },
  },
  grades: {
    "11": { state: "graded", points: "5.00", max_points: "5.00", comment: "Correct." },
    "12": { state: "graded", points: "4.00", max_points: "5.00", comment: "Mostly complete." },
  },
  correct_answers: {},
  grade_totals: {
    earned: "9.00",
    possible: "10.00",
    ungraded: 0,
    complete: true,
    late_penalty: null,
    adjusted: null,
  },
});

/** Stateful learner quiz API. POST start creates the in-progress attempt,
 * response PUTs save payloads into it, and submit locks it — enough for the
 * real keyboard flow without any server. */
export async function mockLearnerQuizApis(
  page: Page,
  opts: {
    attempt?: Record<string, unknown> | null;
    paginated?: boolean;
    /** Timed quiz: 30-minute limit; combine with an attempt whose
     * auto_submit_at is in the future for the live countdown state. */
    timed?: boolean;
  } = {},
) {
  await mockBaseLearnerApis(page);
  let attempt = opts.attempt === undefined ? null : opts.attempt;
  const baseDetail = opts.paginated ? PAGINATED_QUIZ_DETAIL : QUIZ_DETAIL;
  const detail = opts.timed ? { ...baseDetail, time_limit_minutes: 30 } : baseDetail;
  await page.route(/\/api\/v1\/learner\/courses\/c1\/quizzes\/5\/$/, (route) =>
    route.fulfill({ json: detail }),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/quizzes\/5\/attempt\/$/, (route) => {
    if (route.request().method() === "POST") {
      attempt = quizAttempt();
      return route.fulfill({ json: { attempt } });
    }
    return route.fulfill({ json: { attempt } });
  });
  await page.route(/\/api\/v1\/learner\/courses\/c1\/quizzes\/5\/attempt\/submit\/$/, (route) => {
    if (attempt) {
      attempt = {
        ...attempt,
        state: "submitted",
        submitted_at: "2026-01-02T00:00:00Z",
        writable: false,
        student_writable: false,
      };
    }
    return route.fulfill({ json: { attempt } });
  });
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/quizzes\/5\/attempt\/responses\/(\d+)\/$/,
    (route) => {
      if (route.request().method() !== "PUT" || !attempt) {
        return route.fulfill(jsonError(405, "method"));
      }
      const qid = Number(/responses\/(\d+)\//.exec(route.request().url())?.[1]);
      const body = route.request().postDataJSON() as { payload?: Record<string, unknown> } | null;
      const response = {
        question_id: qid,
        revision: ((attempt.responses as Record<string, { revision?: number }>)[String(qid)]?.revision ?? -1) + 1,
        payload: body?.payload ?? {},
        has_file: false,
        file_filename: null,
      };
      attempt = {
        ...attempt,
        responses: {
          ...(attempt.responses as Record<string, unknown>),
          [String(qid)]: response,
        },
      };
      return route.fulfill({ json: { attempt } });
    },
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/quizzes\/5\/regrade-requests\/$/, (route) => {
    if (route.request().method() !== "POST") return route.fulfill(jsonError(405, "method"));
    const body = route.request().postDataJSON() as { reason?: string } | null;
    return route.fulfill({
      status: 201,
      json: {
        id: 92,
        reason: body?.reason ?? "",
        status: "pending",
        resolution_note: "",
        created_at: "2026-01-03T00:00:00Z",
        resolved_at: null,
          score_before: null,
          score_after: null,
      },
    });
  });
}

export const EXAM_DETAIL = {
  id: 11,
  name: "Midterm",
  points_possible: "20.00",
  due_at: null,
  time_zone: "America/Chicago",
  released_at: "2026-02-01T00:00:00Z",
  regrade_requests_enabled: true,
  regrade_request_deadline: "2099-02-15T05:59:59Z",
  version: { id: 5, attempt: 1, source_type: "uploaded_exam" },
  applicable_question_ids: null,
  questions: [
    {
      id: 1,
      title: "Question 1",
      points: "10.00",
      scoring_mode: "rubric",
      regrade_requests: [],
      result: {
        status: "graded",
        score: "8.00",
        adjustment: "0.00",
        comment: "Good work overall.",
        items: [
          {
            id: 21,
            title: "Setup",
            description: "Correct environment",
            points: "2.00",
            group: null,
          },
        ],
      },
    },
    {
      id: 2,
      title: "Question 2",
      points: "10.00",
      scoring_mode: "manual",
      regrade_requests: [],
      result: {
        status: "graded",
        score: "5.00",
        adjustment: "-1.00",
        comment: "Check the final step.",
        items: [],
      },
    },
  ],
  total: "13.00",
  all_graded: true,
  files: [{ id: 101, filename: "scan.pdf", position: 0, page_count: 2, status: "imported" }],
  question_regions: {
    "1": [{ page: 0, rect: [0.1, 0.1, 0.5, 0.2] }],
    "2": [{ page: 1, rect: [0.1, 0.1, 0.5, 0.2] }],
  },
  packet_id: 9,
  packet_page_count: 2,
};

export async function mockLearnerExamApis(page: Page) {
  await mockBaseLearnerApis(page);
  await page.route(/\/api\/v1\/learner\/courses\/c1\/exams\/11\/$/, (route) =>
    route.fulfill({ json: EXAM_DETAIL }),
  );
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/exams\/11\/files\/101\/page-text\/$/,
    (route) =>
      route.fulfill({
        json: {
          status: "complete",
          pages: [
            { page: 1, text: "Question one handwritten answer.", source: "ocr" },
            { page: 2, text: "Question two handwritten answer.", source: "ocr" },
          ],
        },
      }),
  );
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/exams\/11\/files\/101\/(\?.*)?$/,
    (route) => route.fulfill({ contentType: "application/pdf", body: PDF_2PAGE }),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/exams\/11\/regrade-requests\/$/, (route) => {
    if (route.request().method() !== "POST") return route.fulfill(jsonError(405, "method"));
    const body = route.request().postDataJSON() as { reason?: string } | null;
    return route.fulfill({
      status: 201,
      json: {
        id: 93,
        reason: body?.reason ?? "",
        status: "pending",
        resolution_note: "",
        created_at: "2026-02-03T00:00:00Z",
        resolved_at: null,
          score_before: null,
          score_after: null,
      },
    });
  });
}

export const PROJECT_ATTEMPT = {
  id: 42,
  attempt_number: 1,
  state: "completed",
  failure_kind: null,
  failure_detail: "",
  selected_for_grade: true,
  automated_total: "12.00",
  manual_total: "8.00",
  combined_total: "20.00",
  submitted_at: "2026-11-20T10:00:00Z",
  finished_at: "2026-11-20T10:05:00Z",
  group: null,
  submitted_on_behalf: false,
  submitted_by_name: null,
};

export const PROJECT_RESULTS = {
  attempt_id: 42,
  attempt_number: 1,
  state: "completed",
  failure_kind: null,
  version: 1,
  tests: [
    {
      id: "test-unit",
      name: "unit suite",
      score: "12.00",
      passed: true,
      kind: "unit_test",
      points: "12.00",
      status: "passed",
      exit_code: 0,
      stdout: "3 passed",
      stderr: "",
      truncated: false,
      cases: [
        { index: 0, name: "test_ok", status: "passed" },
        { index: 1, name: "test_bad", status: "failed" },
      ],
      regrade_requests: [],
    },
  ],
  manual: [
    {
      stable_key: "k1",
      name: "style",
      max_points: "8.00",
      score: "8.00",
      comment: "Clean",
      regrade_requests: [],
    },
  ],
  automated_total: "12.00",
  manual_total: "8.00",
  combined_total: "20.00",
  adjusted_total: null,
  late_penalty: null,
  complete: true,
  released: true,
  regrade_requests_enabled: true,
  regrade_request_deadline: "2099-06-01T05:59:59Z",
  time_zone: "America/Chicago",
  selected_attempt_id: 42,
  submitted_at: "2026-11-20T10:00:00Z",
  finished_at: "2026-11-20T10:05:00Z",
};

export async function mockLearnerProjectApis(page: Page) {
  await mockBaseLearnerApis(page);
  await page.route(/\/api\/v1\/learner\/courses\/c1\/code-projects\/$/, (route) =>
    route.fulfill({ json: [LEARNER_PROJECT] }),
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/code-projects\/7\/submissions\/$/, (route) =>
    route.fulfill({ json: [PROJECT_ATTEMPT] }),
  );
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/code-projects\/7\/submissions\/42\/results\/$/,
    (route) => route.fulfill({ json: PROJECT_RESULTS }),
  );
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/code-projects\/7\/submissions\/42\/annotations\/$/,
    (route) =>
      route.fulfill({
        json: [
          {
            id: 5,
            attempt_id: 42,
            file_path: "solution.py",
            start_offset: 0,
            end_offset: 3,
            body: "Nice start.",
          },
        ],
      }),
  );
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/code-projects\/7\/submissions\/42\/files\/$/,
    (route) =>
      route.fulfill({
        json: {
          files: [
            { path: "solution.py", size: 24, text: "def main():\n    return 1\n" },
            { path: "README.md", size: 18, text: "# Parser project\n" },
          ],
        },
      }),
  );
  await page.route(
    /\/api\/v1\/learner\/courses\/c1\/code-projects\/7\/submissions\/42\/regrade-requests\/$/,
    (route) => {
      if (route.request().method() !== "POST") return route.fulfill(jsonError(405, "method"));
      const body = route.request().postDataJSON() as {
        reason?: string;
        target_kind?: string;
        target_ref?: string;
      } | null;
      return route.fulfill({
        status: 201,
        json: {
          id: 94,
          target_kind: body?.target_kind ?? "test",
          target_ref: body?.target_ref ?? "",
          reason: body?.reason ?? "",
          status: "pending",
          resolution_note: "",
          created_at: "2026-11-22T00:00:00Z",
          resolved_at: null,
          score_before: null,
          score_after: null,
        },
      });
    },
  );
  await page.route(/\/api\/v1\/learner\/courses\/c1\/code-projects\/7\/group\/$/, (route) =>
    route.fulfill(jsonError(404, "groups disabled")),
  );
}
