import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CodeProjectReviewPage } from "./CodeProjectReviewPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const distribution = {
  count: 1,
  mean: "18.00",
  median: "18.00",
  stddev: "0.00",
  min: "18.00",
  max: "18.00",
};

const REVIEW = {
  project_id: 2,
  results_revision: 4,
  version: { id: 12, version: 3 },
  released: true,
  destination: { id: 55, name: "Build a parser" },
  approval_current: false,
  approval: null,
  counts: { complete: 1, incomplete: 0, regrade_pending: 0, total: 1 },
  roster: { active: 1, inactive: 0, missing: 0, total: 1 },
  needs_reexport: 0,
  students: [
    {
      enrollment_id: 1,
      student_name: "Ada Learner",
      provider_user_id: "s1",
      enrollment_state: "active",
      group_id: null,
      state: "complete",
      selected_attempt_id: 7,
      attempt_number: 2,
      automated_total: "12.00",
      manual_total: "6.00",
      combined_total: "18.00",
      adjusted_total: "18.00",
      late: false,
      late_penalty: "0.00",
      late_detail: null,
      complete: true,
      pending_regrade_attempts: 0,
      attempts_considered: 1,
    },
  ],
  statistics: {
    complete_count: 1,
    totals: distribution,
    automated_totals: { ...distribution, mean: "12.00" },
    manual_totals: { ...distribution, mean: "6.00" },
    per_test: [
      {
        key: "tests.py::test_parse",
        name: "test_parse",
        max_points: "12.00",
        graded: 1,
        applicable: 1,
        complete: true,
        count: 1,
        mean: "12.00",
        median: "12.00",
        stddev: "0.00",
        min: "12.00",
        max: "12.00",
      },
    ],
    per_criterion: [
      {
        key: "style",
        name: "Style",
        max_points: "6.00",
        graded: 1,
        applicable: 1,
        complete: true,
        count: 1,
        mean: "6.00",
        median: "6.00",
        stddev: "0.00",
        min: "6.00",
        max: "6.00",
      },
    ],
    histogram: [{ lower: "18.00", upper: "18.00", count: 1 }],
  },
  regrade: {
    pending_attempts: 1,
    active: false,
    job_id: null,
    job_status: null,
    total_items: 0,
    completed_items: 0,
    failed_items: 0,
  },
};

const EXPORTS = [
  {
    id: 3,
    project_id: 2,
    status: "completed",
    results_revision: 4,
    version: 3,
    destination: {},
    requested_by_email: "staff@example.test",
    created_at: "2026-11-21T12:00:00Z",
    outcome_counts: { sent: 1 },
    reexport: false,
  },
];

