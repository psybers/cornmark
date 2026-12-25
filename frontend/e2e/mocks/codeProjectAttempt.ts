import type { Page } from "@playwright/test";

import { mockBaseStaffApis } from "./templateEditor";

/**
 * API-mocked harness for the staff code-project attempt review surface
 * (/courses/c1/code-projects/2/submissions/7) — automated test results,
 * manual criteria scoring, and the annotated syntax-highlighted source
 * view. Fixture shapes mirror CodeProjectAttemptPage.test.tsx.
 */

const PROJECT = { id: 2, assignment_name: "Program 1" };

const ATTEMPT = {
  id: 7,
  attempt_number: 2,
  student_name: "Ada Learner",
  state: "completed",
  failure_kind: null,
  failure_detail: "",
  project_version: 3,
  requirements_text: "",
  submitted_at: "2026-11-20T10:00:00Z",
  finished_at: "2026-11-20T10:05:00Z",
  archive_checksum: "abc",
};

const RESULTS = {
  attempt_id: 7,
  version: { id: 12, version: 3 },
  state: "completed",
  tests: [
    {
      id: 31,
      name: "unit suite",
      kind: "unit_test",
      test_ref: "unit-suite",
      points: "12.00",
      status: "passed",
      score: "12.00",
      details: {
        exit_code: 0,
        stdout: "3 passed",
        stderr: "",
        cases: [
          { name: "test_ok", status: "passed" },
          { name: "test_bad", status: "failed" },
        ],
      },
    },
  ],
  manual_criteria: [
    {
      stable_key: "11111111-1111-1111-1111-111111111111",
      name: "style",
      max_points: "8.00",
      position: 0,
      score: "6.00",
      comment: "Mostly clean",
      score_revision: 2,
      graded_by_name: "Ivy Instructor",
      graded_by_email: "instructor@example.com",
      graded_at: "2026-11-21T09:00:00Z",
      needs_regrade: false,
    },
  ],
  totals: {
    automated_total: "12.00",
    manual_total: "6.00",
    combined_total: "18.00",
    manual_complete: true,
    automated_complete: true,
    complete: true,
  },
};

const FILES = {
  files: [
    {
      path: "solution.py",
      size: 400,
      text:
        'def main():\n    data = load_input("samples.csv")\n    total = 0\n' +
        '    for row in data:\n        total += row["value"]\n    return total\n\n\n' +
        'def load_input(path):\n    with open(path) as handle:\n        return list(handle)\n\n\n' +
        'if __name__ == "__main__":\n    print(main())\n',
    },
  ],
};

const ANNOTATIONS = [
  {
    id: 9,
    attempt_id: 7,
    file_path: "solution.py",
    start_offset: 0,
    end_offset: 3,
    body: "Nice start.",
    revision: 1,
    author_name: "TA One",
    author_email: "ta@example.com",
    deleted: false,
    created_at: "2026-11-21T10:00:00Z",
  },
];

export async function mockCodeProjectAttemptApis(page: Page) {
  await mockBaseStaffApis(page);
  await page.route(/\/api\/v1\/courses\/c1\/code-projects\/2\/$/, (route) =>
    route.fulfill({ json: PROJECT }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/code-projects\/2\/attempts\/7\/$/, (route) =>
    route.fulfill({ json: ATTEMPT }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/code-projects\/2\/attempts\/7\/results\/$/, (route) =>
    route.fulfill({ json: RESULTS }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/code-projects\/2\/attempts\/7\/scores\/$/, (route) =>
    route.fulfill({ json: RESULTS.manual_criteria }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/code-projects\/2\/attempts\/7\/files\/$/, (route) =>
    route.fulfill({ json: FILES }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/code-projects\/2\/attempts\/7\/annotations\/$/, (route) =>
    route.fulfill({ json: ANNOTATIONS }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/code-projects\/2\/attempts\/7\/debug\/$/, (route) =>
    route.fulfill({
      status: 404,
      json: { code: "not_found", detail: "nf", request_id: "t" },
    }),
  );
  await page.route(/\/api\/v1\/courses\/c1\/code-projects\/2\/review\/$/, (route) =>
    route.fulfill({
      json: {
        results_revision: 4,
        version: { id: 12, version: 3 },
        approval_current: false,
        approval: null,
        counts: { complete: 1 },
        students: [],
        regrade: {
          pending_attempts: 0,
          active: false,
          job_id: null,
          job_status: null,
          total_items: 0,
          completed_items: 0,
          failed_items: 0,
        },
      },
    }),
  );
}