function stubFetch({
  role = "instructor",
  review = REVIEW,
  release = { released: true, released_at: "2026-11-21T11:00:00Z", released_by_email: null },
  courseOverrides = {},
}: {
  role?: string;
  review?: unknown;
  release?: unknown;
  courseOverrides?: Record<string, unknown>;
} = {}) {
  const requests: { url: string; method: string }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-csrf" }));
    }
    const method = init?.method ?? "GET";
    requests.push({ url, method });
    if (url === "/api/v1/courses/1/") {
      return Promise.resolve(jsonResponse({
          id: "1",
          name: "Bio 101",
          role,
          has_lms: true,
          ...courseOverrides,
          can_release_grades: true,
          can_export_grades: role === "instructor",
        }));
    }
    if (url === "/api/v1/courses/1/code-projects/2/") {
      return Promise.resolve(jsonResponse({ id: 2, assignment_name: "Build a parser" }));
    }
    if (url === "/api/v1/courses/1/code-projects/2/review/") {
      return Promise.resolve(jsonResponse(review));
    }
    if (url === "/api/v1/courses/1/code-projects/2/exports/") {
      return Promise.resolve(jsonResponse(EXPORTS));
    }
    if (url === "/api/v1/courses/1/code-projects/2/release/") {
      return Promise.resolve(jsonResponse(release));
    }
    if (url === "/api/v1/courses/1/code-projects/2/regrade-requests/") {
      return Promise.resolve(jsonResponse([]));
    }
    if (url === "/api/v1/courses/1/code-projects/2/review/approve/" && method === "POST") {
      return Promise.resolve(
        jsonResponse({ id: 1, results_revision: 4, approved_by_email: "staff@example.test" }),
      );
    }
    if (url === "/api/v1/courses/1/code-projects/2/regrade/" && method === "POST") {
      return Promise.resolve(jsonResponse(REVIEW.regrade));
    }
    if (url === "/api/v1/courses/1/code-projects/2/exports/" && method === "POST") {
      return Promise.resolve(jsonResponse(EXPORTS[0], 201));
    }
    if (url === "/api/v1/courses/1/code-projects/2/exports/reexport/" && method === "POST") {
      return Promise.resolve(jsonResponse({ ...EXPORTS[0], id: 4, reexport: true }, 201));
    }
    if (url === "/api/v1/courses/1/code-projects/2/release/" && method === "POST") {
      return Promise.resolve(jsonResponse({ released: true, released_at: null, released_by_email: null }));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/code-projects/2/review"]}>
      <Routes>
        <Route
          path="/courses/:courseId/code-projects/:projectId/review"
          element={<CodeProjectReviewPage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("CodeProjectReviewPage", () => {
  it("renders approval state, review statistics, histogram, and export batches", async () => {
    stubFetch();
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Review & export" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: project review, release, and export/ }),
    ).toHaveAttribute("href", "/help/code-project-grading#review-release-and-export");
    expect(screen.getByText("Adjusted total distribution")).toBeInTheDocument();
    expect(screen.getByText("Automated test statistics")).toBeInTheDocument();
    expect(screen.getByText("Manual criterion statistics")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Automated test statistics table" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Manual criterion statistics table" })).toBeInTheDocument();
    expect(screen.getByText("test_parse")).toBeInTheDocument();
    expect(screen.getByText("Style")).toBeInTheDocument();
    expect(screen.getAllByText("1 of 1")).toHaveLength(2);
    expect(screen.getByText(/Total-score distributions cover only complete selected work/)).toBeInTheDocument();
    expect(screen.getByText(/Batch #3/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Ada Learner" });
    expect(link).toHaveAttribute("href", "/courses/1/code-projects/2/submissions/7");
    expect(screen.getByRole("heading", { name: "Test re-evaluation" })).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Project review & export"),
    );
  });

  it("shows item denominators and withholds partial item distributions", async () => {
    const partialReview = {
      ...REVIEW,
      statistics: {
        ...REVIEW.statistics,
        per_test: [
          {
            ...REVIEW.statistics.per_test[0],
            graded: 2,
            applicable: 2,
            count: 2,
          },
        ],
        per_criterion: [
          {
            ...REVIEW.statistics.per_criterion[0],
            graded: 1,
            applicable: 2,
            complete: false,
            count: 0,
            mean: null,
            median: null,
            stddev: null,
            min: null,
            max: null,
          },
        ],
      },
    };
    stubFetch({ review: partialReview });
    renderPage();
    await screen.findByRole("heading", { name: "Review & export" });

    const testRow = screen.getByText("test_parse").closest("tr");
    expect(testRow).not.toBeNull();
    expect(testRow).toHaveTextContent("2 of 2");

    const criterionRow = screen.getByText("Style").closest("tr");
    expect(criterionRow).not.toBeNull();
    const cells = Array.from(criterionRow!.querySelectorAll("th,td")).map(
      (cell) => cell.textContent,
    );
    expect(cells[1]).toBe("1 of 2");
    expect(cells.slice(2)).toEqual(["—", "—", "—", "—", "—", "—"]);
  });

  it("lets staff approve current results and trigger test re-evaluation", async () => {
    const requests = stubFetch();
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Approve results" }));
    await waitFor(() =>
      expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/review/approve/"))).toBe(true),
    );
    await userEvent.click(screen.getByRole("button", { name: "Re-evaluate selected attempts" }));
    await waitFor(() =>
      expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/regrade/"))).toBe(true),
    );
  });

  it("starts full and targeted re-exports when approval is current", async () => {
    const approvedReview = { ...REVIEW, approval_current: true, needs_reexport: 2 };
    const requests = stubFetch({ review: approvedReview });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Export grades to LMS" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, export grades" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.method === "POST" && r.url.endsWith("/exports/")),
      ).toBe(true),
    );
    await userEvent.click(screen.getByRole("button", { name: "Re-export 2 changed grades" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, re-export grades" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.method === "POST" && r.url.endsWith("/exports/reexport/")),
      ).toBe(true),
    );
  });

  it("hides instructor-only approval and export actions from TAs", async () => {
    stubFetch({
      role: "ta",
      release: { released: false, released_at: null, released_by_email: null },
    });
    renderPage();
    await screen.findByRole("heading", { name: "Review & export" });
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Export grades to LMS" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Re-evaluate selected attempts" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Release grades to learners" })).toBeInTheDocument();
  });

  it("releases unreleased grades", async () => {
    const requests = stubFetch({ release: { released: false, released_at: null, released_by_email: null } });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Release grades to learners" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, release grades" }));
    await waitFor(() =>
      expect(requests.some((r) => r.method === "POST" && r.url.endsWith("/release/"))).toBe(true),
    );
  });

  it("exposes every histogram bucket range and count as navigable text with decorative bars", async () => {
    const multiBucketReview = {
      ...REVIEW,
      statistics: {
        ...REVIEW.statistics,
        histogram: [
          { lower: "10.00", upper: "12.00", count: 2 },
          { lower: "12.00", upper: "14.00", count: 0 },
          { lower: "16.00", upper: "18.00", count: 5 },
        ],
      },
    };
    stubFetch({ review: multiBucketReview });
    renderPage();
    await screen.findByRole("heading", { name: "Review & export" });

    const heading = screen.getByRole("heading", { name: "Adjusted total histogram" });
    const section = heading.closest("section");
    expect(section).not.toBeNull();
    const list = section!.querySelector("ul");
    expect(list).not.toBeNull();

    const items = list!.querySelectorAll("li");
    expect(items).toHaveLength(3);
    const buckets: [string, string][] = [
      ["10.00–12.00", "2"],
      ["12.00–14.00", "0"],
      ["16.00–18.00", "5"],
    ];
    items.forEach((li, i) => {
      // Each bucket range and count is plain text, not tooltip-only.
      expect(li.textContent).toContain(buckets[i][0]);
      expect(li.textContent).toContain(buckets[i][1]);
      // The visual bar is decorative and hidden from assistive technology.
      const bar = li.querySelector(".bg-sky-500");
      expect(bar).not.toBeNull();
      expect(bar).toHaveAttribute("aria-hidden", "true");
      // No information is conveyed only through a title tooltip.
      expect(li.querySelector("[title]")).toBeNull();
    });
  });


  it("hides LMS export UI in a disconnected course while keeping release available", async () => {
    stubFetch({
      release: { released: false, released_at: null, released_by_email: null },
      courseOverrides: { has_lms: false, lms_connection: null, lms_time_zone: null },
    });
    renderPage();

    expect(
      await screen.findByRole("heading", { name: "Review & export" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Release grades to learners" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Approval" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "LMS export" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Export grades to LMS" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/not linked to an LMS gradebook item/)).not.toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/LMS/);

    const scoresTable = screen.getByRole("region", { name: "Scores included in review table" });
    expect(scoresTable).not.toHaveTextContent("Export");
    expect(scoresTable).not.toHaveTextContent("Eligible when approved");
  });
});
